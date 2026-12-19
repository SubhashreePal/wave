# WAVE frontend contract

Day 6, Milestone 03 · migration 0008. These 30 operations describe the installed API. A registered operation can still be locked. Check the development server's `/openapi.json` for machine-readable shapes and `/docs` for manual inspection.

## Browser transport

- Prefix all paths with `/api/v1` except the two probes. Path IDs and query IDs are UUIDs. Send `Content-Type: application/json` for named bodies using the [shape reference](#json-shapes). Omit the body entirely for `-`, including session creation and reindex. Lowercase input lists are optional query parameters. Use `limit` 1–100 (default 20) and the returned `next_cursor` as `cursor` until null. Reset pagination on filter changes.
- Prefer a same-origin proxy and `credentials: "include"`. Development requires loopback connections. Allow the exact browser origin via `CORS_ALLOWED_ORIGINS` (e.g. `["http://localhost:5173"]` for Vite). Preserve the browser's Origin and Set-Cookie through the proxy. CSRF defense requires exactly one allowed Origin on POST and DELETE. GET with Origin is also checked. There is no separate CSRF token.
- CORS allows credentials, GET/POST/DELETE and Content-Type/Idempotency-Key. Cross-origin scripts may lack access to Retry-After and Content-Disposition. Production requires HTTPS and a trusted proxy injecting `X-Wave-Proxy` from `PROXY_SECRET` on versioned requests. Strip client-supplied proxy headers and only set `X-Wave-Client-IP` from a verified address. Keep all secrets out of Vite.
- Optional `Idempotency-Key` applies to submissions for repositories, reindex, chat, reviews, fixes, tests and roadmaps. Send one value of 1–128 visible ASCII characters without spaces. Reuse the same key only for replay of the same action within 24 hours. Changed input can return 409. Disable automatic mutation retries.

## Health and readiness

| Method and path | JSON body or query keys | Response |
|---|---|---|
| GET /health | - | 200 `{"status":"ok"}` |
| GET /ready | - | 200 Readiness |

Public. Health checks process liveness. Readiness checks PostgreSQL and Qdrant, returning the same Readiness shape on 503. Check values are `ok` or `unavailable`.

## Anonymous workspace

| Method and path | JSON body or query keys | Response |
|---|---|---|
| POST /sessions | - | 201 SessionCreated |
| GET /sessions/me | - | 200 SessionInfo |
| DELETE /sessions/me | - | 202 Revoked |
| POST /sessions/unlock | Unlock | 200 SessionInfo when enabled, otherwise 403 ErrorResponse |

Restore with GET first. Create a session on explicit start. All other versioned operations require the session cookie, including unlock. The server owns workspace identity. Cookies are host-only, HttpOnly and SameSite=Lax with sliding 24-hour inactivity expiry. Development uses `wave_session` under `/api/v1` and production uses Secure `__Host-wave_session` under `/`. Deletion revokes access immediately, so discard local state without polling its cleanup job.

`live_available` indicates server configuration and kill-switch state. Show a password field only when available and locked. A successful unlock grants up to one hour, bounded by session expiry. Discard the code immediately. Never store it. Disabled access and rejected codes return `403 LIVE_ACCESS_REQUIRED`. Session permission does not guarantee remaining quota.

## Repositories and snapshots

| Method and path | JSON body or query keys | Response |
|---|---|---|
| GET /repositories/{id} | - | 200 RepositoryInfo |
| DELETE /repositories/{id} | - | 202 Revoked |
| POST /repositories | Submission | 202 Accepted |
| GET /repositories | cursor, limit | 200 RepositoryPage |
| POST /repositories/{id}/reindex | - | 202 Accepted |
| GET /repositories/{id}/snapshots | cursor, limit | 200 SnapshotPage |
| GET /snapshots/{id} | - | 200 SnapshotInfo |

Development accepts a public GitHub repository root URL (maximum 256 characters). Use ingestion_allowed for both submission and reindex. Production requires a valid workspace grant. The snapshot detail summary includes a bounded symbol_preview of path/name/kind records for indexed symbols. Suggestions are candidates and the server validates the target independently. Reindex resolves the default branch again. Keep the accepted repository, snapshot and job IDs. Follow queued → ingesting → indexing → ready or failed. Older records can show ingested or outdated. The previous active snapshot remains until success. Refresh the repository and snapshot after completion. Use the ready snapshot for semantic actions, since `semantic_indexed` alone may also describe an outdated snapshot. A tree contains paths only. Deletion immediately hides the repository and queues cleanup. Clear its cached children.

## Repository chat

| Method and path | JSON body or query keys | Response |
|---|---|---|
| POST /chat | ChatRequest | 202 ChatReceipt |
| GET /conversations/{id}/messages | cursor, limit | 200 MessagePage |

Send a nonblank question (1–2,000 characters, entire request ≤16 KiB). Omit or null the conversation ID initially, then reuse the receipt ID only with that snapshot. After polling, fetch messages. Both roles use `answer`. Display `insufficient_evidence` as abstention, retain warnings and show cited path, symbol, commit and line range. Render untrusted text escaped. Only link validated HTTPS GitHub URLs matching the cited snapshot and commit.

## Background jobs

| Method and path | JSON body or query keys | Response |
|---|---|---|
| GET /jobs/{id} | - | 200 JobInfo |

A 202 acknowledges admission. Track the receipt IDs per workspace across refreshes. There is no job list, event stream or general discovery endpoint for conversations, patches, tests or roadmaps. Poll every 2–5 seconds while `queued` or `running`. Ingestion can requeue the same ID for indexing. Show actual stage and progress, with indeterminate UI for unknown totals. Stop on `succeeded`, `partial` or `failed`, unmount, deletion or session loss. Inspect nested error even on HTTP 200. Refresh the target resource and surface partial coverage. Allow one active job per workspace.

## Reviews and findings

| Method and path | JSON body or query keys | Response |
|---|---|---|
| POST /reviews | ReviewRequest | 202 ReviewReceipt |
| GET /reviews | repository_id, snapshot_id, cursor, limit | 200 ReviewPage |
| GET /reviews/{id} | - | 200 ReviewInfo |
| GET /reviews/{id}/findings | severity, category, cursor, limit | 200 FindingPage |

Use the selected snapshot. Keep static and AI coverage distinct. A completed workflow can have incomplete coverage. With live AI locked, show available static results and the partial warning. Filter by `high`, `medium`, `low`, `info` or by category `bug`, `security`, `quality`. Preserve priority, confidence, verification status, tool rules, provenance and pinned evidence ranges. Rejected findings are excluded. Label unverified findings explicitly.

## Patch preview and human decision

| Method and path | JSON body or query keys | Response |
|---|---|---|
| POST /fixes | FixRequest | 202 PatchReceipt |
| GET /fixes/{id} | - | 200 PatchPreview |
| POST /fixes/{id}/approve | DecisionBody | 200 DecisionResult |
| POST /fixes/{id}/reject | DecisionBody | 200 DecisionResult |
| GET /fixes/{id}/download | - | 200 text/x-diff |

Use an eligible tool-supported or evidence-supported finding. Preview the single-file diff verbatim with source hash, commit, explanation, details, validation and warnings. Require valid applicability and pending approval before presenting decisions. Submit the exact displayed `patch_digest` (64 lowercase hexadecimal characters) only on explicit human action. Repeating an identical decision is idempotent. Refresh on conflict and require renewed user action.

Only approved, valid patches may download as `wave-{id}.patch`. The server rechecks ownership, source, digest, applicability and upstream freshness. Handle stale source (409) and unavailable freshness (502) without offering a cached copy. Save bytes locally. No GitHub write operation exists.

## Generated Pytest artifacts

| Method and path | JSON body or query keys | Response |
|---|---|---|
| POST /tests | GenerateTests | 202 TestsReceipt |
| GET /tests/{id} | - | 200 GeneratedResult |
| GET /tests/{id}/download | - | 200 text/plain |

Use exact snapshot-relative file path (1–4,096 characters) and symbol (1–512 characters). Support simple synchronous top-level functions and `Class.method`. Provide manual entry because no symbol lookup endpoint exists. Show queued, generating, generated, abstained or failed states. Display assumptions, warnings, syntax status and validation. Only offer a generated, syntax-valid file using the suggested filename. Hosted `execution_status` is always `not_run`. Never run downloaded code. Live generation verification is pending.

## Learning roadmaps

| Method and path | JSON body or query keys | Response |
|---|---|---|
| POST /learning/roadmaps | LearnRequest | 202 LearnReceipt |
| GET /learning/roadmaps/{id} | - | 200 RoadmapResult |

Use a succeeded or partial review. Preserve `partial_review` and warnings. Show an honest empty result when no eligible evidence exists, even with AI disabled. For generated topics, display weighted priority (high 3, medium 2, low/info 1 per eligible finding), count, recurring concerns, supporting finding IDs, explanation, concept, exercise and objective. Link findings through the review's paginated results. Use only available curated resources. Avoid claims about individual ability.

## Errors and recovery

Versioned API failures use `ErrorResponse` below, including failed downloads. Check HTTP status before reading attachment bytes. Branch on `error.code`, show the safe message and request ID, and honor `retryable`. Handle network failures, CORS rejection and non-JSON proxy errors separately.

| HTTP | Code and action |
|---|---|
| 400 / 422 | `INVALID_GITHUB_URL` or `VALIDATION_ERROR`. Correct the input. Field errors may be hidden. |
| 401 | `SESSION_REQUIRED` or `SESSION_EXPIRED`. Stop polling, clear workspace caches and offer a fresh session. |
| 403 | `INVALID_ORIGIN` requires proxy/origin correction. `LIVE_ACCESS_REQUIRED` keeps AI controls locked. |
| 404 | `RESOURCE_NOT_FOUND` covers missing, deleted and foreign resources. |
| 409 | `JOB_ALREADY_ACTIVE`, `SNAPSHOT_NOT_READY`, `SNAPSHOT_STALE`, `IDEMPOTENCY_CONFLICT` or `APPROVAL_CONFLICT`. Refresh relevant state before proceeding. |
| 429 | `RATE_LIMITED` supplies `Retry-After: 60`. `QUOTA_EXHAUSTED` can require waiting for the hourly window. |
| 500 / 502 / 503 | `INTERNAL_ERROR`, `UPSTREAM_INVALID_RESPONSE`, `STORAGE_BUSY` (pool wait timeout) or `STORAGE_UNAVAILABLE` (database request failed). Surface failure and avoid blind resubmission. |

## Live AI readiness

Keep `LIVE_AI_ENABLED=false` for normal use. Enabling real calls requires separate owner authorization. In an approved configuration set a random server-only `DEMO_ACCESS_CODE` (16 to 256 characters), `WORKSPACE_DAILY_REQUEST_LIMIT`, `WORKSPACE_DAILY_TOKEN_LIMIT`, both global daily caps, context and output limits and the provider credentials. Missing limits fail closed. Never set these in Vite. Grant and session expiry are independent. Code checks use fixed-length digest comparison. Session revocation invalidates the grant. Create an empty `.ai-disabled` file in the project root to stop new calls immediately. This cannot recall requests already in flight.

The worker resolves the workspace and immutable snapshot again under the lease. An originally static review stays static. PostgreSQL serializes UTC reservations for global and workspace request and token counters and records the attempted job role before dispatch. Each attempt reserves 1,536 tokens. Reported usage replaces the estimate on success. Unknown outcomes retain the reservation. Hashed daily workspace counters survive deletion to prevent quota resets. Calls have no automatic SDK or application retries. The web provider also shares the checkout's CLI slot files, capped at six requests and 9,216 reserved tokens per UTC day or lower configured limits. Standalone CLI usage is local, so independent checkouts must not share an account without coordinating quotas. Upstream availability is never guaranteed.

**Existing controls.** Defaults include in-process session creation and unlock limits per route (10/IP and 60 global per minute), ingestion counters (4/workspace and 12 global per UTC hour), five chats per workspace per minute, one review per workspace per rolling hour and one active job per workspace. Worker concurrency and the global AI job limit default to two each. The local smoke ledger cannot enforce a shared daily provider budget.

**Server configuration**

1. Keep server configuration private. Verify `APP_ENV`, `BACKEND_HOST`, `BACKEND_PORT`, `CORS_ALLOWED_ORIGINS`, production `PROXY_SECRET`, `DATABASE_URL` and migration `DATABASE_DIRECT_URL`. Local indexing uses `QDRANT_MODE=local`, persistent `QDRANT_LOCAL_PATH=.qdrant-data`, `EMBEDDING_PROVIDER=fastembed`, `EMBEDDING_MODEL=BAAI/bge-small-en-v1.5` and `EMBEDDING_DIMENSION=384`.
2. For controlled generation validate `LLM_PROVIDER=groq`, `LLM_MODEL=openai/gpt-oss-120b`, `LLM_API_KEY`, `LLM_MAX_CONTEXT_TOKENS`, `LLM_MAX_OUTPUT_TOKENS`, `LLM_DAILY_REQUEST_LIMIT`, `LLM_DAILY_TOKEN_LIMIT`, `PROVIDER_TIMEOUT_SECONDS` and `MAX_TRANSIENT_RETRIES`. Daily caps are currently unset. Generation uses Groq GPT-OSS 120B with at most 384 output tokens in a 1,536-token slot. The one-request live Pytest smoke remains pending due to the exhausted UTC ledger.

## Implemented local client

The approved Day 6 design uses electric orange. The landing page and local demonstration have no API calls. Only entering `/app` loads the workspace client. Frontend source is in [frontend/src](../frontend/src). See [startup instructions](../README.md#run-the-frontend-locally).

The client uses three-second polling and retains selected IDs, the most recent job and artifact receipt IDs in tab session storage by workspace and snapshot. Query data stays in memory. Closing the tab can lose discovery of conversations and artifacts without list routes. A session error clears active workspace state. A failed submission is never automatically replayed. Refresh before manually resubmitting after an ambiguous network error. Health checks are opt-in under Session. The normal browser suite intercepts responses. The separate integration command exercises real application services with mocked external transports.

## Frontend integration sequence

1. Use React, Vite and TypeScript with a same-origin development proxy and one typed client for cookies, errors, JSON and attachments. Use React Router for workspace dashboard, repository/snapshot and resource detail views. Scope TanStack Query keys by workspace and resource identity for pagination, polling and invalidation. Clear on session change.
2. Build repository management, job recovery and static reports first. Add gated chat, patch preview and decisions, test downloads and learning views as access allows. Use Tailwind CSS for accessible high-contrast layouts, Lucide React with text labels and Motion for React for brief transitions respecting reduced motion.
3. Verify with two isolated browser sessions and controlled fixtures. Exercise refresh, expiry, deletion, stale decisions, failures and quota limits. The stack fits HTTP polling. Integration constraints are exact origins, the trusted proxy, limited resource discovery, production ingestion restrictions and disabled AI.

## JSON shapes

A trailing ? marks an optional key. A nullable value can be null even when its key is required. Field groups named object carry additional JSON data. UUIDs and UTC datetimes are strings.

- **Accepted** `repository_id uuid, snapshot_id uuid, job_id uuid, status string`
- **ChatReceipt** `job_id uuid, conversation_id uuid`
- **ChatRequest** `snapshot_id uuid, question string, conversation_id? uuid or null`
- **DecisionBody** `patch_digest string`
- **DecisionResult** `patch_id uuid, status approved/rejected`
- **ErrorResponse** `error ErrorInfo`
- **ErrorInfo** `code string, message string, retryable boolean, request_id uuid, details? object`
- **FindingPage** `items FindingInfo[], next_cursor uuid or null`
- **FindingInfo** `id uuid, review_id uuid, snapshot_id uuid, commit_sha string, source_file_id uuid, created_at date-time, priority integer, category string, agent string or null, title string, explanation string, impact string or null, recommendation string, severity string, confidence string, verification_status string, file_path string, start_line integer, end_line integer, evidence string, static_rule_ids string[], provenance object[]`
- **FixRequest** `finding_id uuid`
- **GenerateTests** `snapshot_id uuid, file_path string, symbol_name string`
- **GeneratedResult** `snapshot_id uuid, file_path string, symbol_name string, job_id uuid, test_id uuid, status string, commit_sha string, source_file_id uuid, source_hash string, blob_sha string, start_line integer, end_line integer, suggested_filename string, code string or null, syntax_status string, execution_status not_run, assumptions string[], warnings string[], validation object`
- **JobInfo** `id uuid, created_at date-time, snapshot_id uuid or null, type string, status string, stage string or null, progress Progress or null, result JobResult or null, error ErrorInfo or null`
- **JobResult** `type string, id uuid`
- **LearnReceipt** `job_id uuid, roadmap_id uuid`
- **LearnRequest** `review_id uuid`
- **MessagePage** `items ChatMessage[], next_cursor uuid or null`
- **ChatMessage** `id uuid, created_at date-time, snapshot_id uuid, role user/assistant, answer string, grounding_status cited/insufficient_evidence or null, citations Citation[], warnings string[]`
- **Citation** `chunk_id uuid, snapshot_id uuid, commit_sha string, file_path string, symbol string or null, start_line integer, end_line integer, start_offset integer, end_offset integer, url string`
- **PatchPreview** `id uuid, job_id uuid, finding_id uuid, snapshot_id uuid, commit_sha string, source_hash string, diff string or null, patch_digest string or null, explanation string or null, approval_status unavailable/pending/approved/rejected, applicability_status generating/validating/invalid/valid, created_at date-time, validated_at date-time or null, decided_at date-time or null, details object, validation object, warnings string[]`
- **PatchReceipt** `patch_id uuid, job_id uuid`
- **Progress** `completed integer, total integer or null, unit string`
- **Readiness** `status ready/unavailable, checks object`
- **RepositoryInfo** `id uuid, created_at date-time, owner string, name string, active_snapshot SnapshotSummary or null, coverage object or null, summary object or null`
- **RepositoryPage** `items RepositoryInfo[], next_cursor uuid or null`
- **ReviewInfo** `id uuid, job_id uuid, repository_id uuid, snapshot_id uuid, commit_sha string, status string, created_at date-time, started_at date-time or null, finished_at date-time or null, findings_count integer, coverage object, summary object, execution object, warnings string[]`
- **ReviewPage** `items ReviewInfo[], next_cursor uuid or null`
- **ReviewReceipt** `review_id uuid, job_id uuid`
- **ReviewRequest** `snapshot_id uuid`
- **Revoked** `job_id uuid, status queued`
- **RoadmapResult** `review_id uuid, id uuid, snapshot_id uuid, job_id uuid, commit_sha string, status string, partial_review boolean, topics Topic[], warnings string[]`
- **SessionCreated** `workspace_id uuid, expires_at date-time`
- **SessionInfo** `workspace_id uuid, expires_at date-time, live_enabled boolean, live_available? boolean, live_until? date-time or null, ingestion_allowed boolean, ai_requests_remaining integer or null`
- **SnapshotInfo** `id uuid, created_at date-time, commit_sha string or null, branch string or null, semantic_indexed? boolean, status string, repository_id uuid, coverage object or null, summary object or null, tree string[], failure? ErrorInfo or null`
- **SnapshotPage** `items SnapshotSummary[], next_cursor uuid or null`
- **SnapshotSummary** `id uuid, created_at date-time, commit_sha string or null, branch string or null, semantic_indexed? boolean, status string`
- **Submission** `url string`
- **TestsReceipt** `job_id uuid, test_id uuid`
- **Topic** `category string, topic_name string, priority integer, count integer, supporting_finding_ids uuid[], concerns object, recurring string[], explanation string, concept string, exercise string, learning_objective string, resource_url string or null`
- **Unlock** `access_code string (sensitive)`
