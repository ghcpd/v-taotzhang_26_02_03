# Agent Runner (oswe-vscode-prime)

A minimal AgentRunner that calls registered tools (callables) with timeouts, retries, and tracing.

Features
- Register named tools (callables)
- Call tools with optional timeout and retries
- Trace tool calls (success/failure, attempts, elapsed ms, optional chunks for stream mode)
- Strict JSON mode to enforce tool outputs be JSON-serializable

Usage
- Register a tool:

```python
from agent_core import AgentRunner

r = AgentRunner()

def my_tool(x):
    return x * 2

r.register_tool("double", my_tool)
```

- Call a tool:

```python
res = r.call_tool("double", args={"x": 3})
print(res.ok, res.output)
```

- Call a stream tool:

```python
res, chunks = r.call_tool_stream("streamer")
```

Run tests
- Make sure you have dev requirements installed (see `requirements-dev.txt`)
- Run tests:
  - Unix/macOS: `./run_tests.sh`
  - Windows PowerShell: `./run_tests.ps1`


Project layout
- `agent_core.py` - main implementation
- `tests/` - pytest test suite
- `REFACTOR_PLAN.md` - short plan of the refactor

