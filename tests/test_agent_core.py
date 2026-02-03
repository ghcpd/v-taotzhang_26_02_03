"""
Comprehensive tests for agent_core.py

Tests verify all behavior is preserved from the original implementation:
- Unknown tool handling
- Retry and backoff behavior
- Trace format (both call_tool and call_tool_stream)
- Strict JSON enforcement
- Stream chunk handling
- Timeout behavior
- Error formatting
"""

import pytest
import time
import json
from typing import Any, Dict

# Import the agent core components
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent_core import AgentRunner, ToolResult, ToolError


# ---------- test tools ----------

def tool_success(value: str = "ok") -> str:
    """Tool that always succeeds."""
    return value


def tool_failure(p: float = 1.0) -> str:
    """Tool that fails if p >= 1.0."""
    if float(p) >= 1.0:
        raise RuntimeError("forced failure")
    return "ok"


def tool_slow(delay_s: float = 0.01) -> str:
    """Tool that takes time."""
    time.sleep(float(delay_s))
    return "done"


def tool_echo(text: str = "", times: int = 1) -> str:
    """Tool that echoes text multiple times."""
    return text * int(times)


def tool_stream_chunks() -> list:
    """Tool that returns stream chunks as list[str]."""
    return ["hello", " ", "world"]


def tool_stream_non_string_list() -> list:
    """Tool that returns a list but not all strings."""
    return [1, 2, 3]


def tool_json_error_output() -> dict:
    """Tool that returns something non-JSON-serializable."""
    import datetime
    return {"time": datetime.datetime.now()}


def tool_complex_args(data: dict = None, items: list = None) -> str:
    """Tool that accepts complex args."""
    return f"got {len(data or {})} items and {len(items or [])}"


# ---------- tests: tool registration ----------

class TestToolRegistration:
    """Test tool registration functionality."""

    def test_register_tool_success(self):
        """Test successful tool registration."""
        runner = AgentRunner()
        runner.register_tool("test", tool_success)
        assert "test" in runner.list_tools()

    def test_register_tool_duplicate_name(self):
        """Test that duplicate registration raises error."""
        runner = AgentRunner()
        runner.register_tool("test", tool_success)
        with pytest.raises(ValueError, match="already registered"):
            runner.register_tool("test", tool_failure)

    def test_register_tool_invalid_name(self):
        """Test that invalid names are rejected."""
        runner = AgentRunner()
        with pytest.raises(ValueError, match="must be a non-empty string"):
            runner.register_tool("", tool_success)
        with pytest.raises(ValueError, match="must be a non-empty string"):
            runner.register_tool(None, tool_success)

    def test_register_tool_not_callable(self):
        """Test that non-callable raises error."""
        runner = AgentRunner()
        with pytest.raises(TypeError, match="must be callable"):
            runner.register_tool("test", "not a function")

    def test_list_tools_sorted(self):
        """Test that list_tools returns sorted results."""
        runner = AgentRunner()
        runner.register_tool("zulu", tool_success)
        runner.register_tool("alpha", tool_failure)
        runner.register_tool("bravo", tool_slow)
        tools = runner.list_tools()
        assert list(tools.keys()) == ["alpha", "bravo", "zulu"]


# ---------- tests: unknown tool ----------

class TestUnknownTool:
    """Test handling of unknown tool calls."""

    def test_call_tool_unknown(self):
        """Test that calling unknown tool returns error."""
        runner = AgentRunner()
        result = runner.call_tool("nonexistent")
        assert not result.ok
        assert result.error == "unknown tool: nonexistent"
        assert "elapsed_ms" in result.meta

    def test_call_tool_stream_unknown(self):
        """Test that calling unknown tool in stream mode returns error."""
        runner = AgentRunner()
        result, chunks = runner.call_tool_stream("nonexistent")
        assert not result.ok
        assert result.error == "unknown tool: nonexistent"
        assert chunks == []

    def test_unknown_tool_trace_call(self):
        """Test trace format for unknown tool in call_tool."""
        runner = AgentRunner()
        runner.call_tool("missing", {"key": "value"})
        trace = runner.get_trace()
        assert len(trace) == 1
        rec = trace[0]
        assert rec["type"] == "tool_call"
        assert rec["tool"] == "missing"
        assert rec["ok"] is False
        assert rec["error"] == "unknown tool: missing"
        assert rec["attempt"] == 1

    def test_unknown_tool_trace_stream(self):
        """Test trace format for unknown tool in call_tool_stream."""
        runner = AgentRunner()
        runner.call_tool_stream("missing")
        trace = runner.get_trace()
        assert len(trace) == 1
        rec = trace[0]
        assert rec["type"] == "tool_stream"
        assert rec["ok"] is False
        assert "chunks" not in rec  # chunks only on success


