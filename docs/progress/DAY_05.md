# Day 5 engineering checkpoint

Live Pytest verification remains **pending**. This checkpoint covers the backend only. See the [Day 6 handoff](DAY_06_HANDOFF.md) for the API map and verification command.

## Delivered and measured

- Single-file Python fixes use an authorized, rehydrated observation and an exact replacement on an immutable snapshot. Server-built diffs are checked in memory, parsed and compared with Ruff and Bandit. The first live pair failed. After the replacement change, two live fixture proposals passed structural and syntax checks (981 reported tokens). Returning zero for an empty mean remains a behavior assumption. The restricted literal parser removed B307 and still has input-size risks. No behavioral execution or approval was inferred.
- Migration 0006 and the official LangGraph PostgreSQL checkpointer persist proposals and explicit digest-bound decisions. The earlier Neon check demonstrated rollback after an interrupted decision, recovery in a fresh app, two idempotent concurrent approvals, conflicting rejection, exact download and cleanup with mocked external responses.
- Migration 0007 adds generated tests and roadmaps. Previously, mocked cases on Neon yielded an authorized syntax-checked download for parse_integer, foreign reads returned 404 and cleanup passed. The live learning request used 368 tokens in 925 ms. One medium tool-supported security observation scored 2. Partial coverage remained visible. Two unverified observations did not become learning priorities.
- The earlier live test request took 1,451 ms and reported 586 tokens. Its cases failed validation. The original generic error cannot identify the field or prove why it failed. No live test file passed. The closing milestone used zero live Groq and GitHub calls.

## Closing QA

The previous contract overloaded expected with JSON text and exception names. The new strict provider shape separates args_json, result_json and raises, requires every field, constrains kind and forbids extras. The server normalizes to the existing stored shape. Duplicate JSON keys and directly shadowed targets fail closed. Diagnostics use fixed codes. Mock adapter tests cover valid, missing, extra, mistyped, conflicting and malformed fields. No source or generated code was executed.

A combined synthetic ASGI test followed an owned review through validated patch preview, explicit approval, download, stale protection, Pytest download and finding-linked learning. It checked the stored source, cross-workspace denial, surviving unrelated session and scoped deletion. Separate tests cover rejected decisions, interrupted generation and tampering. Restart recovery evidence comes from the earlier Neon run. SQLite uses an in-memory saver.

- Focused command `python -m pytest backend/tests/test_artifacts.py backend/tests/test_patches.py -q` passed 41 tests. The final run also covers a subsequent schema-diagnostic assertion.
- `python -m pytest backend -q --tb=short` passed 334 tests in 150.67 seconds, including the previous 319 and 15 new tests.
- Alembic current returned 0007 (head). Alembic check found no schema drift. pip check found no broken requirements. Ruff E9/F/B passed for Day 5 application, migration and evaluation Python files.
- Normal live AI stays disabled. Approval cannot establish behavioral correctness. Test generation supports small synchronous functions and simple methods within the provider budget. Imports and expected behavior require review. Formal accuracy, deployment and frontend integration remain open.
