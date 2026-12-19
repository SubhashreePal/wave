# WAVE — API contract and database design

Version 1.0 | Day 3 repository chat amendment | Compatible with PRD v1.2

## 1. Conventions and access

All application endpoints are under `/api/v1` except `/health` and `/ready`. JSON, UTC ISO-8601 timestamps, UUID resource IDs, snake_case fields. IDs in examples are illustrative aliases. Validate request bodies using Pydantic and reject unknown fields. Use cursor pagination (default 20, max 100). No model-generated IDs, counts, ownership or state transitions.

The browser accesses a same-origin server-side proxy. `POST /sessions` issues a secure random opaque session credential in a Secure, HttpOnly, SameSite=Lax cookie; store only its hash in PostgreSQL. Refresh inactivity expiry on authorized requests, maximum 24 hours since last activity. The proxy forwards the cookie and authenticates to the backend using a server-only credential. Validate Origin for mutations at the proxy; never expose provider keys. Local development uses same-origin dev proxy and a development-only cookie configuration. Live job creation requires a server-validated demo access code, submitted to `/sessions/unlock`, with attempt limits. Public sample content is separate and explicitly labeled. All resource queries scope by authenticated workspace; missing or foreign IDs return 404. Never trust a client-supplied workspace ID. No GitHub write access.

## 2. Endpoints

Paths below are relative to `/api/v1` except health and readiness. All POST job endpoints accept one optional `Idempotency-Key` header scoped to workspace, endpoint and body digest. Identical retries return the existing receipt, a different payload returns 409 and multiple key headers return 422. Responses are JSON unless marked otherwise. Resource GETs include their ID, created_at and snapshot_id where applicable.

Day 5 exposes 30 operations in the development OpenAPI schema. Start with POST /sessions. The browser sends the HttpOnly cookie on subsequent same-origin calls. Production uses the secure host-only cookie and disables Swagger. The table includes planned operations. Day 6 enables the unlock response only on configured servers. SessionInfo includes live_available, live_enabled, nullable live_until, ingestion_allowed and ai_requests_remaining. The last value is null without a current grant. Otherwise it estimates whole requests remaining across the UTC workspace, web and shared checkout limits. It cannot guarantee external account availability. A review submitted at zero capacity runs static checks only. Production repository submission and reindex require a valid grant at admission and again at ingestion claim. Local indexing continues after source retrieval. Snapshot detail summary includes symbol_preview (up to 200 distinct path/name/kind entries from owned indexed chunks) and more_symbols when indexed. The default disabled schema still documents 403. Readiness returns the same checks schema on 200 and 503. Other API failures use the error envelope.

| Method | Path | Request | Success response |
|---|---|---|---|
| POST | /sessions | empty | 201 workspace_id, expires_at; cookie |
| POST | /sessions/unlock | access_code | 200 SessionInfo for a valid code on an enabled server, 403 otherwise |
| GET | /sessions/me | — | 200 workspace_id, expires_at, live_enabled |
| DELETE | /sessions/me | — | 202 cleanup job, clear cookie |
| POST | /repositories | url | 202 repository_id, snapshot_id, job_id, status |
| GET | /repositories | cursor, limit | 200 items, next_cursor |
| GET | /repositories/{id} | — | 200 repository, active_snapshot, coverage, summary |
| GET | /repositories/{id}/snapshots | cursor, limit | 200 items, next_cursor |
| GET | /snapshots/{id} | — | 200 snapshot metadata, tree, coverage, summary |
| POST (planned) | /repositories/{id}/check | empty | 200 indexed_sha, latest_sha, outdated |
| POST | /repositories/{id}/reindex | empty | 202 repository_id, snapshot_id, job_id, status |
| DELETE | /repositories/{id} | — | 202 job_id, status; hide immediately |
| GET | /jobs/{id} | — | 200 job status and progress |
| POST | /chat | snapshot_id, question, conversation_id (optional) | 202 job_id, conversation_id |
| GET | /conversations/{id}/messages | cursor, limit | 200 items, next_cursor |
| POST | /reviews | snapshot_id | 202 review_id, job_id |
| GET | /reviews | repository_id, snapshot_id, cursor, limit (optional) | 200 items, next_cursor |
| GET | /reviews/{id} | — | 200 review status, coverage, finding counts |
| GET | /reviews/{id}/findings | cursor, limit, severity, category (optional) | 200 items, next_cursor |
| POST | /fixes | finding_id | 202 patch_id, job_id |
| GET | /fixes/{id} | — | 200 patch and approval status |
| POST | /fixes/{id}/approve | patch_digest | 200 patch_id, status |
| POST | /fixes/{id}/reject | patch_digest | 200 patch_id, status |
| GET | /fixes/{id}/download | — | 200 text/x-diff attachment (approved only) |
| POST | /tests | snapshot_id, file_path, symbol_name | 202 test_id, job_id |
| GET | /tests/{id} | — | 200 generated test record |
| GET | /tests/{id}/download | — | 200 text/plain attachment (syntax checked only) |
| POST | /learning/roadmaps | review_id | 202 roadmap_id, job_id |
| GET | /learning/roadmaps/{id} | — | 200 roadmap and supporting findings |
| GET | /health | — | 200 liveness; no secrets |
| GET | /ready | — | 200 or 503 readiness; no secrets |

