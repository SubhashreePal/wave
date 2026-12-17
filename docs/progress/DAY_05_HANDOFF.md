# Day 5 handoff

Planning only. Wait for owner authorization for each milestone. Start from migration 0005 and the [Day 4 checkpoint](DAY_04.md). Follow the API contract and evaluation protocol.

## Fixes and human approval

- Resolve the authenticated workspace, finding, review, repository, immutable snapshot and commit in SQL. Rehydrate the screened source and validate the evidence, hash, range and eligible claim. For merged findings use the supported observation. A higher severity or a valid quote cannot verify an AI interpretation.
- Generate a bounded unified diff for the selected concern. Treat source and model responses as untrusted data. Reject unsafe paths, symlinks, binary or mode changes, unrelated files and unsupported transformations. Validate hunks against exact immutable source in isolated scratch storage. Apply-check and parse changed Python without importing it. Report applicability separately from correctness.
- Persist the patch, exact digest and reviewable explanation. Pause LangGraph with a durable checkpoint. Bind approval to the workspace, patch and exact digest. Reconcile SQL and checkpoint state after interruption. Require explicit human approval before export. Make identical decisions idempotent and reject conflicting decisions.
- Recheck ownership, approval, digest, applicability, active snapshot and current upstream SHA at download. Fail closed on stale or unavailable upstream information. Export a safe attachment only. GitHub stays read-only. Test denied, stale, tampered, replayed and revoked requests, crash recovery and cleanup.

## Pytest artifacts

Generate tests for an authorized source target with normal, boundary and error cases. Validate syntax with AST, imports, target names, assertions, limits and safe filenames. Reject unsafe artifacts. Provide scoped download with execution_status=not_run. Never import or execute repository code or generated tests. Track syntax and intended case coverage separately.

## Learning roadmaps

Use unique tool_supported or evidence_supported findings only. Compute topic weights deterministically (high 3, medium 2, low/info 1), use stable tie-breaking and link every recommendation to eligible IDs. Include partial coverage caveats, relevant exercises and curated resources or omit links. Explain empty results. Avoid authorship and proficiency claims.

## Resource and verification limits

Keep live AI disabled by default. Use mocks and owned synthetic fixtures. Require separate authorization for external calls. Preserve one active job per workspace, two global AI jobs, timeouts, leases, usage reservations and cleanup of artifacts and checkpoints. Local Qdrant needs persistent storage. Define expected fixes and test targets independently before measuring outcomes. No Day 5 acceptance checks have run.