# ---------- tests: successful calls ----------

class TestSuccessfulCalls:
    """Test successful tool execution."""

    def test_call_tool_success(self):
        """Test successful tool call."""
        runner = AgentRunner()
        runner.register_tool("test", tool_success)
        result = runner.call_tool("test", {"value": "hello"})
        assert result.ok
        assert result.output == "hello"
        assert result.error is None
        assert result.meta["attempt"] == 1
        assert "elapsed_ms" in result.meta

    def test_call_tool_with_args(self):
        """Test tool call with various argument types."""
        runner = AgentRunner()
        runner.register_tool("echo", tool_echo)
        result = runner.call_tool("echo", {"text": "abc", "times": 3})
        assert result.ok
        assert result.output == "abcabcabc"

    def test_call_tool_complex_args(self):
        """Test tool call with complex arguments."""
        runner = AgentRunner()
        runner.register_tool("complex", tool_complex_args)
        result = runner.call_tool("complex", {"data": {"a": 1, "b": 2}, "items": [1, 2, 3]})
        assert result.ok
        assert "got 2 items" in result.output

    def test_trace_success_call_tool(self):
        """Test trace record for successful call_tool."""
        runner = AgentRunner()
        runner.register_tool("test", tool_success)
        runner.call_tool("test", {"value": "result"})
        trace = runner.get_trace()
        assert len(trace) == 1
        rec = trace[0]
        assert rec["type"] == "tool_call"
        assert rec["tool"] == "test"
        assert rec["ok"] is True
        assert rec["attempt"] == 1
        assert rec["elapsed_ms"] >= 0
        assert "error" not in rec
        assert "chunks" not in rec

    def test_trace_success_call_tool_stream(self):
        """Test trace record for successful call_tool_stream."""
        runner = AgentRunner()
        runner.register_tool("stream", tool_stream_chunks)
        runner.call_tool_stream("stream")
        trace = runner.get_trace()
        assert len(trace) == 1
        rec = trace[0]
        assert rec["type"] == "tool_stream"
        assert rec["ok"] is True
        assert "chunks" in rec
        assert rec["chunks"] == 3  # stream chunks are extracted


# ---------- tests: retries ----------

