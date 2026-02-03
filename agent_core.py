# agent_core.py
"""
Minimal agent core that executes tools with retries, timeouts, tracing, and standardized results.

Refactored to eliminate duplication and improve maintainability while preserving all behavior.
"""
from __future__ import annotations

import time
import json
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Tuple


class ToolError(Exception):
    """Exception raised for tool execution errors."""
    pass


@dataclass
class ToolResult:
    """Standardized result from a tool call."""
    ok: bool
    tool_name: str
    output: Any = None
    error: Optional[str] = None
    meta: Optional[Dict[str, Any]] = None


# ---------- internal helpers ----------

def _normalize_args(args: Dict[str, Any]) -> Dict[str, Any]:
    """
    Normalize tool arguments for execution:
    - Skip None values
    - Keep primitives (int, float, str, bool) as-is
    - JSON-ify complex types, fall back to str() if not JSON-serializable
    
    Args:
        args: Raw arguments dict
        
    Returns:
        Normalized arguments dict
    """
    norm_args: Dict[str, Any] = {}
    for k, v in args.items():
        if v is None:
            continue
        if isinstance(v, (int, float, str, bool)):
            norm_args[k] = v
        else:
            # best effort stringify via JSON round-trip
            try:
                norm_args[k] = json.loads(json.dumps(v))
            except Exception:
                norm_args[k] = str(v)
    return norm_args


def _validate_strict_json(output: Any) -> None:
    """
    Validate that output is JSON-serializable (used in strict JSON mode).
    
    Args:
        output: The value to validate
        
    Raises:
        ToolError: If output is not JSON-serializable
    """
    try:
        json.dumps(output)
    except Exception as e:
        raise ToolError(f"non-json-serializable tool output: {e}")


def _apply_output_adapter(output: Any, adapter: str) -> Tuple[Any, Dict[str, Any]]:
    """
    Apply output adapter to transform tool output.
    
    Args:
        output: Raw output from tool
        adapter: Adapter name ("none" or "stream")
                 - "none": return output as-is, no chunks
                 - "stream": if output is list[str], extract chunks and join; else pass-through
                 
    Returns:
        (final_output, adapter_meta) where adapter_meta contains optional "chunks" count
    """
    if adapter == "stream":
        chunks: list[str] = []
        if isinstance(output, list) and all(isinstance(x, str) for x in output):
            chunks = list(output)
            return "".join(chunks), {"chunks": len(chunks)}
        else:
            return output, {}
    else:  # "none"
        return output, {}


