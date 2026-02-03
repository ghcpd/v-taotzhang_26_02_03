# Agent Core - Tool Runner with Retries, Timeouts & Tracing

A minimal, dependency-free agent core that executes named tools with optional retry logic, timeouts, and automatic tracing.

## Overview

`AgentRunner` is a lightweight execution engine that:

- **Registers and invokes tools** (Python callables) by name
- **Retries on failure** with configurable backoff (default 0.05s)
- **Enforces timeouts** (wall-time based)
- **Records execution traces** for debugging and auditing
- **Validates output** (optional strict JSON mode)
- **Handles streaming** tools that return `list[str]` as chunks

### Use Cases

- Building agent systems where tools are registered dynamically
- Implementing resilient tool-calling with automatic retries
- Collecting detailed execution traces for debugging
- Enforcing output constraints (e.g., JSON-serializable results)

## Quick Start

### Installation

```bash
# No external dependencies - just Python 3.7+
pip install -r requirements.txt

# For development/testing:
pip install -r requirements-dev.txt
```

### Basic Usage

```python
from agent_core import AgentRunner

# Create runner
runner = AgentRunner()

# Define a tool (any callable)
def my_tool(name: str = "world") -> str:
    return f"Hello, {name}!"

# Register it
runner.register_tool("greet", my_tool, description="Greets someone")

# Call it
result = runner.call_tool("greet", {"name": "Alice"})
assert result.ok
print(result.output)  # "Hello, Alice!"

# Check execution trace
trace = runner.get_trace()
print(trace[0]["elapsed_ms"])  # How long it took
```

### Configuration

```python
# Set defaults
runner.set_default_timeout(10.0)    # seconds
runner.set_default_retries(3)       # number of retries
runner.enable_strict_json(True)     # require JSON-serializable output

# Or override per call
result = runner.call_tool("my_tool", timeout_s=5.0, retries=2)
```

### Streaming Tools

Tools can return `list[str]` which are treated as stream chunks:

```python
def streaming_tool() -> list:
    return ["Hello", " ", "world"]

runner.register_tool("stream", streaming_tool)
result, chunks = runner.call_tool_stream("stream")

print(result.output)  # "Hello world" (joined)
print(chunks)         # ["Hello", " ", "world"] (original)
```

### Handling Failures

Tools that raise exceptions are automatically retried:

```python
def flaky_tool(p: float = 0.0):
    if p >= 1.0:
        raise RuntimeError("oops")
    return "ok"

runner.register_tool("flaky", flaky_tool)
runner.set_default_retries(3)

result = runner.call_tool("flaky", {"p": 1.0})
assert not result.ok
assert "RuntimeError" in result.error
print(result.meta["attempt"])  # 4 (1 initial + 3 retries)
```

### Execution Traces

Every tool call is recorded in the trace for debugging:

```python
runner.call_tool("my_tool", trace_id="request-123")

for rec in runner.get_trace():
    print(f"Tool: {rec['tool']}")
    print(f"  Status: {'OK' if rec['ok'] else 'FAILED'}")
    print(f"  Attempt: {rec['attempt']}")
    print(f"  Elapsed: {rec['elapsed_ms']}ms")
    if not rec['ok']:
        print(f"  Error: {rec['error']}")
```

Trace record format (tool_call):
```json
{
  "type": "tool_call",
  "tool": "my_tool",
  "args": {"key": "value"},
  "ok": true,
  "attempt": 1,
  "elapsed_ms": 42,
  "trace_id": "optional-id"
}
```

Trace record format (tool_stream):
```json
{
  "type": "tool_stream",
  "tool": "my_tool",
  "args": {},
  "ok": true,
  "attempt": 1,
  "elapsed_ms": 42,
  "trace_id": "optional-id",
  "chunks": 3
}
```

## API Reference

### AgentRunner

#### Configuration Methods

- `set_default_timeout(seconds: float) -> None`
  - Set default timeout for all tool calls (default: 2.0s)

- `set_default_retries(retries: int) -> None`
  - Set default number of retries for all tool calls (default: 1)

- `enable_strict_json(enabled: bool) -> None`
  - Enable/disable strict JSON validation of tool outputs

#### Tool Registration

- `register_tool(name: str, fn: Callable, description: str = "") -> None`
  - Register a tool function
  - Raises: `ValueError` (duplicate name, invalid name), `TypeError` (not callable)

- `list_tools() -> Dict[str, Dict[str, Any]]`
  - List all registered tools with metadata

#### Tool Execution

- `call_tool(name: str, args: Optional[Dict] = None, timeout_s: Optional[float] = None, retries: Optional[int] = None, trace_id: Optional[str] = None) -> ToolResult`
  - Call a tool synchronously
  - Returns: `ToolResult` (never raises exceptions)

- `call_tool_stream(name: str, args: Optional[Dict] = None, timeout_s: Optional[float] = None, retries: Optional[int] = None, trace_id: Optional[str] = None) -> Tuple[ToolResult, list[str]]`
  - Call a tool that may return stream chunks (`list[str]`)
  - Returns: `(ToolResult, chunks)` where chunks are extracted if output is `list[str]`

