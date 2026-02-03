# REFACTOR PLAN

Goal: Remove duplication in `AgentRunner` while preserving behavior and public API.

Before
- `call_tool` and `call_tool_stream` each included near-duplicate logic:
  - args normalization
  - retry loop + backoff
  - strict-json enforcement
  - trace record creation
  - success/failure handling

After
- Introduced `_call_internal(...)` which centralizes common logic.
- Added `_normalize_args(...)` helper to mirror original normalization exactly.
- Single retry loop used for both modes; `stream_mode` flag toggles chunk handling.
- Kept `_safe_args`, `_format_error`, and `_run_with_timeout` behavior unchanged.

Invariants preserved
- Public method signatures unchanged
- Retry/backoff semantics preserved (including off-by-one attempt behavior)
- Trace fields and shapes are unchanged
- Strict JSON error messages match existing style

Risk assessment
- Functional behavior is preserved; all duplicated logic was consolidated but left intentionally identical in contract and messages.
- Covered with tests that will fail if the behavior changes.

How to extend
- New modes (e.g., batch, async) can call `_call_internal` or share helpers for normalization and tracing.