def _make_trace_record(
    call_type: str,
    tool_name: str,
    norm_args: Dict[str, Any],
    ok: bool,
    attempt: int,
    elapsed_ms: int,
    trace_id: Optional[str],
    error: Optional[str] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Build a trace record with all necessary fields.
    
    Args:
        call_type: "tool_call" or "tool_stream"
        tool_name: Name of the tool
        norm_args: Normalized arguments dict
        ok: Whether the call succeeded
        attempt: Attempt number (1-indexed)
        elapsed_ms: Total elapsed time in milliseconds
        trace_id: Optional trace ID for correlation
        error: Error message (if not ok)
        extra: Extra fields to include (e.g., "chunks" for stream)
        
    Returns:
        Trace record dict
    """
    record: Dict[str, Any] = {
        "type": call_type,
        "tool": tool_name,
        "args": norm_args,
        "ok": ok,
        "attempt": attempt,
        "elapsed_ms": elapsed_ms,
        "trace_id": trace_id,
    }
    if error is not None:
        record["error"] = error
    if extra:
        record.update(extra)
    return record


def _safe_args_for_trace(args: Dict[str, Any]) -> Dict[str, Any]:
    """
    Ensure args dict is JSON-safe for trace recording (never crash trace).
    
    Args:
        args: Arguments dict
        
    Returns:
        JSON-safe version of args
    """
    safe: Dict[str, Any] = {}
    for k, v in (args or {}).items():
        try:
            json.dumps(v)
            safe[k] = v
        except Exception:
            safe[k] = str(v)
    return safe


class AgentRunner:
    """
    Minimal agent core that calls named tools with optional retry, timeout, and tracing.
    
    Public API:
    - register_tool(name, fn, description): Register a tool
    - list_tools(): List registered tools
    - get_trace(): Get execution trace
    - call_tool(name, args, timeout_s, retries, trace_id): Call a tool
    - call_tool_stream(name, args, timeout_s, retries, trace_id): Call a tool that may stream
    
    Configuration:
    - set_default_timeout(seconds): Set default timeout
    - set_default_retries(retries): Set default retry count
    - enable_strict_json(enabled): Enforce JSON-serializable output
    """

    def __init__(self) -> None:
        self._tools: Dict[str, Callable[..., Any]] = {}
        self._tool_meta: Dict[str, Dict[str, Any]] = {}
        self._trace: list[dict] = []
        self._default_timeout_s: float = 2.0
        self._default_retries: int = 1
        self._strict_json: bool = False
        self._min_backoff_s: float = 0.05  # Backoff time for retries

    # ---------- public configuration ----------

    def set_default_timeout(self, seconds: float) -> None:
        """Set default timeout for tool calls."""
        self._default_timeout_s = float(seconds)

    def set_default_retries(self, retries: int) -> None:
        """Set default number of retries for tool calls."""
        self._default_retries = int(retries)

    def enable_strict_json(self, enabled: bool) -> None:
        """Enable strict JSON enforcement (tool output must be JSON-serializable)."""
        self._strict_json = bool(enabled)

    # ---------- tool registration ----------

    def register_tool(self, name: str, fn: Callable[..., Any], description: str = "") -> None:
        """
        Register a tool with the runner.
        
        Args:
            name: Tool name (must be unique and non-empty)
            fn: Callable to execute
            description: Optional description
            
        Raises:
            ValueError: If name is invalid or already registered
            TypeError: If fn is not callable
        """
        if not name or not isinstance(name, str):
            raise ValueError("tool name must be a non-empty string")
        if name in self._tools:
            raise ValueError(f"tool already registered: {name}")
        if not callable(fn):
            raise TypeError("fn must be callable")

        self._tools[name] = fn
        self._tool_meta[name] = {"description": description or "", "registered_at": time.time()}

    def list_tools(self) -> Dict[str, Dict[str, Any]]:
        """
        List all registered tools with their metadata.
        
        Returns:
            Dict mapping tool name to metadata
        """
        out: Dict[str, Dict[str, Any]] = {}
        for k in sorted(self._tool_meta.keys()):
            out[k] = dict(self._tool_meta[k])
        return out

    def get_trace(self) -> list[dict]:
        """
        Get execution trace (copy to avoid accidental mutation).
        
        Returns:
            List of trace records
        """
        return list(self._trace)

    # ---------- main APIs ----------

    def call_tool(
        self,
        name: str,
        args: Optional[Dict[str, Any]] = None,
        timeout_s: Optional[float] = None,
        retries: Optional[int] = None,
        trace_id: Optional[str] = None,
    ) -> ToolResult:
        """
        Call a tool and return a ToolResult. Does not raise for tool failures.
        
        Args:
            name: Tool name
            args: Tool arguments
            timeout_s: Timeout in seconds (None = use default)
            retries: Number of retries (None = use default)
            trace_id: Optional trace ID for correlation
            
        Returns:
            ToolResult with ok, tool_name, output (if ok), error (if not ok), and meta
        """
        result, _ = self._call_tool_internal(
            name=name,
            args=args or {},
            timeout_s=timeout_s,
            retries=retries,
            trace_id=trace_id,
            call_type="tool_call",
            output_adapter="none",
        )
        return result

    def call_tool_stream(
        self,
        name: str,
        args: Optional[Dict[str, Any]] = None,
        timeout_s: Optional[float] = None,
        retries: Optional[int] = None,
        trace_id: Optional[str] = None,
    ) -> Tuple[ToolResult, list[str]]:
        """
        Call a tool that may yield stream chunks. If tool returns list[str], treats as chunks.
        
        Args:
            name: Tool name
            args: Tool arguments
            timeout_s: Timeout in seconds (None = use default)
            retries: Number of retries (None = use default)
            trace_id: Optional trace ID for correlation
            
        Returns:
            (ToolResult, chunks) where chunks is empty list on failure or non-stream output
        """
        return self._call_tool_internal(
            name=name,
            args=args or {},
            timeout_s=timeout_s,
            retries=retries,
            trace_id=trace_id,
            call_type="tool_stream",
            output_adapter="stream",
        )

    # ---------- internal implementation ----------

    def _call_tool_internal(
        self,
        name: str,
        args: Dict[str, Any],
        timeout_s: Optional[float],
        retries: Optional[int],
        trace_id: Optional[str],
        call_type: str,
        output_adapter: str,
    ) -> Tuple[ToolResult, list[str]]:
        """
        Universal retry loop for tool execution. Handles both regular and stream calls.
        
        Args:
            name: Tool name
            args: Tool arguments
            timeout_s: Timeout override (None = use default)
            retries: Retry override (None = use default)
            trace_id: Optional trace ID
            call_type: "tool_call" or "tool_stream" (for trace type field)
            output_adapter: "none" or "stream" (for output transformation)
            
        Returns:
            (ToolResult, chunks) where chunks is populated only for stream adapter on success
        """
        # Apply defaults
        if timeout_s is None:
            timeout_s = self._default_timeout_s
        if retries is None:
            retries = self._default_retries

        start = time.time()

        # Handle unknown tool
        if name not in self._tools:
            err = f"unknown tool: {name}"
            elapsed_ms = int((time.time() - start) * 1000)
            trace_rec = _make_trace_record(
                call_type=call_type,
                tool_name=name,
                norm_args=_safe_args_for_trace(args),
                ok=False,
                attempt=1,
                elapsed_ms=elapsed_ms,
                trace_id=trace_id,
                error=err,
            )
            self._trace.append(trace_rec)
            return (
                ToolResult(ok=False, tool_name=name, error=err, meta={"elapsed_ms": elapsed_ms}),
                [],
            )

        fn = self._tools[name]
        norm_args = _normalize_args(args)

        # Retry loop
        attempt = 0
        last_err: Optional[str] = None
        while attempt <= retries:
            attempt += 1
            t0 = time.time()

            try:
                # Execute tool with timeout
                out = self._run_with_timeout(fn, norm_args, timeout_s)

                # Apply output adapter (e.g., stream extraction)
                final_out, adapter_meta = _apply_output_adapter(out, output_adapter)

                # Validate strict JSON if enabled
                if self._strict_json:
                    _validate_strict_json(final_out)

                # Success: record trace and return
                elapsed_ms = int((time.time() - start) * 1000)
                trace_rec = _make_trace_record(
                    call_type=call_type,
                    tool_name=name,
                    norm_args=_safe_args_for_trace(norm_args),
                    ok=True,
                    attempt=attempt,
                    elapsed_ms=elapsed_ms,
                    trace_id=trace_id,
                    extra=adapter_meta,
                )
                self._trace.append(trace_rec)

                # Extract chunks if using stream adapter
                chunks = adapter_meta.get("chunks", 0)
                if chunks > 0:
                    # Reconstruct chunks from final_out (already joined in _apply_output_adapter)
                    # For return purposes, re-extract from original output
                    if isinstance(out, list) and all(isinstance(x, str) for x in out):
                        return_chunks = list(out)
                    else:
                        return_chunks = []
                else:
                    return_chunks = []

                return (
                    ToolResult(ok=True, tool_name=name, output=final_out, meta={"elapsed_ms": elapsed_ms, "attempt": attempt}),
                    return_chunks,
                )

            except Exception as e:
                last_err = self._format_error(e)

                # Record error trace
                elapsed_ms = int((time.time() - start) * 1000)
                trace_rec = _make_trace_record(
                    call_type=call_type,
                    tool_name=name,
                    norm_args=_safe_args_for_trace(norm_args),
                    ok=False,
                    attempt=attempt,
                    elapsed_ms=elapsed_ms,
                    trace_id=trace_id,
                    error=last_err,
                )
                self._trace.append(trace_rec)

                # Apply backoff before retry
                if attempt <= retries:
                    dt = time.time() - t0
                    if dt < self._min_backoff_s:
                        time.sleep(self._min_backoff_s - dt)

        # All retries exhausted
        elapsed_ms = int((time.time() - start) * 1000)
        return (
            ToolResult(ok=False, tool_name=name, error=last_err or "unknown error", meta={"elapsed_ms": elapsed_ms, "attempt": attempt}),
            [],
        )

    def _format_error(self, e: Exception) -> str:
        """
        Format an exception into a string for trace recording.
        
        Args:
            e: Exception to format
            
        Returns:
            Formatted error string
        """
        if isinstance(e, ToolError):
            return f"ToolError: {e}"
        if isinstance(e, TimeoutError):
            return "TimeoutError: tool call timed out"
        return f"{type(e).__name__}: {e}"

    def _run_with_timeout(self, fn: Callable[..., Any], args: Dict[str, Any], timeout_s: float) -> Any:
        """
        Execute a tool function with timeout check (wall-time based, post-execution).
        
        NOTE: This is not a true async timeout. It checks wall time after execution.
        This is kept intentionally simplistic as per the original design.
        
        Args:
            fn: Callable to execute
            args: Arguments to pass
            timeout_s: Timeout in seconds
            
        Returns:
            Return value from fn()
            
        Raises:
            TimeoutError: If execution exceeded timeout_s
        """
        t0 = time.time()
        out = fn(**args)
        if (time.time() - t0) > float(timeout_s):
            raise TimeoutError("timeout")
        return out


# ---------- example tools (kept here for reference) ----------

def tool_echo(text: str = "", times: int = 1) -> str:
    """Example tool: echo text multiple times."""
    return text * int(times)


def tool_maybe_fail(p: float = 0.0) -> str:
    """Example tool: fail if p >= 1.0."""
    if float(p) >= 1.0:
        raise RuntimeError("forced failure")
    return "ok"
