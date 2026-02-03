# Refactor Plan for Agent Core

## Before Refactor

The original `agent_core.py` had significant code duplication:

- **Argument normalization**: Duplicated in `call_tool` and `call_tool_stream`.
- **Strict JSON enforcement**: Duplicated blocks for checking JSON serializability.
- **Trace error recording**: Duplicated trace append for errors.
- **Retry loop**: Almost identical retry logic in both methods, differing only in success handling.
- **Unknown tool handling**: Duplicated early returns for unknown tools.

Implicit invariants:
- Trace format must include specific fields: `type`, `tool`, `args`, `ok`, `attempt`, `elapsed_ms`, `trace_id`, plus `chunks` for stream success.
- Retry count includes the initial attempt (attempt starts at 1, loops while attempt <= retries).
- Backoff: Sleep 0.05 - dt if dt < 0.05 after failure.
- Strict JSON: Raises `ToolError` if output not JSON serializable when enabled.
- Stream: If output is list[str], join to final_out, count chunks.

## After Refactor

### Structure Changes

- Introduced `_normalize_args()`: Centralizes argument processing.
- Introduced `_check_strict_json()`: Handles JSON enforcement.
- Introduced `_execute_retry_loop()`: Consolidates the retry logic, taking an `on_success` callback to handle differences in success processing.
- For `call_tool`: `on_success` returns `(out, {})`.
- For `call_tool_stream`: `on_success` processes chunks and returns `(final_out, {"chunks": len(chunks)})`.

### Duplication Removed

- Arg normalization: Now in one place.
- Strict JSON check: Now in `_check_strict_json()`.
- Trace building: Centralized in `_execute_retry_loop()`.
- Retry loop and backoff: Now shared.
- Error trace: Now in the loop.

### Invariants Preserved

- All trace fields and semantics remain identical.
- Retry behavior unchanged.
- Backoff timing unchanged.
- Strict JSON error messages unchanged.
- Stream chunk joining and counting unchanged.
- Unknown tool traces unchanged (no attempt field).

### Benefits

- Easier to maintain: Changes to retry logic or tracing only need one place.
- Easier to extend: Adding new call modes (e.g., "batch") can reuse `_execute_retry_loop` with different `on_success`.
- Clearer code: Separated concerns into helper methods.