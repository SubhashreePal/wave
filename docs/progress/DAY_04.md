# Day 4 checkpoint | 17 December 2026

The authenticated review API queues snapshot-pinned jobs. LangGraph runs Ruff and Bandit with optional scoped specialists. The worker validates evidence and publishes ranked findings, coverage and usage atomically. Normal requests run static analysis only. One review per workspace per rolling hour, at most three specialist requests per review, no provider retries. After an uncertain reservation, recovery falls back to static analysis and records unknown outcomes.

## Preliminary evaluation

The [predeclared cases and run record](../../evaluation/specialist_expectations.md) cover fixture 5cc58689acbb2dff5fdd5ab4f5b479fb91ffaa5b. One target and one clean control per role. Match the root cause and source span once. Scores below describe this fixture only. No independent second adjudication, formal benchmark approval, held-out comparison or repeated trials. The same fixture was used to correct response formatting.

| Observed output | TP | FP | FN | Precision | Recall | F1 | Clean alarms |
|---|---:|---:|---:|---:|---:|---:|---:|
| Static tools, actionable | 1 | 0 | 2 | 100% | 33.3% | 50% | 0/3 |
| 02B live specialists, candidates only | 3 | 0 | 0 | 100% | 100% | 100% | 0/3 |
| 02B specialists, actionable alone | 0 | 0 | 3 | N/A | 0% | N/A | 0/3 |

- Static coverage was 3/3 files. Bandit B307 matched expressions.py line 2. Ruff reported no other target. Static bug recall was 0/1 for empty mean in stats.py and quality recall 0/1 for repeated normalization in labels.py. Security recall was 1/1. Separately, the offline demo.py regression expects F401, B307 and F821 at lines 1, 4 and 7. Both tools left the clean dispatch module clear.
- The original positional response run accepted zero findings. The corrected live Groq run used three requests, 1,593 reported tokens and 3.972 seconds. Each role matched 1/1 expected concern with an exact quote, including bug recall of 1/1. All three controls were supplied. The security claim about server compromise lacks reachability evidence. Only the unsafe evaluation concern matched. All AI observations remain unverified. The combined actionable result therefore matches static analysis. Each role saw 2/6 chunks, zero roles failed and 0/3 files had all passes.
- Milestone 03 used real Neon, local embeddings, Qdrant and analyzers with mocked specialists. Four observations became three findings after merging the B307 pair. All stages finished with partial coverage. Listing, filtering, idempotency, foreign reads and SQL/vector cleanup passed. Mock responses provide no detection accuracy evidence.

## QA and limits

The regression fixture pairs medium severity/high confidence from Bandit with high severity/low confidence from a mock. Priority keeps the latter pair and provenance retains both. A merged tool-supported report could display unverified AI impact. The checkpoint corrects this by using the tool's descriptive fields and keeping the AI interpretation in provenance. Separate same-line concerns stay distinct.

The single full run of `python -m pytest backend -q --tb=short` passed 253 tests in 101.03 seconds (252 existing and one new provenance regression). Offline checks cover ownership, snapshot readiness, evidence corruption rollback, request caps, expired leases, interrupted publication without replay, revocation, deletion and disabled AI. The earlier Neon run was reused. No new Groq or GitHub calls. Alembic current returned 0005 (head) and check found no drift. Dependency checks and Ruff E9/F/B passed. Broader Ruff checks reported 18 style/import suggestions and four broad exception handlers at worker or provider boundaries. These remain open. No new dependencies or migration during closure.

See the [Day 5 handoff](DAY_05_HANDOFF.md).
