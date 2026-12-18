# Day 6 handoff

Planning only. Wait for product-owner authorization before implementation. Start with the [Day 5 results](DAY_05.md) and [API contract](../API_CONTRACT.md).

## Live Pytest correction comes first

Live Pytest verification remains pending. After UTC quota renewal and explicit approval, check local usage and provider limits. From the project root, run once with the existing venv, migrated development database and local embedding cache.

```powershell
.\.venv\Scripts\python.exe -m evaluation.artifact_smoke --neon --live-tests
```

This targets only parse_integer in the pinned synthetic fixture. It allows at most one Groq request, with no retries, mocked review specialists and local GitHub transport. Avoid the two-request --live mode for this check. Record safe failure codes, attempts, usage and latency. Verify exact target, import, assumptions, normal, boundary and exception cases, download equality, foreign denial and cleanup. Keep execution_status=not_run. Do not execute tests or repository code. A valid syntax check does not establish correct expected behavior.

## React and Vite plan

- Build the engineering dashboard with accessible black, white, grey and electric-blue styling. Show owned repositories, selected snapshot, indexed coverage, current job and partial or failed results. Use explicit loading, empty, error and expired states.
- Separate typed API calls from views. Start by restoring the session. Show repository submission, immutable snapshot and commit selection, tree, reindex and deletion. Development ingestion accepts a public GitHub root URL. Production ingestion is restricted. There is no implemented upstream /check endpoint.
- Keep the IDs returned by submissions. There are no list routes for conversations, patches, generated tests or roadmaps. Chat uses a snapshot and optional conversation ID. Show abstention, citation paths, exact line ranges and pinned commit links. Render code and model text as escaped text. Do not execute embedded HTML.
- Show review status, separate static and AI coverage, filters, severity, confidence, provenance and unverified labels. Preserve partial warnings. Present the exact patch diff, source identity, validation, risks and digest before explicit approve or reject. On 409 refresh the preview and require user action. Only download after approval. Never write to GitHub.
- Select a test target by exact file path and function or Class.method. Support manual entry where symbol details are unavailable. Distinguish syntax checks, abstention, failed generation and not_run. Download attachments as bytes. Show roadmap scores, counts, recurring concerns, supporting finding links, exercises, objectives, curated resources and partial or empty states. Do not infer authorship or ability.
- Poll GET /jobs/{id} every 2-5 seconds until succeeded, partial or failed. Stop on unmount, expiry or deletion. Render stage, completed, total and unit only when available. Avoid invented percentages. Show retryable failures and honor Retry-After. Use a stable Idempotency-Key for replay of one submission. Never replay decisions automatically. One active job per workspace. Session deletion clears the cookie immediately.
- Keep public AI locked. The unlock endpoint currently returns 403. Before any live access, require approval, validated demo unlock, server-side authorization, atomic global and workspace rate and token reservations, request timeouts, provider caps and a kill switch. The local CLI ledger is per checkout. Free-tier availability is unverified. Never move credentials into Vite variables or the browser.
- Exercise full-stack integration with controlled fixtures first. Check two independent browsers, refresh and recovery, stale downloads, deletion, CSRF, session expiry, provider errors and quota exhaustion. Keep live calls separately authorized. Do not bypass disabled routes for the demo.

## Browser contract

Use the same-origin proxy with credentials included. All paths below except /health and /ready use the /api/v1 prefix. POST /sessions requires an allowed Origin and no body. Other versioned operations require its HttpOnly cookie. Development uses wave_session on loopback, production uses secure __Host-wave_session and requires the trusted proxy to inject X-Wave-Proxy. Never send the proxy secret from React. Mutations require exactly one allowed Origin. Inactivity expires the session after 24 hours. Treat 401 as session loss and 404 as missing or foreign. No bearer token or workspace ID authorizes access.

Use JSON unless the body is absent. A dash means omit the body. IDs in paths are UUIDs. Query parameters are optional. List limit defaults to 20, range 1-100. Follow next_cursor until null. Filters are high, medium, low, info and bug, security, quality. The approval digest is the exact lowercase 64-character SHA-256. Download errors use JSON. Readiness returns the same shape on 503. ErrorResponse wraps error with code, message, retryable, request_id and details. Handle 403 access/origin, 409 conflicts, 422 validation, 429 quotas and 5xx availability. See the development /openapi.json for constraints and /docs for manual checks.

### Implemented routes

Extracted from the local FastAPI development schema. The middle column names a JSON body or lists query keys.

| Method and path | Input | Response |
|---|---|---|
| GET /health | - | 200 `{"status":"ok"}` |
| GET /ready | - | 200 Readiness |
| POST /sessions | - | 201 SessionCreated |
| GET /sessions/me | - | 200 SessionInfo |
| DELETE /sessions/me | - | 202 Revoked |
| POST /sessions/unlock | Unlock | 403 ErrorResponse |
| GET /repositories/{id} | - | 200 RepositoryInfo |
| DELETE /repositories/{id} | - | 202 Revoked |
| POST /repositories | Submission | 202 Accepted |
| GET /repositories | cursor, limit | 200 RepositoryPage |
| POST /repositories/{id}/reindex | - | 202 Accepted |
| GET /repositories/{id}/snapshots | cursor, limit | 200 SnapshotPage |
| GET /snapshots/{id} | - | 200 SnapshotInfo |
| POST /chat | ChatRequest | 202 ChatReceipt |
| GET /conversations/{id}/messages | cursor, limit | 200 MessagePage |
| GET /jobs/{id} | - | 200 JobInfo |
| POST /reviews | ReviewRequest | 202 ReviewReceipt |
| GET /reviews | repository_id, snapshot_id, cursor, limit | 200 ReviewPage |
| GET /reviews/{id} | - | 200 ReviewInfo |
| GET /reviews/{id}/findings | severity, category, cursor, limit | 200 FindingPage |
| POST /fixes | FixRequest | 202 PatchReceipt |
| GET /fixes/{id} | - | 200 PatchPreview |
| POST /fixes/{id}/approve | DecisionBody | 200 DecisionResult |
| POST /fixes/{id}/reject | DecisionBody | 200 DecisionResult |
| GET /fixes/{id}/download | - | 200 text/x-diff |
| POST /tests | GenerateTests | 202 TestsReceipt |
| GET /tests/{id} | - | 200 GeneratedResult |
| GET /tests/{id}/download | - | 200 text/plain |
| POST /learning/roadmaps | LearnRequest | 202 LearnReceipt |
| GET /learning/roadmaps/{id} | - | 200 RoadmapResult |

### JSON shapes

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
- **SessionInfo** `workspace_id uuid, expires_at date-time, live_enabled boolean`
- **SnapshotInfo** `id uuid, created_at date-time, commit_sha string or null, branch string or null, semantic_indexed? boolean, status string, repository_id uuid, coverage object or null, summary object or null, tree string[]`
- **SnapshotPage** `items SnapshotSummary[], next_cursor uuid or null`
- **SnapshotSummary** `id uuid, created_at date-time, commit_sha string or null, branch string or null, semantic_indexed? boolean, status string`
- **Submission** `url string`
- **TestsReceipt** `job_id uuid, test_id uuid`
- **Topic** `category string, topic_name string, priority integer, count integer, supporting_finding_ids uuid[], concerns object, recurring string[], explanation string, concept string, exercise string, learning_objective string, resource_url string or null`
- **Unlock** `access_code string (sensitive)`