class TestRetries:
    """Test retry behavior and backoff."""

    def test_retry_with_eventual_success(self):
        """Test that retries work when tool eventually succeeds."""
        attempt_count = [0]

        def flaky_tool():
            attempt_count[0] += 1
            if attempt_count[0] < 3:
                raise RuntimeError("try again")
            return "success"

        runner = AgentRunner()
        runner.register_tool("flaky", flaky_tool)
        runner.set_default_retries(3)

        result = runner.call_tool("flaky")
        assert result.ok
        assert result.output == "success"
        assert result.meta["attempt"] == 3

    def test_retry_all_failures(self):
        """Test retry with all attempts failing."""
        runner = AgentRunner()
        runner.register_tool("fail", tool_failure)
        runner.set_default_retries(2)

        result = runner.call_tool("fail", {"p": 1.0})
        assert not result.ok
        assert "RuntimeError: forced failure" in result.error
        assert result.meta["attempt"] == 3  # 1 initial + 2 retries

    def test_retry_backoff_timing(self):
        """Test that backoff timing is applied between retries."""
        attempt_times = []

        def tracking_fail():
            attempt_times.append(time.time())
            raise RuntimeError("fail")

        runner = AgentRunner()
        runner.register_tool("fail", tracking_fail)
        runner.set_default_retries(2)
        runner.set_default_timeout(10)  # Large timeout to avoid timeout errors

        start = time.time()
        runner.call_tool("fail")
        elapsed = time.time() - start

        # With 2 retries, we expect at least 0.05s * 2 = 0.1s of backoff
        # (may be slightly more due to execution time)
        assert elapsed >= 0.08, f"Expected at least 0.08s of backoff, got {elapsed}"

    def test_trace_records_all_attempts(self):
        """Test that trace records each attempt separately."""
        runner = AgentRunner()
        runner.register_tool("fail", tool_failure)
        runner.set_default_retries(2)

        runner.call_tool("fail")
        trace = runner.get_trace()

        # Should have 3 trace records (1 initial + 2 retries)
        assert len(trace) == 3
        for i, rec in enumerate(trace):
            assert rec["attempt"] == i + 1
            assert rec["ok"] is False
            assert rec["error"] == "RuntimeError: forced failure"

    def test_retry_respected_per_call(self):
        """Test that retries can be set per call."""
        runner = AgentRunner()
        runner.register_tool("fail", tool_failure)
        runner.set_default_retries(1)

        # Override with higher retry count
        runner.call_tool("fail", timeout_s=10, retries=3)
        trace = runner.get_trace()
        assert len(trace) == 4  # 1 initial + 3 retries


# ---------- tests: timeout ----------

class TestTimeout:
    """Test timeout behavior."""

    def test_timeout_exceeded(self):
        """Test that timeout is detected and reported."""
        runner = AgentRunner()
        runner.register_tool("slow", tool_slow)
        runner.set_default_timeout(0.001)  # Very short timeout

        result = runner.call_tool("slow", {"delay_s": 0.05})
        assert not result.ok
        assert "TimeoutError" in result.error

    def test_timeout_per_call(self):
        """Test that timeout can be set per call."""
        runner = AgentRunner()
        runner.register_tool("slow", tool_slow)
        runner.set_default_timeout(10)  # Long default

        result = runner.call_tool("slow", {"delay_s": 0.05}, timeout_s=0.001)
        assert not result.ok
        assert "TimeoutError" in result.error

    def test_trace_timeout_error(self):
        """Test trace records timeout errors."""
        runner = AgentRunner()
        runner.register_tool("slow", tool_slow)
        runner.set_default_retries(0)  # No retries for this test
        runner.call_tool("slow", {"delay_s": 0.05}, timeout_s=0.001)
        trace = runner.get_trace()
        assert len(trace) == 1
        assert trace[0]["ok"] is False
        assert "TimeoutError" in trace[0]["error"]


# ---------- tests: strict JSON ----------

class TestStrictJSON:
    """Test strict JSON enforcement."""

    def test_strict_json_disabled_by_default(self):
        """Test that strict JSON is disabled by default."""
        runner = AgentRunner()
        runner.register_tool("bad_json", tool_json_error_output)
        result = runner.call_tool("bad_json")
        assert result.ok  # Should succeed without strict JSON

    def test_strict_json_enabled_rejects(self):
        """Test that strict JSON mode rejects non-serializable output."""
        runner = AgentRunner()
        runner.register_tool("bad_json", tool_json_error_output)
        runner.enable_strict_json(True)

        result = runner.call_tool("bad_json")
        assert not result.ok
        assert "ToolError" in result.error
        assert "non-json-serializable" in result.error

    def test_strict_json_allows_valid(self):
        """Test that strict JSON allows valid JSON."""
        runner = AgentRunner()
        runner.register_tool("test", tool_success)
        runner.enable_strict_json(True)

        result = runner.call_tool("test", {"value": "valid"})
        assert result.ok
        assert result.output == "valid"

    def test_strict_json_trace_records_error(self):
        """Test that strict JSON errors are traced."""
        runner = AgentRunner()
        runner.register_tool("bad_json", tool_json_error_output)
        runner.enable_strict_json(True)
        runner.set_default_retries(0)  # No retries for this test

        runner.call_tool("bad_json")
        trace = runner.get_trace()
        assert len(trace) == 1
        assert trace[0]["ok"] is False
        assert "ToolError" in trace[0]["error"]

    def test_strict_json_triggers_retry(self):
        """Test that strict JSON failures trigger retries."""
        runner = AgentRunner()
        runner.register_tool("bad_json", tool_json_error_output)
        runner.enable_strict_json(True)
        runner.set_default_retries(2)

        runner.call_tool("bad_json")
        trace = runner.get_trace()
        # Should have 3 records (1 initial + 2 retries), all failures
        assert len(trace) == 3
        for rec in trace:
            assert rec["ok"] is False