## 3. Canonical request/response examples

### Ingest repository

```json
{"url":"https://github.com/example/student-performance"}
```

```json
{"repository_id":"repo_001","snapshot_id":"snap_001","job_id":"job_001","status":"queued"}
```

Only public GitHub repository root URLs accepted; no credentials, alternate hosts or arbitrary download URLs. Resolve default branch to a concrete SHA before fetching source. Return coverage with eligible, indexed, skipped and failed counts plus skip reasons; distinguish complete from partial indexing. Initial policy rejects truncated/oversized repositories rather than silently sampling. Repository overview returns deterministic language/file/symbol counts and optional evidence-grounded summary.

### Job polling

```json
{"id":"job_001","type":"index","status":"running","stage":"embedding","progress":{"completed":12,"total":30,"unit":"chunks"},"result":null,"error":null}
```

Poll every 2–5 seconds with backoff. Progress counts actual completed work; use null total when unknown. Terminal job result identifies resource by type and ID. Partial results include warnings. No fake percentages.

### Chat

```json
{"snapshot_id":"snap_001","question":"Where is model prediction implemented?"}
```

A completed assistant message:

```json
{"id":"msg_002","snapshot_id":"snap_001","role":"assistant","answer":"Prediction is implemented in predict.py.","grounding_status":"cited","citations":[{"chunk_id":"chunk_001","file_path":"predict.py","start_line":10,"end_line":15,"commit_sha":"<resolved SHA>"}],"warnings":[]}
```

Normal chat submission is locked (403 LIVE_ACCESS_REQUIRED). Only opt-in in-process smoke and fixture evaluation runs supply a scoped provider. The evaluation adds no API routes. A submission accepts up to 16 KiB of JSON and a nonblank question of up to 2000 characters within the query encoder's 512-token limit. The server resolves the repository through the workspace and snapshot. An optional Idempotency-Key replays a matching receipt. Poll the chat job and read messages in conversation order using the last message UUID as cursor. The answer field holds the message text for both roles. User messages have null grounding status. Assistant citations also include snapshot_id, symbol, start_offset, end_offset and a commit-pinned url.

The last six conversation messages are subject to the prompt budget. Conversation must belong to same workspace and snapshot. `grounding_status`: cited, insufficient_evidence. Citations must correspond to actual retrieved evidence and valid line ranges; exact reference validation does not guarantee factual entailment. If no valid evidence remains, abstain. Return source links pinned to the commit.

### Review

```json
{"snapshot_id":"snap_001"}
```

Submit only `snapshot_id` for a ready, owned snapshot. A workspace can start one review per rolling hour. The optional Idempotency-Key replays the receipt for 24 hours within that workspace. Changing snapshots under the same key returns 409. Without a key the same active review returns its existing receipt. Other concurrent submissions return 409. Poll `GET /jobs/{id}` for three stages (static analysis, graph completion, report publication). Normal requests cannot enable AI and report `live_ai_disabled`.

