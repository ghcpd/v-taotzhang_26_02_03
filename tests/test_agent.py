import time
import json
import pytest
from agent_core import AgentRunner, ToolError


def test_unknown_tool():
    a = AgentRunner()
    res = a.call_tool("nope")
    assert not res.ok
    assert "unknown tool" in res.error


def test_retry_and_backoff():
    a = AgentRunner()
    def bad(count=[0]):
        count[0]+=1
        if count[0]<3:
            raise RuntimeError("fail")
        return "ok"
    a.register_tool("bad", bad)
    res = a.call_tool("bad", retries=2)
    assert res.ok
    assert res.meta["attempt"]==3


def test_trace_shapes():
    a = AgentRunner()
    a.register_tool("e", lambda: "x")
    r = a.call_tool("e")
    t = a.get_trace()
    assert any(x["type"]=="tool_call" and x["ok"] for x in t)


def test_strict_json():
    a = AgentRunner()
    def bad_out():
        return set([1,2])
    a.register_tool("s", bad_out)
    a.enable_strict_json(True)
    r = a.call_tool("s")
    assert not r.ok
    assert "non-json-serializable" in r.error


def test_stream_joining():
    a = AgentRunner()
    a.register_tool("stream", lambda: ["a","b","c"])
    r, chunks = a.call_tool_stream("stream")
    assert r.ok
    assert chunks==["a","b","c"]
    assert r.output=="abc"
