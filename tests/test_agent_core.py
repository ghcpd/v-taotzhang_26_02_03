import time
import pytest
from agent_core import AgentRunner, ToolError


def test_register_tool():
    runner = AgentRunner()
    runner.register_tool("echo", lambda x: x, "Echo tool")
    assert "echo" in runner.list_tools()


def test_unknown_tool():
    runner = AgentRunner()
    result = runner.call_tool("unknown")
    assert not result.ok
    assert result.error == "unknown tool: unknown"
    assert result.tool_name == "unknown"
    trace = runner.get_trace()
    assert len(trace) == 1
    assert trace[0]["type"] == "tool_call"
    assert trace[0]["tool"] == "unknown"
    assert not trace[0]["ok"]
    assert trace[0]["error"] == "unknown tool: unknown"
    assert "attempt" not in trace[0]  # No attempt for unknown tool


def test_successful_call():
    runner = AgentRunner()
    runner.register_tool("echo", lambda text: text)
    result = runner.call_tool("echo", {"text": "hello"})
    assert result.ok
    assert result.output == "hello"
    assert result.tool_name == "echo"
    trace = runner.get_trace()
    assert len(trace) == 1
    assert trace[0]["type"] == "tool_call"
    assert trace[0]["tool"] == "echo"
    assert trace[0]["ok"]
    assert trace[0]["attempt"] == 1
    assert "chunks" not in trace[0]


def failing_tool():
    raise RuntimeError("fail")


def test_retry_on_failure():
    runner = AgentRunner()
    runner.register_tool("fail", failing_tool)
    result = runner.call_tool("fail", retries=2)
    assert not result.ok
    assert "RuntimeError: fail" in result.error
    trace = runner.get_trace()
    assert len(trace) == 3  # 3 attempts
    for i, t in enumerate(trace):
        assert t["type"] == "tool_call"
        assert t["tool"] == "fail"
        assert not t["ok"]
        assert t["attempt"] == i + 1
        assert "RuntimeError: fail" in t["error"]


def test_strict_json_enabled():
    runner = AgentRunner()
    runner.enable_strict_json(True)
    runner.register_tool("bad", lambda: object())  # Not JSON serializable
    result = runner.call_tool("bad")
    assert not result.ok
    assert "ToolError: non-json-serializable tool output" in result.error


def test_strict_json_disabled():
    runner = AgentRunner()
    runner.enable_strict_json(False)
    runner.register_tool("bad", lambda: object())
    result = runner.call_tool("bad")
    assert result.ok
    assert result.output is not None


def test_call_tool_stream_non_list():
    runner = AgentRunner()
    runner.register_tool("echo", lambda text: text)
    result, chunks = runner.call_tool_stream("echo", {"text": "hello"})
    assert result.ok
    assert result.output == "hello"
    assert chunks == []
    trace = runner.get_trace()
    assert len(trace) == 1
    assert trace[0]["type"] == "tool_stream"
    assert trace[0]["chunks"] == 0


def test_call_tool_stream_list():
    runner = AgentRunner()
    runner.register_tool("stream", lambda: ["a", "b", "c"])
    result, chunks = runner.call_tool_stream("stream")
    assert result.ok
    assert result.output == "abc"
    assert chunks == ["a", "b", "c"]
    trace = runner.get_trace()
    assert len(trace) == 1
    assert trace[0]["type"] == "tool_stream"
    assert trace[0]["chunks"] == 3


def test_call_tool_stream_unknown():
    runner = AgentRunner()
    result, chunks = runner.call_tool_stream("unknown")
    assert not result.ok
    assert result.error == "unknown tool: unknown"
    assert chunks == []
    trace = runner.get_trace()
    assert len(trace) == 1
    assert trace[0]["type"] == "tool_stream"
    assert not trace[0]["ok"]


def test_call_tool_stream_retry():
    runner = AgentRunner()
    runner.register_tool("fail", failing_tool)
    result, chunks = runner.call_tool_stream("fail", retries=1)
    assert not result.ok
    assert chunks == []
    trace = runner.get_trace()
    assert len(trace) == 2  # 2 attempts


def test_trace_args_safe():
    runner = AgentRunner()
    runner.register_tool("echo", lambda **kwargs: kwargs)
    # Args with non-json
    result = runner.call_tool("echo", {"arg": object()})
    assert result.ok
    trace = runner.get_trace()
    assert "object" in trace[0]["args"]["arg"]  # Safed


def slow_tool():
    time.sleep(0.1)


def test_timeout():
    runner = AgentRunner()
    runner.register_tool("slow", slow_tool)
    runner.set_default_timeout(0.01)
    result = runner.call_tool("slow")
    assert not result.ok
    assert "TimeoutError: tool call timed out" in result.error