Review lists use ascending UUIDs. Findings use ascending priority with a finding UUID cursor. Category matches the graph role (bug, security or quality). Static-only findings have a null agent. The provenance array preserves each assessment. Foreign resources and invalid cursor targets return 404. The report includes repository, snapshot, commit, job, UTC timestamps, execution details and a summary with separate workflow_completed and coverage_complete flags. Reported requests and tokens exclude unknown outcomes. Reserved roles with uncertain results are listed under unknown_outcomes.

Review response includes `status`, `snapshot_id`, `coverage` (eligible_python_files, static_scanned_files, ai_reviewed_files, skipped_files, failed_agents), `findings_count`, `warnings`. Findings are paginated separately. Static analysis and AI coverage reported independently; a file counts as AI-reviewed only after required review passes succeed. Do not conflate partial coverage with complete review.

```json
{"id":"finding_001","review_id":"review_001","snapshot_id":"snap_001","agent":"bug","category":"bug","severity":"medium","title":"Potential division by zero","file_path":"utils/metrics.py","start_line":12,"end_line":12,"evidence":"return total / count","explanation":"Count may be zero.","impact":"Possible runtime exception.","recommendation":"Validate count before division.","confidence":"medium","verification_status":"evidence_supported","static_rule_ids":[]}
```

Severity: high, medium, low, info. Verification: tool_supported, evidence_supported, unverified, rejected. Rejected findings excluded from normal results. Evidence-supported means valid source and plausible concern, not confirmed defect. Keep agent provenance when deduplicating.

### Fix and approval

```json
{"finding_id":"finding_001"}
```

Fix generation requires an explicitly configured server-side scope. Normal sessions receive 403 LIVE_ACCESS_REQUIRED for eligible submissions. An optional Idempotency-Key preserves the receipt for 24 hours. Poll the job, then preview the patch. applicability_status progresses from generating through validating to valid or invalid. approval_status stays unavailable until a valid proposal reaches pending. Preview details include the file, remediation, expected change, risk, assumptions and evidence IDs. Invalid proposals cannot be downloaded.

Send the 64-character lowercase SHA-256 in patch_digest to either decision route. A stale active snapshot, changed proposal, conflicting decision or missing approval blocks download. An upstream lookup failure returns 502 and an upstream mismatch returns 409. The download body is the exact approved UTF-8 diff.

Patch result contains id, finding_id, snapshot_id, commit_sha, diff, explanation, patch_digest (SHA-256 of exact diff), applicability_status, approval_status, warnings. Only valid pending patches are approvable. Approval request includes exact patch_digest. Before export recheck ownership, digest, applicability and active/current snapshot; check upstream SHA (fail closed if unable to establish currentness). Repeated same decision is idempotent; contradictory decisions return 409. Never write to GitHub. Apply-check is against scratch source, never execute source.

### Tests

```json
{"snapshot_id":"snap_001","file_path":"utils/metrics.py","symbol_name":"average"}
```

Select a top-level function or a qualified method such as Parser.read. The server derives the import from the snapshot path, including standard src layouts. Requests that need generation require a server-scoped provider. Both artifact POST routes accept Idempotency-Key and return a job receipt. Poll GET /jobs/{id}. Generated test status is queued, generating, generated, abstained or failed. Only a generated record with valid syntax and revalidated source can be downloaded. The attachment uses a server-generated test_wave_<uuid>.py name and text/plain. Missing or foreign records return 404. An unavailable artifact returns 422 on download.

Result includes test_id, snapshot_id, file_path, symbol_name, suggested_filename, code, syntax_status, execution_status (`not_run` in public MVP), assumptions, warnings. AST parse generated test text; syntax validity does not imply test correctness. No execution of untrusted source or generated tests on the hosted app.

### Learning

```json
{"review_id":"review_001"}
```

