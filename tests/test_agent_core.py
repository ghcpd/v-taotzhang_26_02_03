import time
import json
import pytest
from agent_core import AgentRunner, ToolError


def test_unknown_tool_call_and_stream():
    r = AgentRunner()
    res = r.call_tool("no_such_tool")
    assert not res.ok
    assert res.error == "unknown tool: no_such_tool"

    res2, chunks = r.call_tool_stream("no_such_tool")
    assert not res2.ok
    assert res2.error == "unknown tool: no_such_tool"
    assert chunks == []

    # trace entries exist and types match
    trace = r.get_trace()
    assert trace[-2]["type"] == "tool_call"
    assert trace[-1]["type"] == "tool_stream"


def test_retries_backoff_and_attempt_count():
    r = AgentRunner()

    # flaky tool that fails twice then succeeds
    state = {"calls": 0}

    def flaky():
        state["calls"] += 1
        if state["calls"] < 3:
            raise RuntimeError("fail")
        return "ok"

    r.register_tool("flaky", flaky)

    # With default retries (1), this should not be enough -> still fail after 2 attempts
    res_default = r.call_tool("flaky")
    assert not res_default.ok
    assert res_default.meta["attempt"] == 2

    # re-register with controlled retries (fresh state so counts start at 0)
    state2 = {"calls": 0}

    def flaky2():
        state2["calls"] += 1
        if state2["calls"] < 3:
            raise RuntimeError("fail")
        return "ok"

    r2 = AgentRunner()
    r2.register_tool("flaky2", flaky2)

    # With retries=2, it should succeed on the 3rd attempt
    res2 = r2.call_tool("flaky2", retries=2)
    assert res2.ok
    assert res2.meta["attempt"] == 3

    # test permanent failure and backoff elapsed
    def always_fail():
        raise RuntimeError("boom")

    r3 = AgentRunner()
    r3.register_tool("bad", always_fail)
    # default retries=1 -> two attempts
    start = time.time()
    res3 = r3.call_tool("bad")
    elapsed_ms = res3.meta.get("elapsed_ms", 0)
    # since backoff enforces at least ~50ms between attempts, elapsed should be >=45ms
    assert not res3.ok
    assert res3.meta["attempt"] == 2
    assert elapsed_ms >= 45


def test_stream_chunk_join_and_trace():
    r = AgentRunner()

    def streamer():
        return ["a", "b", "c"]

    r.register_tool("streamer", streamer)
    res, chunks = r.call_tool_stream("streamer")
    assert res.ok
    assert res.output == "abc"
    assert chunks == ["a", "b", "c"]

    trace = r.get_trace()
    last = trace[-1]
    assert last["type"] == "tool_stream"
    assert last["ok"] is True
    assert last["chunks"] == 3


def test_strict_json_enforcement():
    r = AgentRunner()
    r.enable_strict_json(True)

    def nonjson():
        return set([1, 2])

    r.register_tool("nonjson", nonjson)
    res = r.call_tool("nonjson")
    assert not res.ok
    assert res.error.startswith("ToolError: non-json-serializable tool output:")

    # stream mode also enforces strict json
    r2 = AgentRunner()
    r2.enable_strict_json(True)
    r2.register_tool("nonjson2", nonjson)
    res2, chunks = r2.call_tool_stream("nonjson2")
    assert not res2.ok
    assert res2.error.startswith("ToolError: non-json-serializable tool output:")
    assert chunks == []


def test_args_normalization_and_trace_args():
    r = AgentRunner()

    def accept_args(**kwargs):
        # simply return True; we're testing trace args rather than return value
        return True

    r.register_tool("accept", accept_args)

    r.call_tool("accept", args={"keep": 1, "drop": None, "s": set([1])})
    trace = r.get_trace()
    last = trace[-1]
    assert "drop" not in last["args"]
    # set should appear as its stringified form in safe args
    assert isinstance(last["args"]["s"], str)
