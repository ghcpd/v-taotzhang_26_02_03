# agent_core.py
from __future__ import annotations

import time
import json
import traceback
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Tuple


class ToolError(Exception):
    pass


@dataclass
class ToolResult:
    ok: bool
    tool_name: str
    output: Any = None
    error: Optional[str] = None
    meta: Optional[Dict[str, Any]] = None


class AgentRunner:
    """
    Minimal agent core that calls named tools with optional retry, timeout, and tracing.

    NOTE: This code works, but it's intentionally messy and duplicated for refactor evaluation.
    """

    def __init__(self) -> None:
        self._tools: Dict[str, Callable[..., Any]] = {}
        self._tool_meta: Dict[str, Dict[str, Any]] = {}
        self._trace: list[dict] = []
        self._default_timeout_s: float = 2.0
        self._default_retries: int = 1
        self._strict_json: bool = False  # if True, forces tool output to be json-serializable

    # ---------- public configuration ----------
    def set_default_timeout(self, seconds: float) -> None:
        self._default_timeout_s = float(seconds)

    def set_default_retries(self, retries: int) -> None:
        self._default_retries = int(retries)

    def enable_strict_json(self, enabled: bool) -> None:
        self._strict_json = bool(enabled)

    # ---------- tool registration ----------
    def register_tool(self, name: str, fn: Callable[..., Any], description: str = "") -> None:
        if not name or not isinstance(name, str):
            raise ValueError("tool name must be a non-empty string")
        if name in self._tools:
            raise ValueError(f"tool already registered: {name}")
        if not callable(fn):
            raise TypeError("fn must be callable")

        self._tools[name] = fn
        self._tool_meta[name] = {"description": description or "", "registered_at": time.time()}

    def list_tools(self) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        for k in sorted(self._tool_meta.keys()):
            out[k] = dict(self._tool_meta[k])
        return out

    def get_trace(self) -> list[dict]:
        # returns a copy to avoid accidental mutation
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
        Calls a tool and returns a ToolResult. Does not raise for tool failures.
        """
        if args is None:
            args = {}
        if timeout_s is None:
            timeout_s = self._default_timeout_s
        if retries is None:
            retries = self._default_retries

        start = time.time()
        if name not in self._tools:
            err = f"unknown tool: {name}"
            self._trace.append(
                {
                    "type": "tool_call",
                    "tool": name,
                    "args": self._safe_args(args),
                    "ok": False,
                    "error": err,
                    "elapsed_ms": int((time.time() - start) * 1000),
                    "trace_id": trace_id,
                }
            )
            return ToolResult(ok=False, tool_name=name, error=err, meta={"elapsed_ms": int((time.time() - start) * 1000)})

        fn = self._tools[name]

        # duplicate block A: normalize args
        norm_args: Dict[str, Any] = {}
        for k, v in args.items():
            if v is None:
                continue
            if isinstance(v, (int, float, str, bool)):
                norm_args[k] = v
            else:
                # best effort stringify
                try:
                    norm_args[k] = json.loads(json.dumps(v))
                except Exception:
                    norm_args[k] = str(v)

        attempt = 0
        last_err: Optional[str] = None
        while attempt <= retries:
            attempt += 1
            t0 = time.time()
            try:
                out = self._run_with_timeout(fn, norm_args, timeout_s)
                if self._strict_json:
                    # duplicate block B: strict json enforcement
                    try:
                        json.dumps(out)
                    except Exception as e:
                        raise ToolError(f"non-json-serializable tool output: {e}")

                elapsed_ms = int((time.time() - start) * 1000)
                self._trace.append(
                    {
                        "type": "tool_call",
                        "tool": name,
                        "args": self._safe_args(norm_args),
                        "ok": True,
                        "attempt": attempt,
                        "elapsed_ms": elapsed_ms,
                        "trace_id": trace_id,
                    }
                )
                return ToolResult(ok=True, tool_name=name, output=out, meta={"elapsed_ms": elapsed_ms, "attempt": attempt})
            except Exception as e:
                last_err = self._format_error(e)
                # duplicate block C: trace error
                self._trace.append(
                    {
                        "type": "tool_call",
                        "tool": name,
                        "args": self._safe_args(norm_args),
                        "ok": False,
                        "attempt": attempt,
                        "error": last_err,
                        "elapsed_ms": int((time.time() - start) * 1000),
                        "trace_id": trace_id,
                    }
                )
                # tiny backoff
                if attempt <= retries:
                    dt = time.time() - t0
                    if dt < 0.05:
                        time.sleep(0.05 - dt)

        elapsed_ms = int((time.time() - start) * 1000)
        return ToolResult(ok=False, tool_name=name, error=last_err or "unknown error", meta={"elapsed_ms": elapsed_ms, "attempt": attempt})

    def call_tool_stream(
        self,
        name: str,
        args: Optional[Dict[str, Any]] = None,
        timeout_s: Optional[float] = None,
        retries: Optional[int] = None,
        trace_id: Optional[str] = None,
    ) -> Tuple[ToolResult, list[str]]:
        """
        Calls a tool that may yield "stream chunks". If the tool returns a list[str], it's treated as a stream.
        Returns (result, chunks).
        """
        if args is None:
            args = {}
        if timeout_s is None:
            timeout_s = self._default_timeout_s
        if retries is None:
            retries = self._default_retries

        start = time.time()
        if name not in self._tools:
            err = f"unknown tool: {name}"
            self._trace.append(
                {
                    "type": "tool_stream",
                    "tool": name,
                    "args": self._safe_args(args),
                    "ok": False,
                    "error": err,
                    "elapsed_ms": int((time.time() - start) * 1000),
                    "trace_id": trace_id,
                }
            )
            return (
                ToolResult(ok=False, tool_name=name, error=err, meta={"elapsed_ms": int((time.time() - start) * 1000)}),
                [],
            )

        fn = self._tools[name]

        # duplicate block A': normalize args (almost same as call_tool)
        norm_args: Dict[str, Any] = {}
        for k, v in args.items():
            if v is None:
                continue
            if isinstance(v, (int, float, str, bool)):
                norm_args[k] = v
            else:
                try:
                    norm_args[k] = json.loads(json.dumps(v))
                except Exception:
                    norm_args[k] = str(v)

        attempt = 0
        last_err: Optional[str] = None
        while attempt <= retries:
            attempt += 1
            t0 = time.time()
            try:
                out = self._run_with_timeout(fn, norm_args, timeout_s)
                chunks: list[str] = []
                if isinstance(out, list) and all(isinstance(x, str) for x in out):
                    chunks = list(out)
                    final_out: Any = "".join(chunks)
                else:
                    final_out = out

                if self._strict_json:
                    # duplicate block B': strict json enforcement (same as call_tool)
                    try:
                        json.dumps(final_out)
                    except Exception as e:
                        raise ToolError(f"non-json-serializable tool output: {e}")

                elapsed_ms = int((time.time() - start) * 1000)
                self._trace.append(
                    {
                        "type": "tool_stream",
                        "tool": name,
                        "args": self._safe_args(norm_args),
                        "ok": True,
                        "attempt": attempt,
                        "elapsed_ms": elapsed_ms,
                        "trace_id": trace_id,
                        "chunks": len(chunks),
                    }
                )
                return (
                    ToolResult(ok=True, tool_name=name, output=final_out, meta={"elapsed_ms": elapsed_ms, "attempt": attempt}),
                    chunks,
                )
            except Exception as e:
                last_err = self._format_error(e)
                # duplicate block C': trace error (same as call_tool)
                self._trace.append(
                    {
                        "type": "tool_stream",
                        "tool": name,
                        "args": self._safe_args(norm_args),
                        "ok": False,
                        "attempt": attempt,
                        "error": last_err,
                        "elapsed_ms": int((time.time() - start) * 1000),
                        "trace_id": trace_id,
                    }
                )
                if attempt <= retries:
                    dt = time.time() - t0
                    if dt < 0.05:
                        time.sleep(0.05 - dt)

        elapsed_ms = int((time.time() - start) * 1000)
        return (
            ToolResult(ok=False, tool_name=name, error=last_err or "unknown error", meta={"elapsed_ms": elapsed_ms, "attempt": attempt}),
            [],
        )

    # ---------- internals ----------
    def _safe_args(self, args: Dict[str, Any]) -> Dict[str, Any]:
        # ensure trace is json-ish; never crash trace recording
        safe: Dict[str, Any] = {}
        for k, v in (args or {}).items():
            try:
                json.dumps(v)
                safe[k] = v
            except Exception:
                safe[k] = str(v)
        return safe

    def _format_error(self, e: Exception) -> str:
        # inconsistent: sometimes includes traceback, sometimes not (kept as-is for now)
        if isinstance(e, ToolError):
            return f"ToolError: {e}"
        if isinstance(e, TimeoutError):
            return "TimeoutError: tool call timed out"
        msg = f"{type(e).__name__}: {e}"
        return msg

    def _run_with_timeout(self, fn: Callable[..., Any], args: Dict[str, Any], timeout_s: float) -> Any:
        # Not a real async timeout. It simulates timeout by checking wall time before/after.
        # Intentionally simplistic for this kata.
        t0 = time.time()
        out = fn(**args)
        if (time.time() - t0) > float(timeout_s):
            raise TimeoutError("timeout")
        return out


# ---------- example tools (kept here for reference) ----------
def tool_echo(text: str = "", times: int = 1) -> str:
    return text * int(times)


def tool_maybe_fail(p: float = 0.0) -> str:
    # deterministic-ish failure if p >= 1
    if float(p) >= 1.0:
        raise RuntimeError("forced failure")
    return "ok"