Roadmaps use the same job lifecycle, with empty for reviews lacking supported findings. This state requires no AI call. Topics are ordered by descending priority, descending frequency and then category. The supported observation supplies the severity when the consolidated review contains an unverified competing assessment. The server owns all IDs, scores, counts, recurring concerns and documentation URLs. Read the warnings alongside partial_review.

Roadmap includes id, snapshot_id, review_id, partial_review flag and ordered topics. Each topic contains category, count, priority, supporting_finding_ids, concept, explanation, exercise, learning_objective and resource_url (curated trusted docs or omitted). Score categories deterministically: high=3, medium=2, low/info=1, sum over unique eligible findings. LLM explains calculated priorities; does not invent counts or personal proficiency. If no eligible findings, return empty topics and explanatory message.

## 4. Error contract

```json
{"error":{"code":"REPOSITORY_TOO_LARGE","message":"Repository exceeds the current indexing limit.","retryable":false,"request_id":"req_001","details":{}}}
```

| HTTP | Codes / behavior |
|---|---|
| 400 | INVALID_GITHUB_URL, UNSUPPORTED_LANGUAGE |
| 401 | SESSION_REQUIRED, SESSION_EXPIRED |
| 403 | LIVE_ACCESS_REQUIRED, INVALID_ORIGIN |
| 404 | RESOURCE_NOT_FOUND, REPOSITORY_INACCESSIBLE (private or missing; GitHub may not distinguish) |
| 409 | SNAPSHOT_NOT_READY, SNAPSHOT_STALE, JOB_ALREADY_ACTIVE, APPROVAL_CONFLICT, IDEMPOTENCY_CONFLICT |
| 413 | REPOSITORY_TOO_LARGE, REQUEST_TOO_LARGE |
| 422 | VALIDATION_ERROR (normalize FastAPI validation response) |
| 429 | RATE_LIMITED, QUOTA_EXHAUSTED (Retry-After if known) |
| 502 | UPSTREAM_INVALID_RESPONSE |
| 503 | PROVIDER_UNAVAILABLE, STORAGE_UNAVAILABLE |
| 500 | INTERNAL_ERROR (no stack traces or secrets) |

Async failures use the same error object within job responses. Retry only transient errors with backoff, jitter and bounded attempts; respect upstream retry delays.

## 5. PostgreSQL logical schema

Migration 0007 contains fifteen application tables named workspaces, repositories, snapshots, source_files, code_chunks, conversations, messages, jobs, idempotency_keys, ingestion_usage, reviews, findings, patches, generated_tests and roadmaps. Other tables below describe future work. Cleanup currently uses jobs.

UUID primary keys, UTC timestamptz, foreign keys and indexes on all ownership/lookup fields. Use migrations (Alembic). For snapshot-bound children enforce composite foreign keys or equivalent transactional integrity so workspace, repository and snapshot cannot disagree. JSONB for structured findings/metadata, not credentials. All child access via owning workspace joins.

| Table | Essential columns and constraints |
|---|---|
| workspaces | id, session_hash UNIQUE, live_enabled, last_seen_at, expires_at, deleted_at |
| repositories | id, workspace_id FK, owner, name, active_snapshot_id nullable, deleted_at; unique active workspace/owner/name |
| snapshots | id, workspace_id, repository_id FK, branch nullable, commit_sha nullable, tree_sha nullable, status, coverage_json, summary_json, embedding_version, created_at |
| source_files | id, snapshot_id FK, path, language, sanitized_text, blob_sha, sanitized, modified, content_hash, line_count, parse_status; UNIQUE(snapshot_id,path) |
| code_chunks | id, source_file_id FK, snapshot_id FK, symbol, symbol_type, start_line, end_line, start_offset, end_offset, token_count, content_hash, chunker_version; deterministic ID; source text derived from authoritative file |
| jobs | id, workspace_id FK, snapshot_id nullable, type, status, stage, input_json, result_json, error_json, attempts, lease_owner, lease_until, next_attempt_at, created_at, updated_at |
| conversations | id, snapshot_id FK, created_at |
| messages | id, conversation_id FK, position, role, content, citations_json, grounding_status, created_at |
| reviews | id, snapshot_id FK, job_id FK, commit_sha, status, created_at, started_at, finished_at, coverage_json, warnings_json, execution_json, summary_json |
| findings | id, review_id FK, snapshot_id FK, source_file_id FK, priority, category, severity, start_line, end_line, evidence, title, explanation, impact, recommendation, confidence, verification_status, provenance_json, dedup_key; UNIQUE(review_id,dedup_key) |
| patches | id, finding_id FK, snapshot_id FK, diff, digest, applicability_status, approval_status, explanation, graph_thread_id UNIQUE, decided_at |
| generated_tests | id, snapshot_id FK, source_file_id FK, symbol, code, syntax_status, execution_status, assumptions_json |
| roadmaps | id, review_id FK, topics_json, created_at |
| idempotency_keys | workspace_id, repository_id, route, key, body_digest, result_json, expires_at; composite unique |
| usage_counters | scope, window_start, operation, request_count, reserved_tokens, actual_tokens; composite unique |
| ingestion_usage | scope PK (global or workspace), bucket UTC hour, count |
| cleanup_tasks (future, currently represented by jobs) | id, workspace_id, repository_id nullable, snapshot_ids_json, stage, status, attempts, next_attempt_at |

