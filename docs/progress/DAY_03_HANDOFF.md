# Day 3 handoff

**Planned for 16 December 2026. Design notes only.** Start after product-owner approval. The [Day 2 checkpoint](DAY_02.md) ends at screened source ingestion. There is no repository index, chatbot, review agent or frontend.

## Entry checks

1. Follow the [setup instructions](../../README.md#local-setup). Confirm 172 baseline tests, clean dependencies, Alembic 0002 and healthy storage. Stop competing Qdrant processes.
2. Verify the cached model using synthetic input. Keep live AI disabled. The Groq smoke result does not authorize transmitting repository code. Use approved controlled fixtures and mocked generation until an explicit live test is authorized.
3. Inspect [architecture](../ARCHITECTURE.md), [API contracts](../API_CONTRACT.md) and [evaluation rules](../EVALUATION.md). Decide how to store chunks and track indexed snapshots before any schema migration. The current database contains no chunk table.

## Planned implementation order

### 1. Read one authorized snapshot

Resolve the workspace from its authenticated session. Join workspace, repository, snapshot and source file in PostgreSQL. Reject expired or revoked sessions, tombstones, foreign IDs and incomplete snapshots. Do not trust IDs or paths supplied by clients. Preserve snapshot ID, commit SHA, relative path, Git blob SHA, SHA-256 of stored text, sanitization and modification flags. Use stored screened text exclusively. A transformed file can differ from the original blob.

### 2. Extract Python structure and map lines

Parse eligible Python text as data under bounded resources. Never import, execute or install a repository. Capture module context, functions, async functions, classes, methods, nesting, decorators and qualified names. Define inclusive one-based start and end lines, including decorators when appropriate. Use CRLF, CR and LF boundaries consistently with Day 2. AST column offsets refer to UTF-8 bytes, so test non-ASCII text before slicing. Record parse failures and coverage per file. Do not lose successful files when one file fails.

### 3. Build deterministic chunks that fit

Prefer intact symbols. Use the pinned tokenizer to measure the **complete encoded input**, including special tokens, any prefixes, file path, qualified name and other metadata. The 512-token ceiling includes that overhead. Measure overhead for each input, reserve space for it and verify the final encoded length before embedding. Check tokens before automatic truncation can hide overflow.

Split oversized functions at statement or block boundaries, then line boundaries if necessary. Document overlap and preserve each fragment's original line range. If a single line cannot fit, use a deterministic bounded subdivision with offsets or record an explicit exclusion. Mark synthetic context separately from citable source. Cover empty files, long literals, mixed line endings and nested symbols in tests.

Use stable chunk identities derived from immutable snapshot, path, source range, content digest and chunker version. Include an unambiguous fragment discriminator if multiple chunks share a line range. Review the existing UUIDv5 point identity in `backend/app/database/vectors.py` before introducing sub-line fragments. Repeating a job must reproduce the same identities.

### 4. Embed and publish safely

Use FastEmbed `BAAI/bge-small-en-v1.5` on CPU with the quantized ONNX revision `aa8f8b060edb00e03bfdd08813a2949946c8ba55`. Encode documents with `passage_embed` and queries with `query_embed`. Validate exactly 384 finite numeric values. Use cosine similarity. Keep model identity, revision, dimensions and chunker version explicit. Reject incompatible collections without deleting existing data.

Reuse the single client and lazy encoder. Bound batches, deadlines and concurrency. Renew leases, fence commits and recheck ownership before writes. Keep external or CPU-heavy work outside long SQL transactions. Upsert deterministic points and track coverage. Extend cleanup to remove new records and partial writes. Never store raw text in vector payloads.

**Publication decision required.** The existing active snapshot can be source-only. Keep the last usable semantic index independently addressable while building its successor. Publish only after SQL metadata and vector checks agree. Test failed re-index, revocation during work, restart, stale leases and partial cleanup. Never mix commits or search an incomplete index.

### 5. Retrieve evidence and validate citations

Start with dense top-five retrieval. Filter every search by authenticated workspace, repository, immutable snapshot and compatible index version. Revalidate hits against SQL ownership, file hash, chunk identity and line bounds before hydrating text. Never rely on Qdrant metadata alone. Measure dense retrieval before considering lexical or hybrid ranking.

For planned repository-grounded RAG, assemble bounded evidence and treat source as untrusted data. Allow citations only to retrieved evidence IDs. Resolve file paths, inclusive lines and commit-pinned links server-side. Reject invented or stale references and abstain when evidence is insufficient. Mechanically valid references still need semantic support checks.

### 6. Measure before expanding scope

Use the [frozen evaluation protocol](../EVALUATION.md) with separate development and held-out fixtures. Keep annotated answers outside indexed content. Record commit, model revision, chunker and retrieval settings, coverage, exclusions, latency and errors. Report per-question outcomes, Recall@5, Hit@5, citation correctness, citation coverage and abstention on unanswerable questions. Deduplicate ground-truth spans and predefine split-span matching. No Day 2 cosine example establishes repository accuracy.

Measure the combined backend, worker, tokenizer, model, PostgreSQL pool and Qdrant process at idle, cold load, indexing, query and cleanup. Record peak RSS and batch sizes. Separate Day 2 measurements cannot establish a hosting memory budget. Stop for review before any later phase.