# ---------- tests: streaming ----------

class TestStreaming:
    """Test stream chunk handling."""

    def test_stream_extracts_chunks(self):
        """Test that stream chunks are extracted from list[str]."""
        runner = AgentRunner()
        runner.register_tool("stream", tool_stream_chunks)

        result, chunks = runner.call_tool_stream("stream")
        assert result.ok
        assert chunks == ["hello", " ", "world"]
        assert result.output == "hello world"  # Joined output

    def test_stream_non_string_list_passthrough(self):
        """Test that non-string lists are passed through."""
        runner = AgentRunner()
        runner.register_tool("stream", tool_stream_non_string_list)

        result, chunks = runner.call_tool_stream("stream")
        assert result.ok
        assert chunks == []  # No chunks extracted
        assert result.output == [1, 2, 3]  # Original output

    def test_stream_trace_includes_chunk_count(self):
        """Test that stream trace includes chunk count on success."""
        runner = AgentRunner()
        runner.register_tool("stream", tool_stream_chunks)

        runner.call_tool_stream("stream")
        trace = runner.get_trace()
        assert len(trace) == 1
        assert trace[0]["type"] == "tool_stream"
        assert trace[0]["ok"] is True
        assert trace[0]["chunks"] == 3

    def test_stream_trace_no_chunks_on_non_stream(self):
        """Test that non-stream output doesn't have chunks in trace."""
        runner = AgentRunner()
        runner.register_tool("stream", tool_stream_non_string_list)

        runner.call_tool_stream("stream")
        trace = runner.get_trace()
        assert len(trace) == 1
        assert trace[0]["ok"] is True
        assert "chunks" not in trace[0]  # No chunks field

    def test_stream_empty_list_no_chunks(self):
        """Test streaming with empty list."""
        def empty_stream():
            return []

        runner = AgentRunner()
        runner.register_tool("empty", empty_stream)

        result, chunks = runner.call_tool_stream("empty")
        assert result.ok
        assert chunks == []
        assert result.output == ""


# ---------- tests: trace ----------

class TestTrace:
    """Test trace recording and retrieval."""

    def test_trace_includes_trace_id(self):
        """Test that trace_id is recorded in trace."""
        runner = AgentRunner()
        runner.register_tool("test", tool_success)

        runner.call_tool("test", trace_id="my-trace-123")
        trace = runner.get_trace()
        assert trace[0]["trace_id"] == "my-trace-123"

    def test_trace_copy_returned(self):
        """Test that get_trace returns a copy."""
        runner = AgentRunner()
        runner.register_tool("test", tool_success)

        runner.call_tool("test")
        trace1 = runner.get_trace()
        trace1.append({"fake": "record"})  # Modify returned trace

        trace2 = runner.get_trace()
        assert len(trace2) == 1  # Original should be unchanged
        assert trace2[0]["tool"] == "test"

    def test_trace_accumulates(self):
        """Test that multiple calls accumulate in trace."""
        runner = AgentRunner()
        runner.register_tool("test", tool_success)

        runner.call_tool("test", {"value": "1"})
        runner.call_tool("test", {"value": "2"})
        runner.call_tool("test", {"value": "3"})

        trace = runner.get_trace()
        assert len(trace) == 3
        assert all(rec["ok"] is True for rec in trace)

    def test_trace_args_safe_for_json(self):
        """Test that trace args are JSON-safe."""
        runner = AgentRunner()
        runner.register_tool("test", tool_success)

        # Pass an argument that's not directly JSON serializable
        import datetime
        runner.call_tool("test", {"date": datetime.datetime.now()})

        trace = runner.get_trace()
        # Should not raise when serializing trace
        trace_json = json.dumps(trace)
        assert trace_json is not None


