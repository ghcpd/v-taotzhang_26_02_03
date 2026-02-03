# Agent Core Refactor Plan

## Problem Analysis

### Current Duplication Points

The original code has significant duplication across `call_tool()` and `call_tool_stream()`:

| Block | call_tool | call_tool_stream | Purpose |
|-------|-----------|------------------|---------|
| **A** / **A'** | Lines 103-112 | Lines 196-205 | Argument normalization (identical logic) |
| **B** / **B'** | Lines 125-128 | Lines 218-221 | Strict JSON enforcement (identical logic) |
| **C** / **C'** | Lines 133-143 | Lines 226-236 | Error trace recording (nearly identical) |
| **Retry Loop** | Lines 117-150 | Lines 209-256 | Complete duplication of retry/backoff pattern |
| **Unknown Tool** | Lines 95-103 | Lines 188-196 | Repeated unknown tool error handling |
| **Param Defaults** | Lines 86-89 | Lines 179-182 | Parameter initialization (identical) |

### Current Control Flow Issues

1. **Implicit invariants**: Trace shape varies slightly between call modes, making it hard to reason about.
2. **Stream handling**: The list-to-chunks conversion is buried in the retry loop.
3. **Error formatting**: `_format_error()` exists but error recording is scattered.
4. **Backoff timing**: Hardcoded 0.05s backoff is unclear.
5. **Timeout simulation**: Timeout check happens after execution (non-blocking, but confusing).

---

## Refactor Strategy

### Key Principles

1. **Extract Reusable Components**: Create helper functions/classes for:
   - Argument normalization
   - Trace record building
   - Retry loop execution
   - Output adaptation (stream vs. regular)
   - Strict JSON validation

2. **Separate Concerns**: 
   - Input validation and normalization
   - Tool execution with timeout
   - Error handling and formatting
   - Trace recording
   - Output post-processing

3. **Preserve Behavior**:
   - No changes to public APIs
   - Trace fields remain identical
   - Retry semantics unchanged
   - Error messages preserved
   - Backoff timing unchanged

---

## Decomposition Plan

### New Structure

```
agent_core.py (refactored)
├── Exceptions & Data Classes
│   ├── ToolError
│   └── ToolResult
├── Helper Functions (internal)
│   ├── _normalize_args()
│   ├── _validate_strict_json()
│   ├── _apply_output_adapter() [new]
│   ├── _build_trace_record() [new]
│   └── _create_unknown_tool_result() [new]
└── AgentRunner
    ├── Configuration (public)
    ├── Tool Registration (public)
    ├── Core Tool Calling (public + refactored internals)
    │   ├── call_tool() → delegates to _call_tool_internal()
    │   ├── call_tool_stream() → delegates to _call_tool_internal()
    │   └── _call_tool_internal() [new]
    └── Utilities (private)
```

### Helper Functions

```python
def _normalize_args(args: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize tool arguments: skip None, keep primitives, JSON-ify others."""

def _validate_strict_json(output: Any) -> None:
    """Raise ToolError if output is not JSON-serializable (when strict mode enabled)."""

def _apply_output_adapter(output: Any, adapter_name: str) -> Tuple[Any, Any]:
    """
    Apply output adapter. 
    Returns (final_output, adapter_meta).
    Adapters: 'stream' (list[str] → chunks), 'none' (pass-through).
    """

def _build_trace_record(
    call_type: str,
    tool_name: str,
    norm_args: Dict[str, Any],
    ok: bool,
    attempt: int,
    elapsed_ms: int,
    trace_id: Optional[str],
    error: Optional[str] = None,
    extra: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Build a trace record with all necessary fields."""

def _create_unknown_tool_result(name: str, start_time: float, trace_id: Optional[str]) -> Tuple[ToolResult, Dict]:
    """Handle unknown tool case, return result and trace record."""
```

### Internal Retry Loop