LangGraph checkpoint tables managed by its PostgreSQL checkpointer migrations; graph thread ownership linked to patch record. Delete checkpoints through supported persistence interface; test that cleanup actually removes state. Use restricted database credentials and avoid logging source or secrets. Expiry/deletion must remove associated content, including prompts or checkpoint payloads. Tombstones remain only as long as needed for cleanup.

## 6. Qdrant contract

Collection `wave_code_<embedding_version>` with cosine distance and dimensions taken from configured model. Point ID = deterministic UUID from snapshot, file path, line range, source hash and chunker version. Partial-line IDs additionally include both character offsets. Payload: workspace_id, repository_id, snapshot_id, commit_sha, chunk_id, file_path, start_line, end_line, embedding_version. Do not store credentials. All vector queries/deletes use ownership filters; hydrate source from PostgreSQL and revalidate ownership. Add keyword indexes for workspace/snapshot. Dense retrieval first; lexical identifier search and reciprocal rank fusion after baseline. Never mix embeddings of incompatible models. Old collections removed only after successful migration/cleanup.

## 7. Lifecycle and job orchestration

**Day 3 Milestone 02 lifecycle.** Development-only submission and reindex create an ingest job and a queued snapshot. Snapshot states are queued → ingesting → indexing → ready, with failures possible at either processing stage. The branch and SHA fields may be null until resolution. The pin survives retries. The source transaction requeues the same job ID as type `index`. Legacy `ingested` snapshots remain source-only until explicitly indexed. Index progress counts verified chunks. After exact scoped point-ID verification the final SQL transaction activates a ready snapshot with `semantic_indexed=true`. Failed candidates remain hidden from search and return `INDEX_FAILED` after scoped cleanup. The tree lists retained paths. Coverage includes counts, exclusion reasons, warnings, lines, bytes and retained languages. Reindex requests fresh source even at the same SHA. The upstream /check route remains planned. Dense search is internal.

Optional Idempotency-Key values are 1–128 visible ASCII characters. A hashed key scoped to workspace and route replays the original receipt for up to 24 hours while the repository exists. A changed normalized body returns 409. Keys are capped at 48 times the workspace hourly limit. A duplicate root submission reuses a pending or successful ingestion. Poll the job for current state. Lists use ascending UUID cursors. Deletion fences work on the target and returns 409 if an unrelated job occupies the workspace slot.

Defaults are 4 admissions per workspace and 12 globally per fixed UTC hour (INGESTION_WORKSPACE_PER_HOUR and INGESTION_GLOBAL_PER_HOUR). WORKER_CONCURRENCY=2, WORKER_POLL_SECONDS=5 and WORKER_LEASE_SECONDS=60. The worker applies the GitHub limits per retrieval attempt, disables nested HTTP retries and permits up to MAX_TRANSIENT_RETRIES additional attempts (default two). Rate limits stop the job. Retry delays are in seconds. Persistent deletion retries independently with capped exponential backoff. Download progress counts screened candidates. Persistence progress counts stored files.

