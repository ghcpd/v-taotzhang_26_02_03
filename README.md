# Agent Runner Core

This is a minimal Python agent runner core that executes tools (callables) with optional retry, timeout, and tracing.

## Overview

The `AgentRunner` class allows registering tools and calling them with standardized results, error handling, and tracing.

## Usage

```python
from agent_core import AgentRunner

runner = AgentRunner()
runner.register_tool("echo", lambda text: text, "Echoes the input")

result = runner.call_tool("echo", {"text": "hello"})
if result.ok:
    print(result.output)  # "hello"
else:
    print(result.error)
```

For streaming tools that return a list of strings:

```python
result, chunks = runner.call_tool_stream("stream_tool")
```

## Running Tests

Run the tests using the provided script:

- On Windows: `.\run_tests.ps1`
- On Unix: `./run_tests.sh`