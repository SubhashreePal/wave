# Day 4 handoff • planned work only

Start only with owner approval. Baseline [Day 3](DAY_03.md) has 213 passing tests, schema 0004 and 16 HTTP operations. Preserve the current checkpoint, scoped immutable sources, previous ready snapshots, tombstones and the disabled live gate. The two Day 3 fixtures have retrieval annotations only. Do not treat their unreviewed labels as formal ground truth.

## Suggested order

1. Read the review contract, architecture and evaluation protocol. Agree on the review milestone and new schema before migrations. Plan snapshot-bound reviews, findings and evidence. Reuse persistent job admission, one active slot per workspace, leases, fencing, idempotency, polling, retry limits and scoped deletion. Include recovery and partial results.
2. Prepare owner-reviewed issues and clean controls outside indexed source. Freeze source pins, matching rules, approach inputs and budgets before held-out measurement. Retain a fresh independent split if tuning on previously evaluated material.
3. Run Ruff and Bandit only under fixed WAVE configuration with isolated scratch paths, bounded input, runtime, output and concurrency. Ignore repository configuration and plugins. Never execute repository code, import its modules, install its dependencies or run its tests. Preserve exact locations and separate tool coverage from AI coverage.
4. Plan a deterministic bounded LangGraph flow for Bug, Security and Code Quality reviewers. Give each role screened evidence and strict output schemas. No autonomous shell, network or repository writes. Reserve provider budgets before requests and reconcile usage. Keep remote calls mocked until approved and global quotas are enforceable. Reassess memory before parallel execution.
5. Validate evidence IDs against SQL ownership, snapshot, SHA, hashes and exact source ranges. Reject fabricated evidence. Keep supported hypotheses distinct from confirmed defects. Deduplicate by root cause and location, retain contributing roles and prioritize by severity, impact and evidence. Record skipped batches and uncertainty.
6. Compare static-only, single-agent and multi-agent results on the same eligible scope. Report raw and validated findings, precision, recall, F1, costs, coverage, failures and adjudication. Test isolation, deletion races, timeouts, prompt injection, duplicate reports and restart recovery. Stop for review before later phases.

No Day 4 implementation or new service is included in this checkpoint.
