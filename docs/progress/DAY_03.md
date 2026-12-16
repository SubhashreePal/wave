# WAVE Day 3 • 16 December 2026

The backend now reads screened snapshots, analyzes Python without executing it, builds deterministic chunks, publishes searchable indexes and supports verified chat through controlled verification. See [architecture](../ARCHITECTURE.md), [API](../API_CONTRACT.md), [preliminary evaluation](../../evaluation/results/README.md) and [Day 4 handoff](DAY_04_HANDOFF.md).

## Engineering results

- Day 3 started with 172 tests. Source analysis reached 187, indexing 197 and chat 211. Final regression ran once with 213 passing in 58.70 seconds. pip check passed. Neon is at 0004 head with no Alembic drift. Revision 0003 added code_chunks and 0004 added conversations and messages.
- The eight-file parser fixture preserved 23,775 characters across 394 physical lines in 27 chunks. Syntax and resource fallbacks kept usable source. The tokenizer checks the complete input including context and special tokens. Maximum measured there was 485 of 512 tokens.
- On pypa/sampleproject at 621e4974ca25ce531773def586ba3ed8e736b3fc each prior run indexed seven retained files and 16 points. The largest input used 505 tokens. The first three smoke queries returned the intended symbols. The build metadata search found the file but its first span alone may be insufficient.
- QA found a count-only publication gap and incomplete blob revalidation. Publication now compares scoped vector IDs with SQL chunk IDs under the lease. Hydration reconstructs the original Git blob including any removed BOM. Regression tests substitute a point without changing counts and change a transformation flag after analysis. Both operations are rejected.
- Mocked failure tests cover interrupted and stale writes, retries, unavailable providers, invalid IDs, changed source, replacement failure and cleanup. Controlled live checks separately verified scoped reads, pinned citations and cleanup. Normal server AI remains disabled. Never publish real credentials or workspace tokens.

## Resources and limits

| Run | Indexing | Retrieval per query | Generation per query | Groq calls / tokens | Peak process RSS |
|---|---:|---:|---:|---:|---:|
| Milestone 02, Neon | 14.338 s | 1.126–1.443 s | N/A | 0 | 406.3 MiB |
| Milestone 03, Neon | 13.792 s | 1.061–1.334 s | 0.760–1.233 s | 4 / 1,515 | 424.4 MiB |
| Milestone 04, local fixture pair | 1.758 s and 1.267 s | 33.70 ms mean | 0.455–1.327 s | 2 / 690 | Unmeasured |

The observed peak leaves only 87.6 MiB on a nominal 512 MiB host before other memory costs. The fixtures and sample repository are tiny. Concurrency, larger indexes, review tools and hosting overhead still need profiling. Local timings exclude Neon round trips. Keep one server process, shared CPU encoder, bounded batches and persistent Qdrant storage. Ephemeral filesystems and sleeping workers cannot guarantee durability or continuous processing. No deployment decision was made.

## Evaluation status

Both local fixtures indexed five files and 14 chunks apiece. Preliminary dense Recall@5 and Hit@5 were 100% across 20 positives, MRR@5 0.9375. Four of six negatives retained candidates at 0.60. One live supported answer and one correct abstention were observed. No GitHub traffic in Milestone 04. Today's six local Groq slots were consumed across the two chat runs (2,205 reported tokens). No automatic quota extension. Formal evaluation awaits owner annotation review, more answer samples and independent adjudication. No review, fix, test generation or learning benchmarks were attempted.
