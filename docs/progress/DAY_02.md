# Day 2 completion record

**15 December 2026 · WAVE · Local development**

The API now takes an authenticated public Python repository submission through a persistent job to a screened, commit-specific source snapshot. The worker can resume queued work after restart. A snapshot marked `ingested` has no semantic index.

## Milestones

| Milestone | Delivered and checked |
|---|---|
| 01 | Python environment, FastAPI entry point, settings, liveness and Pytest |
| 02 | Replaceable generation and embedding interfaces, bounded provider checks and structured output validation |
| 02B | Local CPU embeddings after Gemini access was denied |
| 03 | Neon, Alembic 0001, five foundation tables, Qdrant Local and readiness |
| 04 | Anonymous sessions, inactivity expiry, ownership checks and job polling |
| 05 | Public GitHub retrieval with immutable commit, tree and blob checks, size limits and secret screening |
| 06 | Alembic 0002, authenticated submission, source persistence, job leases, recovery and deletion |
| 07 | Regression fixes, real HTTP ingestion and restart QA |
| 08 | Documentation reconciliation, Git hygiene, verification and first local checkpoint. Remote publication requires separate approval |

## Approved decisions

- **Generation.** GroqCloud `openai/gpt-oss-120b` passed synthetic text and strict JSON checks. The 20B alternative appeared in the catalog but was never used for generation. Keep `LIVE_AI_ENABLED=false`. The CLI check and application access are separate.
- **Embeddings.** Gemini returned HTTP 403 PERMISSION_DENIED. No vector was obtained and billing was not enabled. The inactive adapter remains available. FastEmbed now runs `BAAI/bge-small-en-v1.5` locally with 384 finite values per vector. The pinned tokenizer and model have a 512-token ceiling.
- **Storage.** Qdrant Cloud required payment information on the owner's account. The approved alternative uses one persistent Qdrant Local client under `.qdrant-data/` with cosine distance. A durable filesystem is required. Cloud remains a possible deployment choice.
- **Authority.** Neon PostgreSQL owns workspaces, repositories, snapshots, source_files, jobs, idempotency_keys and ingestion_usage. The last two were added by migration 0002. Alembic uses a direct connection. The application pool permits two simultaneous checkouts.
- **Execution.** A single FastAPI backend hosts the worker. PostgreSQL locks, renewable leases and per-claim tokens prevent stale writes. A workspace gets one active job. The default limits are four admissions per workspace and twelve globally per UTC hour. Session inactivity expiry is 24 hours.

## Evidence and scope

The final checkpoint reran **172 tests in 24.42 seconds**. All passed, including 163 baseline cases and nine added in QA. Pip reported no broken requirements. Alembic returned `0002 (head)` and no new upgrade operations. No new GitHub or Groq call was needed at closure.

The following observations are from earlier authorized Day 2 runs. The QA HTTP check used real loopback requests and two Uvicorn processes. The first deliberately left the job queued. Neon retained it between processes and the second worker completed it. The sample was [pypa/sampleproject at 621e4974ca25ce531773def586ba3ed8e736b3fc](https://github.com/pypa/sampleproject/tree/621e4974ca25ce531773def586ba3ed8e736b3fc).

- Seven retained files out of twelve, including five Python files and two text files. Three unsupported types and two ignored-directory files were excluded. The worker stored 10,621 bytes and 278 physical lines. Coverage, paths, hashes, blob identities, commit and tree matched. Zero files were semantically indexed.
- One retrieval used 11 GitHub reads with 27 remaining at observation. Duplicate submissions reused the job. A separate concurrent Neon test produced two identical receipts for one queued job with zero downloads.
- Four foreign reads and a foreign delete returned 404. The other workspace remained usable. Temporary repository and workspace records were removed. Temporary synthetic vectors verified scoped deletion and persistence. The GitHub workflow created no vectors.
- FastAPI validated OpenAPI 3.1 with 14 operations. HTTP served Swagger HTML and offline tests checked its assets. Interactive browser automation was blocked by the approval service usage limit. [Manual steps](../../README.md#persistent-source-ingestion-day-2-milestone-06) remain available.

## Five QA corrections

| Severity | Root cause | Correction |
|---|---|---|
| High | The oldest malformed ingestion target could repeatedly roll back the claim | Fail that job safely and allow the next poll to progress |
| High | Large cleanup could repeat all snapshots after lease expiry | Commit up to five snapshots per batch and requeue while access stays revoked |
| Medium | Generic string line splitting counted form feeds and Unicode separators | Count CR, LF and CRLF physical boundaries while preserving text |
| Medium | Multiple idempotency headers were ambiguous | Reject duplicates with 422 before admission |
| Low | Generated documentation omitted authentication and failure behavior | Describe the cookie, readiness 503, disabled unlock 403, progress and source-only state |

The live HTTP run preceded cleanup batching. Regression tests covered the revised batches, interruption and active revocation. A later scoped Neon cleanup also passed. The restart experiment verified queued work. Lease tests simulated interruption during execution.

## Representative local measurements

Windows x64 and Python 3.14.2. Individual QA observations include remote database latency and polling. These are neither production guarantees nor benchmark scores.

| Measurement | Result |
|---|---|
| Uvicorn launch to listening | 4.819 s and 4.823 s |
| Initial health and readiness | 34.6 ms and 3,049.2 ms |
| Submission and deletion admission | 3,787.8 ms and 1,330.8 ms |
| Submission through observed success, including restart | 36.66 s |
| Whole-server RSS during ingestion and after cleanup | 190.8–195.7 MiB and 196.9 MiB |
| Peak pool checkouts per process | 2 |
| Graceful shutdown | 1.388 s and 1.981 s |
| Separate cached FastEmbed load, document and query | 1,578.5 ms, 34.11 ms and 29.50 ms |
| Separate FastEmbed peak working set | 257.1 MiB |
| Synthetic cosine, related and unrelated | 0.737533 and 0.335384, maximum repeat difference 0 |

## Remaining constraints and prerequisites

Secret detection is heuristic. Only public sources are allowed. Downloaded code was never executed. No external model received repository source. Production proxy behavior, hosted persistence, account quotas, sustained load and combined model plus server memory remain unverified. Background processing requires an awake backend. No release benchmark has run.

Before Day 3, verify the [local setup](../../README.md#local-setup), cached tokenizer and weights, compatible local collection, migration 0002 and a fresh authorized snapshot. QA records were disposable. Read the [Day 3 handoff](DAY_03_HANDOFF.md) and wait for product-owner approval.