Future freshness checks will mark ready snapshots outdated when the upstream SHA changes. Reindex creates a new snapshot. Keep prior snapshot readable with stale label. Switch active snapshot only after successful indexing. Deletion immediately tombstones repository and blocks all user operations; cleanup worker retries vector, checkpoint and SQL deletion. Cancel/fence active jobs and ensure they cannot recreate data after deletion.

Job: queued → running → succeeded / partial / failed; retryable errors requeue with delay. Expired running leases recovered with bounded attempts. Use PostgreSQL transaction with `FOR UPDATE SKIP LOCKED`, lease renewal and fenced completion. Enforce one active job per workspace (transactional admission) and two global AI jobs. Start worker with FastAPI lifespan; no separate paid worker for V1. Hosted sleep means no guaranteed continuous processing. Reconcile on startup; expose interrupted/queued state. Idempotent writes prevent duplicated chunks/findings on retries; provider calls may still incur repeat usage. Reserve usage before provider calls atomically, reconcile actual consumption afterwards, enforce configured daily global request/token limits.

Patch: generating → validating → invalid OR pending → approved / rejected. Export is separately gated; stale patches not exportable as current changes. Persist checkpoint and approval state; resume with thread ID only after authorization. Make resume idempotent and reconcile after a crash between checkpoint and SQL state updates. No external side effect in an interrupt node before approval.

Default limits: 150 eligible files, 100 KiB per file, 2 MiB source total, one active job per workspace, two global AI jobs, five chat submissions/minute/workspace, one review/hour/workspace, two transient retries. Max provider context/output tokens and daily global limits must be configured after smoke tests; fail closed until configured. Rate limit session creation and access-code attempts by IP and globally. Day 2 uses a database uniqueness constraint for one active job per workspace. AI jobs require the bounded workspace grant for model calls. Locked reviews run static checks. UTC request and token reservations apply to both the workspace and global account. See [access controls](FRONTEND_CONTRACT.md#live-ai-readiness). Public AI access remains disabled. Keep finite timeouts and bounded deadlines.

### Development failure diagnostics

GET /snapshots/{id} includes nullable `failure` (ErrorInfo) for the workspace's failed import or index job. Retain this explanation after navigating or dismissing the job. A connection checkout timeout returns HTTP 503 `STORAGE_BUSY`. Other database failures remain `STORAGE_UNAVAILABLE`. Neither implies a repository size failure. Authenticated reads are queued in the browser because each request refreshes the same locked session row.

## 8. Acceptance tests before frontend integration

- Valid public repository indexes immutable snapshot; invalid/private/oversized repositories fail clearly.
- GitHub URL parser rejects alternate hosts, credentials, redirects and malformed paths; source filters exclude secrets, binaries and symlinks.
- Session A cannot access Session B resources or vectors; expired and deleted sessions cannot access data.
- Reindex switches active snapshot only on success; old findings retain old SHA.
- Job polling reflects actual progress; restart recovery and partial agent failure do not fabricate success.
- Duplicate submission is idempotent; quotas enforced under concurrent requests.
- Chat citations map to retrieved source; unsupported queries abstain.
- Invalid or duplicated findings are filtered; coverage reflects incomplete scans.
- Unapproved, stale, invalid or digest-mismatched patch download fails; approved patch export works without GitHub mutation.
- Test generation reports syntax and not-run status accurately.
- Learning counts and IDs match eligible findings.
- Deletion blocks reads immediately and eventually removes vectors, checkpoints and source data; interrupted jobs cannot restore deleted data.

## 9. Open items

See the [Day 2 record](progress/DAY_02.md) for verified providers, schema and HTTP results. Chat requires a scoped provider and authorization. Reviews and patch decisions are implemented. Fix generation requires an explicitly scoped provider. Test and roadmap routes are implemented under the same provider guard. Hosting, account-wide quotas and production latency remain unverified. See [evaluation](EVALUATION.md) for benchmark criteria.
