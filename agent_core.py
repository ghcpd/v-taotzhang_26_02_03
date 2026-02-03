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
    def _call_impl(self, name: str, args: Optional[Dict[str, Any]], timeout_s: float, retries: int, trace_id: Optional[str], expect_stream: bool) -> Tuple[ToolResult, list[str]]:
        start = time.time()
        if name not in self._tools:
            err = f"unknown tool: {name}"
            ev = {"type": "tool_stream" if expect_stream else "tool_call", "tool": name, "args": self._safe_args(args or {}), "ok": False, "error": err, "elapsed_ms": int((time.time() - start) * 1000), "trace_id": trace_id}
            self._trace.append(ev)
            return ToolResult(ok=False, tool_name=name, error=err, meta={"elapsed_ms": int((time.time() - start) * 1000)}), []

        fn = self._tools[name]
        norm_args = self._normalize_args(args or {})

        attempt = 0
        last_err = None
        while attempt <= retries:
            attempt += 1
            t0 = time.time()
            try:
                out = self._run_with_timeout(fn, norm_args, timeout_s)
                chunks: list[str] = []
                if expect_stream and isinstance(out, list) and all(isinstance(x, str) for x in out):
                    chunks = list(out)
                    final_out = "".join(chunks)
                else:
                    final_out = out

                if self._strict_json:
                    self._enforce_strict_json(final_out)

                elapsed_ms = int((time.time() - start) * 1000)
                ev = {"type": "tool_stream" if expect_stream else "tool_call", "tool": name, "args": self._safe_args(norm_args), "ok": True, "attempt": attempt, "elapsed_ms": elapsed_ms, "trace_id": trace_id}
                if expect_stream:
                    ev["chunks"] = len(chunks)
                self._trace.append(ev)
                return ToolResult(ok=True, tool_name=name, output=final_out, meta={"elapsed_ms": elapsed_ms, "attempt": attempt}), chunks
            except Exception as e:
                last_err = self._format_error(e)
                ev = {"type": "tool_stream" if expect_stream else "tool_call", "tool": name, "args": self._safe_args(norm_args), "ok": False, "attempt": attempt, "error": last_err, "elapsed_ms": int((time.time() - start) * 1000), "trace_id": trace_id}
                self._trace.append(ev)
                if attempt <= retries:
                    dt = time.time() - t0
                    if dt < 0.05:
                        time.sleep(0.05 - dt)

        elapsed_ms = int((time.time() - start) * 1000)
        return ToolResult(ok=False, tool_name=name, error=last_err or "unknown error", meta={"elapsed_ms": elapsed_ms, "attempt": attempt}), []

    def call_tool(self, name: str, args: Optional[Dict[str, Any]] = None, timeout_s: Optional[float] = None, retries: Optional[int] = None, trace_id: Optional[str] = None) -> ToolResult:
        if timeout_s is None:
            timeout_s = self._default_timeout_s
        if retries is None:
            retries = self._default_retries
        res, _ = self._call_impl(name, args, timeout_s, retries, trace_id, expect_stream=False)
        return res

    def call_tool_stream(self, name: str, args: Optional[Dict[str, Any]] = None, timeout_s: Optional[float] = None, retries: Optional[int] = None, trace_id: Optional[str] = None) -> Tuple[ToolResult, list[str]]:
        if timeout_s is None:
            timeout_s = self._default_timeout_s
        if retries is None:
            retries = self._default_retries
        return self._call_impl(name, args, timeout_s, retries, trace_id, expect_stream=True)

    # ---------- internals ----------
    def _normalize_args(self, args: Dict[str, Any]) -> Dict[str, Any]:
        norm: Dict[str, Any] = {}
        for k, v in (args or {}).items():
            if v is None:
                continue
            if isinstance(v, (int, float, str, bool)):
                norm[k] = v
            else:
                try:
                    norm[k] = json.loads(json.dumps(v))
                except Exception:
                    norm[k] = str(v)
        return norm

    def _safe_args(self, args: Dict[str, Any]) -> Dict[str, Any]:
        safe: Dict[str, Any] = {}
        for k, v in (args or {}).items():
            try:
                json.dumps(v)
                safe[k] = v
            except Exception:
                safe[k] = str(v)
        return safe

    def _format_error(self, e: Exception) -> str:
        if isinstance(e, ToolError):
            return f"ToolError: {e}"
        if isinstance(e, TimeoutError):
            return "TimeoutError: tool call timed out"
        return f"{type(e).__name__}: {e}"

    def _enforce_strict_json(self, out: Any) -> None:
        try:
            json.dumps(out)
        except Exception as e:
            raise ToolError(f"non-json-serializable tool output: {e}")

    def _run_with_timeout(self, fn: Callable[..., Any], args: Dict[str, Any], timeout_s: float) -> Any:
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