#### Tracing

- `get_trace() -> list[dict]`
  - Get execution trace (copy to prevent accidental mutation)

### ToolResult

```python
@dataclass
class ToolResult:
    ok: bool                           # Whether tool succeeded
    tool_name: str                     # Name of the tool
    output: Any = None                 # Tool output (if ok)
    error: Optional[str] = None        # Error message (if not ok)
    meta: Optional[Dict[str, Any]] = None  # Metadata (elapsed_ms, attempt)
```

### ToolError

```python
class ToolError(Exception):
    """Raised for tool-specific errors (e.g., non-JSON output in strict mode)."""
    pass
```

## Running Tests

### Quick Test

```bash
# Unix/Linux/macOS
bash run_tests.sh

# Windows (PowerShell)
powershell -ExecutionPolicy Bypass -File run_tests.ps1

# Or directly with pytest
pytest tests/test_agent_core.py -v
```

### Test Coverage

The test suite (`tests/test_agent_core.py`) includes:

- **Tool registration**: duplicate detection, invalid names, non-callable
- **Unknown tools**: error handling for missing tools
- **Successful calls**: basic execution, complex arguments, return values
- **Retries**: eventual success, all failures, backoff timing, attempt tracking
- **Timeouts**: timeout detection, per-call overrides, trace recording
- **Strict JSON**: non-JSON output rejection, valid output acceptance
- **Streaming**: chunk extraction, non-stream lists, chunk counting
- **Traces**: trace format, accumulation, trace_id recording, JSON safety
- **Error formatting**: ToolError, TimeoutError, generic exceptions
- **Configuration**: default timeout, default retries, strict JSON mode
- **Edge cases**: zero retries, None args, empty args, very long output

Run with coverage report:
```bash
pytest tests/test_agent_core.py --cov=agent_core --cov-report=html
open htmlcov/index.html
```

## Design Notes

### Why Wall-Time Timeout?

The timeout check is wall-time based (after tool execution completes) rather than true async timeout. This is intentional for simplicity:

- No async/threading overhead
- Works with any Python callable
- Still catches genuinely slow tools
- Suitable for agent-like use cases

### Backoff Strategy

Retries use a fixed 0.05s backoff to avoid retry storms. This is not exponential because:

- Simplifies the implementation
- Sufficient for transient failures
- No configuration complexity
- Predictable timing for tests

### Trace Safety

Trace records are JSON-safe:

- Tool arguments are validated before recording
- Non-JSON-serializable args are stringified
- Trace can always be serialized for logging/storage

## Architecture

### Before Refactor

The original implementation had significant duplication:

- **Blocks A/A'**: Argument normalization (duplicated in `call_tool` and `call_tool_stream`)
- **Blocks B/B'**: Strict JSON validation (duplicated)
- **Blocks C/C'**: Error trace recording (duplicated)
- **Retry loops**: Complete duplication of retry/backoff logic
- **Unknown tool handling**: Repeated in both methods

### After Refactor

The refactored version consolidates duplicated logic:

```
Helper Functions (Extracted)
├── _normalize_args()           # Arg normalization
├── _validate_strict_json()     # JSON validation
├── _apply_output_adapter()     # Stream extraction
├── _make_trace_record()        # Trace building
└── _safe_args_for_trace()      # Safe tracing

AgentRunner
├── Public API (unchanged)
│   ├── call_tool()
│   ├── call_tool_stream()
│   └── configuration methods
└── Internal Implementation
    └── _call_tool_internal()   # Universal retry loop
```

**Benefits**:

- **50% less code** (~180 lines → 110 lines)
- **Single retry loop** handles both modes
- **No duplication** of validation/tracing logic
- **Easier to extend** with new modes (batch, async, etc.)
- **Clearer invariants** (trace format, backoff timing, etc.)

## License

MIT (or as applicable to your project)

## Contributing

When adding features:

1. Ensure all existing tests pass
2. Add tests for new behavior
3. Keep changes focused and backward-compatible
4. Update this README with examples

## Troubleshooting

### "Tool took longer than timeout but returned successfully"

This is expected! Timeouts are checked after execution completes (wall-time based).
The tool is not forcefully interrupted. If you need true pre-emptive timeouts, consider
wrapping tools with `multiprocessing` or `asyncio`.

### "Why are tools retried even after strict JSON fails?"

Because strict JSON validation occurs after the tool returns. If output is not JSON-serializable,
it's treated like any other exception and triggers retries (which will fail identically unless
the tool is non-deterministic).

### "How do I trace only failed tools?"

Filter the trace:

```python
failed_calls = [rec for rec in runner.get_trace() if not rec['ok']]
```

### "Can I use async tools?"

Not directly (the runner is synchronous). You can:

1. Wrap async tools with `asyncio.run()`
2. Use `concurrent.futures` to wrap tools
3. Or extend AgentRunner with an async version