```python
def _call_tool_internal(
    self,
    name: str,
    args: Dict[str, Any],
    timeout_s: float,
    retries: int,
    trace_id: Optional[str],
    call_type: str = "tool_call",  # "tool_call" or "tool_stream"
    output_adapter: str = "none"    # "none" or "stream"
) -> Tuple[ToolResult, list[str]]:
    """
    Universal retry loop for tool execution.
    
    Params:
    - call_type: "tool_call" or "tool_stream" (for trace)
    - output_adapter: "none" (return output as-is) or "stream" (extract chunks from list[str])
    
    Returns:
    - (ToolResult, chunks) where chunks is empty list for "none" adapter
    """
```

---

## Trace Format Preservation

The trace record format must remain unchanged:

### Success Trace (call_tool)
```json
{
  "type": "tool_call",
  "tool": "tool_name",
  "args": {...},
  "ok": true,
  "attempt": 1,
  "elapsed_ms": 123,
  "trace_id": "optional-id"
}
```

### Success Trace (call_tool_stream)
```json
{
  "type": "tool_stream",
  "tool": "tool_name",
  "args": {...},
  "ok": true,
  "attempt": 1,
  "elapsed_ms": 123,
  "trace_id": "optional-id",
  "chunks": 5
}
```

### Error Trace
```json
{
  "type": "tool_call" | "tool_stream",
  "tool": "tool_name",
  "args": {...},
  "ok": false,
  "attempt": 1,
  "error": "ErrorType: message",
  "elapsed_ms": 123,
  "trace_id": "optional-id"
}
```

---

## Behavior Invariants to Preserve

1. **Retry Loop**:
   - `attempt` starts at 0, increments before each try
   - Loop condition: `while attempt <= retries` (so if retries=1, max 2 attempts)
   - Backoff: 0.05s after each failure (if dt < 0.05, sleep remainder)
   - Last error message returned when all attempts fail

2. **Strict JSON**:
   - Only checked on success (after tool returns)
   - Error message: `"ToolError: non-json-serializable tool output: {e}"`
   - Treated as an exception, triggers retry loop

3. **Stream Handling**:
   - Chunks extracted only if output is `list[str]` and all elements are strings
   - Chunks joined as final output
   - Trace includes `"chunks": len(chunks)` only on success
   - Return value: `(ToolResult, chunks)` (chunks empty list on failure)

4. **Timeout**:
   - Checked AFTER tool execution (wall-time based)
   - Raises TimeoutError if elapsed > timeout_s
   - Contributes to retry loop

5. **Unknown Tool**:
   - Traced with type matching the call method
   - Error: `"unknown tool: {name}"`
   - No retry (handled before loop)

---

## Implementation Approach

1. **Extract helpers** without touching AgentRunner interface
2. **Introduce `_call_tool_internal()`** as universal retry loop
3. **Refactor `call_tool()` and `call_tool_stream()`** to call `_call_tool_internal()` with appropriate adapters
4. **Remove duplicate blocks** (A/A', B/B', C/C')
5. **Verify trace shape** matches original (via tests)
6. **Validate retry semantics** (via tests)
7. **Test strict JSON** (via tests)

---

## Risk Assessment

### Why Behavior Should Be Unchanged

1. **Helper extraction**: No logic changes, just reorganization.
2. **Trace building**: Centralized in `_build_trace_record()`, all fields preserved.
3. **Retry loop**: Same condition, same backoff, same error handling.
4. **Stream adapter**: Same list[str] detection, same joining.
5. **Strict JSON**: Same check, same error message.
6. **Tests**: Comprehensive coverage of all branches (unknown tool, success, failure, retry, stream).

### Mitigation

- Add regression tests to validate all invariants
- Run tests before/after refactor to confirm behavior
- Use git to inspect diff (should be mostly deletions + consolidations)

---

## Files to Deliver

- `agent_core.py` (refactored)
- `tests/test_agent_core.py` (comprehensive)
- `requirements.txt` (empty or minimal)
- `requirements-dev.txt` (pytest)
- `run_tests.sh` + `run_tests.ps1`
- `README.md`
- `REFACTOR_PLAN.md` (this file)
- `PR_DESCRIPTION.md`