# ---------- tests: error formatting ----------

class TestErrorFormatting:
    """Test error message formatting."""

    def test_tool_error_formatted(self):
        """Test that ToolError is formatted correctly."""
        runner = AgentRunner()
        runner.enable_strict_json(True)
        runner.register_tool("bad", tool_json_error_output)

        result = runner.call_tool("bad")
        assert result.error.startswith("ToolError:")

    def test_timeout_error_formatted(self):
        """Test that TimeoutError is formatted correctly."""
        runner = AgentRunner()
        runner.register_tool("slow", tool_slow)

        result = runner.call_tool("slow", {"delay_s": 0.05}, timeout_s=0.001)
        assert result.error == "TimeoutError: tool call timed out"

    def test_generic_error_formatted(self):
        """Test that generic exceptions are formatted."""
        def raise_value_error():
            raise ValueError("something wrong")

        runner = AgentRunner()
        runner.register_tool("bad", raise_value_error)

        result = runner.call_tool("bad")
        assert "ValueError: something wrong" in result.error


# ---------- tests: configuration ----------

class TestConfiguration:
    """Test runner configuration."""

    def test_set_default_timeout(self):
        """Test setting default timeout."""
        runner = AgentRunner()
        runner.set_default_timeout(5.0)
        runner.register_tool("slow", tool_slow)

        # Should not timeout with longer default
        result = runner.call_tool("slow", {"delay_s": 0.01})
        assert result.ok

    def test_set_default_retries(self):
        """Test setting default retries."""
        runner = AgentRunner()
        runner.set_default_retries(5)
        runner.register_tool("fail", tool_failure)

        runner.call_tool("fail")
        trace = runner.get_trace()
        # 1 initial + 5 retries = 6 attempts
        assert len(trace) == 6

    def test_enable_strict_json(self):
        """Test enabling strict JSON mode."""
        runner = AgentRunner()
        runner.register_tool("bad", tool_json_error_output)

        # Should fail with strict JSON
        runner.enable_strict_json(True)
        result = runner.call_tool("bad")
        assert not result.ok


# ---------- tests: edge cases ----------

class TestEdgeCases:
    """Test edge cases and boundary conditions."""

    def test_zero_retries(self):
        """Test with zero retries (only one attempt)."""
        runner = AgentRunner()
        runner.register_tool("fail", tool_failure)
        runner.set_default_retries(0)

        result = runner.call_tool("fail")
        trace = runner.get_trace()
        assert len(trace) == 1
        assert trace[0]["attempt"] == 1

    def test_none_args(self):
        """Test that None args are handled."""
        runner = AgentRunner()
        runner.register_tool("test", lambda: "ok")

        result = runner.call_tool("test", None)
        assert result.ok

    def test_empty_args(self):
        """Test that empty args are handled."""
        runner = AgentRunner()
        runner.register_tool("test", lambda: "ok")

        result = runner.call_tool("test", {})
        assert result.ok

    def test_args_none_values_skipped(self):
        """Test that None values in args are filtered out."""
        def capture_kwargs(**kwargs):
            return json.dumps(kwargs)

        runner = AgentRunner()
        runner.register_tool("capture", capture_kwargs)

        result = runner.call_tool("capture", {"a": 1, "b": None, "c": "test"})
        assert result.ok
        output = json.loads(result.output)
        assert "a" in output
        assert "c" in output
        assert "b" not in output

    def test_very_long_output(self):
        """Test with very long output."""
        runner = AgentRunner()
        runner.register_tool("long", lambda: "x" * 1000000)

        result = runner.call_tool("long")
        assert result.ok
        assert len(result.output) == 1000000


if __name__ == "__main__":
    # Run with: pytest tests/test_agent_core.py -v
    pytest.main([__file__, "-v"])
