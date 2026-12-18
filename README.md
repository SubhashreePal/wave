# WAVE

**Intelligence for better engineering.**

WAVE helps students, junior developers and open-source contributors explore public Python repositories. The long-term goal is to connect evidence from real code to review, guided fixes, tests and learning.

> **Day 5 of 7 — Fixes, tests and learning.** Live fixes and learning passed synthetic checks. Live Pytest verification remains pending. The authenticated review API queues a LangGraph workflow that combines Ruff and Bandit with optional bug, security and quality reviewers. The named response format passed a controlled synthetic review. Live AI remains disabled on the normal server.

Project duration: 14–20 December 2026 · Product owner: Subhashree Pal

## What WAVE is

**Available today** — A local FastAPI backend with 30 documented operations. The worker stores screened source at a specific Git commit. The API exposes file paths, coverage and job state. The worker uses local FastEmbed. The chat API requires a scoped provider available only inside the opt-in smoke process.

The MVP roadmap has six modules. The first module has ingestion, source analysis, chunking and dense search in place.

1. **Repository Intelligence** — index a public GitHub repository, map its structure and summarize its architecture.
2. **Repository Chat** — answer questions from actual code, with file and line citations.
3. **Multi-Agent Code Review** — specialized agents and static analysis produce structured findings with evidence and uncertainty labels.
4. **Fix Generation** — proposed diffs requiring explicit approval before patch export; no automatic repository changes.
5. **Test Generation** — downloadable Pytest tests, not executed on untrusted repositories.
6. **Learning Intelligence** — a study roadmap derived from evidence-supported findings.

## Principles

- Evidence before assumptions
- Understand before modifying
- Human approval before patch export
- Learn from identified mistakes
- Measure performance instead of making unsupported claims
- Never execute untrusted code on the application server

## Documentation

| Document | Contents | Status |
|---|---|---|
| [PRD.md](docs/PRD.md) | Product requirements v1.2 | Partially implemented |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | System design and implementation constraints | Partially implemented |
| [API_CONTRACT.md](docs/API_CONTRACT.md) | API contracts, database schemas and job lifecycle | Partially implemented |
| [EVALUATION.md](docs/EVALUATION.md) | Detailed evaluation specification | Preliminary retrieval and chat results |
| [AGENTS.md](AGENTS.md) | Development instructions and constraints for Codex | Written |
| [Day 2 completion](docs/progress/DAY_02.md) | Decisions, QA and measured limitations | Verified development baseline |
| [Day 3 results](docs/progress/DAY_03.md) | Analysis, indexing, chat and QA | 213 tests passed |
| [Day 4 handoff](docs/progress/DAY_04_HANDOFF.md) | Review orchestration and static analysis | Persistent review tested on Neon with mock specialists |

## Backend architecture and stack

| Layer | Day 2 implementation |
|---|---|
| HTTP | Python, FastAPI, Uvicorn and Pydantic. Anonymous HttpOnly session cookie and restricted origins |
| Storage | Neon PostgreSQL via SQLAlchemy and Psycopg. Alembic revision 0007, fifteen application tables plus four LangGraph tables |
| Worker | In-process polling, PostgreSQL leases and stale-write protection |
| GitHub | HTTPX read-only REST requests, commit and blob verification, screened text |
| Embeddings | FastEmbed on CPU, BAAI/bge-small-en-v1.5, 384 dimensions |
| Vector storage | One persistent Qdrant Local client, cosine similarity, verified with synthetic vectors |
| Generation | GroqCloud openai/gpt-oss-120b verified with screened public evidence in the controlled chat smoke |

A submission transaction creates the repository, snapshot and job. The API returns HTTP 202. The worker fetches public source outside the transaction and stores the screened files, then indexes them under the same job ID. Poll the job every 2–5 seconds. A successful snapshot is `ready` with `semantic_indexed=true`. The previous index stays active until the new one passes validation. Reindex currently requests fresh source. Deletion hides data immediately and schedules scoped removal.

## Current limitations

- No public search endpoint, unrestricted chat, unrestricted fix, test or roadmap generation or frontend. The upstream freshness route is deferred.
- Application AI remains disabled. Hosting, account-wide quotas and combined server plus model memory remain unverified. No deployment is active.
- Run one server process. The worker needs a running backend. Qdrant Local requires persistent storage. Qdrant Cloud remains a possible future deployment choice.
- Only submit public repositories. Screening can miss secrets. Eligible text is stored in Neon. WAVE does not execute repository code or send it to an AI service during ingestion.
- Swagger HTML and schema were checked. Interactive browser testing was blocked by the approval service usage limit.

## Development roadmap

| Day | Date | Focus |
|---|---|---|
| 1 | 14 Dec | Planning and technical design |
| 2 | 15 Dec | Project setup, infrastructure smoke tests, GitHub ingestion |
| 3 | 16 Dec | AST, embeddings, Qdrant and RAG |
| 4 | 17 Dec | Static analysis and LangGraph agents |
| 5 | 18 Dec | Fixes, approval, tests and learning |
| 6 | 19 Dec | Frontend integration and evaluation |
| 7 | 20 Dec | Deployment, documentation and demo |

Days 1–4 are complete. Day 3 retrieval and citation results are preliminary. Formal review accuracy remains unmeasured. See the [benchmark protocol](docs/EVALUATION.md).

## Local setup

Use Windows PowerShell in the WAVE root with Git, Python 3.14 x64 (tested on 3.14.2), pip and an existing Neon development database. The backend does not require Node.js, Docker or a separate Qdrant server. Package installation, model download, Neon access and live checks need network access at their respective steps.

### 1. Install and configure

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\python.exe -m pip check
if (-not (Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
```

The default tests use mocks and temporary stores. Edit only the ignored root `.env`. Shell variables override it. Keep real values out of examples, logs and command arguments.

### 2. Configure the development environment

| Variables | Local setting |
|---|---|
| APP_ENV, BACKEND_HOST, BACKEND_PORT | development, 127.0.0.1, 8000 |
| DATABASE_URL | Neon pooled TLS URL for the intended development database |
| DATABASE_DIRECT_URL | Optional direct migration URL for the same branch and database. Otherwise WAVE derives the direct Neon host |
| QDRANT_MODE, QDRANT_LOCAL_PATH | local, .qdrant-data. Leave QDRANT_URL and QDRANT_API_KEY empty |
| GITHUB_TOKEN | Optional read-only public access. Blank uses anonymous quota |
| EMBEDDING_PROVIDER, EMBEDDING_MODEL, EMBEDDING_DIMENSION | fastembed, BAAI/bge-small-en-v1.5, 384. No embedding key |
| LLM_PROVIDER, LLM_MODEL | groq, openai/gpt-oss-120b. LLM_API_KEY is needed only for an authorized remote provider check |
| CHAT_MIN_SCORE | Provisional cosine floor for chat evidence, default 0.60 |
| LIVE_AI_ENABLED | Keep false. Local indexing works independently of the remote AI gate |

Keep the other [template defaults](.env.example) for local development. Session tokens are generated per session. No workspace secret is required.

Indexing and Day 3 tests require the pinned FastEmbed cache. On a fresh checkout, populate the cache once with `.\.venv\Scripts\python.exe -m backend.app.embedding_smoke --download` (downloads the model and checks synthetic inference). Tests never download files.

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/test_structure.py backend/tests/test_semantic.py -q -s
.\.venv\Scripts\python.exe -m pytest backend -q
```

### 3. Initialize storage and start the backend

Confirm the target database before applying migrations. Stop processes using the same local vector directory before initialization.

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini current
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini check
.\.venv\Scripts\python.exe -m backend.app.database.storage
.\.venv\Scripts\python.exe -m backend.app.main
```

Open [Swagger](http://127.0.0.1:8000/docs) or the [OpenAPI schema](http://127.0.0.1:8000/openapi.json). Check [liveness](http://127.0.0.1:8000/health) and [readiness](http://127.0.0.1:8000/ready). Press Ctrl+C to stop the server.

### 4. Choose a smoke test

Use the following commands individually. Run storage and HTTP checks with the normal server stopped. Live checks consume provider or database resources. GitHub checks retrieve pypa/sampleproject. The restart check also tests ingestion, so there is no need to run all GitHub checks together.

| PowerShell command from the project root | Scope |
|---|---|
| `.\.venv\Scripts\python.exe -m backend.app.embedding_smoke --download` | First use downloads the pinned model. Omit --download for cached synthetic inference |
| `.\.venv\Scripts\python.exe -m backend.app.database_smoke --live` | Cached model, rollback-only Neon checks and scoped Qdrant persistence |
| `.\.venv\Scripts\python.exe -m backend.app.session_smoke --live` | Rollback-only Neon session and ownership checks |
| `.\.venv\Scripts\python.exe -m backend.app.github_smoke --live` | GitHub retrieval in memory |
| `.\.venv\Scripts\python.exe -m backend.app.ingestion_smoke --live` | ASGI submission, GitHub, Neon, local indexing, four searches and scoped cleanup |
| `.\.venv\Scripts\python.exe -m backend.app.http_smoke --live` | Real loopback HTTP and two successive Uvicorn processes |
| `.\.venv\Scripts\python.exe -m backend.app.provider_smoke --live --provider groq` | Separately authorized synthetic Groq check using account quota |

See [Day 4 evaluation](docs/progress/DAY_04.md), [Day 5 verification](docs/progress/DAY_05.md) and the [Day 6 handoff and API reference](docs/progress/DAY_06_HANDOFF.md).

## Day 5 test artifacts and learning roadmaps

Apply migration `0007`. Run `.\.venv\Scripts\python.exe -m pytest backend/tests/test_artifacts.py -q` for offline checks. The [API contract](docs/API_CONTRACT.md#tests) describes target selection, downloads and roadmap scoring. Generation requires a scoped provider. Test artifacts remain `not_run`. Normal operation keeps live AI disabled.

The 18 December Neon run used the pinned specialist fixture, local ingestion transport, mocked review specialists and two live Groq requests. The parse_integer case response was rejected during validation after 1,451 ms and 586 reported tokens. Only the generic validation error was retained. Subsequent failures record a safe reason for rejected case data. No live test file was produced. The roadmap response took 925 ms and 368 tokens. One security topic linked to the supported medium-severity Bandit observation (weight 2). The two unverified findings were excluded. Review coverage was partial.

The opt-in `.\.venv\Scripts\python.exe -m evaluation.artifact_smoke --neon --mock-tests` uses temporary development records with mocked cases and no live provider calls. The mock run persisted and downloaded normal, zero and invalid-string cases for parse_integer. A foreign workspace received 404. SQL and vector cleanup passed. After quota renewal and explicit authorization, use `--neon --live-tests` for one Pytest-only Groq request. The separate `--live` mode also requests a roadmap. No mode executes generated code.

## Day 5 fix proposals and approval

Run `.\.venv\Scripts\python.exe -m pytest backend/tests/test_fixes.py -q` for offline regression tests. With the existing local embedding cache, `.\.venv\Scripts\python.exe -m evaluation.fix_smoke --mock` uses the pinned specialist fixture, isolated SQLite and local Qdrant. The empty-list guard and restricted literal parser passed diff and syntax validation. Only the latter reduced diagnostics (Bandit B307). Both proposals were mocked. Behavioral correctness remains unverified.

The first two Milestone 02 live requests produced no exportable fix. Groq rejected the bug request after 1,646 ms without reporting usage. The security response took 1,120 ms and reported 612 tokens. Its literal parser diff rewrote the uncited function declaration and declared three new lines while supplying four. Validation stopped at the evidence boundary before syntax or static checks. Only the HTTP 400 classification was retained for the bug request.

Milestone 02B on 18 December used two additional Groq requests with structured replacements and server-built diffs. Both original strings matched exactly, both diffs applied in memory and both passed syntax validation. The empty-mean guard returned zero on empty input (502 tokens, 1,301 ms provider time, unchanged static diagnostics). The literal parser removed Bandit B307 (479 tokens, 845 ms). Neither introduced diagnostics. Returning zero is an unconfirmed requirement, and literal parsing changes accepted inputs and can exhaust resources. Neither patch was executed, persisted or approved. These are two synthetic observations only. Further live attempts need separate authorization.

Install the pinned backend requirements and apply Alembic head. Use `.\.venv\Scripts\python.exe -m pytest backend/tests/test_patches.py -q` for offline approval tests. The explicit development command `.\.venv\Scripts\python.exe -m evaluation.persistent_patch --neon` uses temporary SQL records and LangGraph checkpoints, a local fixture and mocked Groq and GitHub responses. The Neon run confirmed rollback after an interrupted rejection, recovery in a fresh app, two concurrent approvals returning 200, conflicting rejection returning 409, exact SHA-256 download, unchanged source and scoped checkpoint cleanup. The mock security fix removed B307. The approval integration used mocked generation. Normal fix submission remains locked. See the [approval API](docs/API_CONTRACT.md#fix-and-approval) for preview, digest decisions and export.

## Day 4 static analysis

Install the updated pins with `.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt`. Run `.\.venv\Scripts\python.exe -m pytest backend/tests/test_review.py -q` from the project root with the Day 3 tokenizer cache. The offline tests use the real compiled graph and analyzer binaries, synthetic persisted source, SQLite and temporary Qdrant storage. A controlled case checks unused imports, dynamic evaluation and an undefined name. The original held-out dispatch module serves as a clean control.

The [internal graph](docs/ARCHITECTURE.md#day-4-milestone-01-static-graph) requires an owned, ready snapshot. Results are potential issues for investigation.

## Persistent reviews

Apply migrations through `0007` before starting the worker. Submit an owned ready snapshot to `POST /api/v1/reviews`, poll the returned job and read the [report and findings](docs/API_CONTRACT.md). Normal sessions receive static analysis with an explicit partial result because live AI is disabled.

Run `.\.venv\Scripts\python.exe -m pytest backend/tests/test_reports.py -q` offline. The opt-in command `.\.venv\Scripts\python.exe -m evaluation.persistent_review --neon` writes temporary workspaces to the configured development database. It uses local fixture transport, temporary local vectors and mock specialists. The controlled run scanned three files and combined four observations into three findings. Each specialist saw two of six chunks. No file had complete AI coverage. SQL and vector cleanup passed.

## Day 4 specialist verification

Run `.\.venv\Scripts\python.exe -m pytest backend/tests/test_specialists.py -q` with the same cache. The default review still runs only static tools. The controlled fixture command `.\.venv\Scripts\python.exe -m evaluation.review_smoke --live` requires separate authorization and quota. It uses local synthetic files, isolated SQL and Qdrant, and up to three real Groq requests. It does not fetch from GitHub.

The first live attempt produced no accepted AI findings. Named response fields replaced positional arrays after that run. The 02B run accepted all three expected findings with exact source quotes and flagged none of the three clean controls. Each role reviewed only its selected chunks. See [expectations and outcomes](evaluation/specialist_expectations.md). No specialist accuracy claim is supported.

## Preliminary evaluation

[Reproduce the local run and inspect results](evaluation/results/README.md). Both synthetic fixtures together yielded 22/22 required spans across 20 answerable questions (Recall@5 100%, MRR@5 0.9375). Four of six unsupported questions retained candidates above the provisional 0.60 floor. Two live answers covered one injection attempt and one unsupported premise. Annotations await owner review. These small samples do not establish general reliability.

## Day 3 repository chat

Run offline tests with `.\.venv\Scripts\python.exe -m pytest backend/tests/test_chat.py -q`. The normal server rejects live generation. For a separately authorized live verification, stop the local server and run `.\.venv\Scripts\python.exe -m backend.app.chat_smoke --live` with the configured Groq key and available quota. This command ingests pypa/sampleproject once and sends up to four questions with screened public source excerpts to Groq. Screening can miss secrets. It uses the existing daily CLI budget, creates temporary sessions and removes their records and vectors. Keep `LIVE_AI_ENABLED=false`.

The [chat contract](docs/API_CONTRACT.md#chat) uses POST /api/v1/chat, GET /api/v1/jobs/{id} and GET /api/v1/conversations/{id}/messages. The server verifies evidence again before publishing a reply. Valid references establish provenance. They cannot establish that every claim follows from the code.

On 16 December 2026 the controlled run at commit `621e4974ca25ce531773def586ba3ed8e736b3fc` returned citations for add_one, its test and the Nox lint configuration. The customer invoice database question produced insufficient evidence with no citations. Four Groq requests used 1,515 reported tokens. Retrieval took 1,061–1,334 ms per question and generation took 760–1,233 ms. Each foreign conversation read returned 404. These are smoke observations. Formal RAG evaluation remains pending.

## Day 3 semantic indexing

The worker uses CPU batches of up to 16 with the pinned BGE Small model. SQL stores chunk ownership, line ranges and character offsets. Qdrant Local stores 384-dimensional vectors. Keep its directory on persistent storage. The internal `services.semantic.search` service verifies each result against SQL before returning text. See [publication and retrieval](docs/ARCHITECTURE.md#day-3-milestone-02-publication-and-search).

On 16 December 2026 the ASGI smoke indexed 7 retained files at pypa/sampleproject commit `621e4974ca25ce531773def586ba3ed8e736b3fc`. Five Python files parsed and two used text chunking. The 16 SQL chunks matched 16 Qdrant points. The largest input used 505 tokens. Indexing took 14.338 s including cold model loading. Process RSS grew from 196.0 to 329.7 MiB and peaked at 406.3 MiB. Four searches including Neon authorization and hydration took 1.126–1.443 s each. Top hits were `add_one`, `TestSimple.test_add_one`, `main` and a span of `pyproject.toml`. These are smoke observations only. The foreign workspace was denied and temporary records and vectors were removed.

## Day 3 source analysis

The [analysis services](docs/ARCHITECTURE.md#3-ast-parsing-and-code-aware-chunking) run on demand. The eight-file synthetic fixture yielded eight symbols and 27 chunks across 394 physical lines. All 23,775 stored characters were recovered in order. The maximum encoded input was 485 tokens. Four Python files parsed (including one empty file), two used explicit text fallback and two were documentation or manifests. These checks measure source preservation and token safety only.

## Day 2 verification notes

## Day 2 quality assurance (Milestone 07)

On 15 December 2026 all 163 baseline tests and 9 additional cases passed. Alembic reported 0002 at head with no schema changes. The dependency check passed. FastAPI validated the generated OpenAPI 3.1 schema with 14 operations. The Swagger HTML and assets passed HTTP and offline checks respectively. Interactive browser execution remains unverified because browser approval was unavailable.

The HTTP smoke test uses two successive Uvicorn processes, real loopback HTTP, two temporary workspaces and one admission. The first process leaves the job queued. The second claims jobs only in the temporary workspaces. GitHub reads are capped at 20 with retries off. The test uses the development database and the existing local collection. It removes temporary records and preserves the global admission count.

The sampleproject run matched the Milestone 06 commit, all seven stored files, 278 lines, content hashes, blob identities and coverage. Duplicate requests reused one job. One retrieval used 11 GitHub calls with 27 remaining at observation. Four foreign reads and a foreign delete returned 404. Both sessions were revoked and physical removal verified. A separate concurrent Neon admission check returned identical 202 receipts for two simultaneous requests with no retrieval.

| One Windows development run | Measured |
|---|---|
| Spawn to Uvicorn listening | 4.819 and 4.823 s |
| First health and readiness calls | 34.6 ms and 3049.2 ms |
| Repository submission | 3787.8 ms |
| Submission to observed success including restart and polling | 36.66 s |
| Second server RSS sampled during ingestion and after cleanup | 190.8–195.7 MiB and 196.9 MiB |
| Maximum simultaneous SQLAlchemy checkouts per server | 2 |
| Clean shutdown | 1.388 and 1.981 s |

These timings include remote database latency. Memory covers the whole server, including local vector storage and QA observations. The separately loaded FastEmbed model produced finite 384-dimensional synthetic vectors with zero repeat difference. No repository embeddings or paid AI calls were made. See the next section for manual Swagger steps.

## Persistent source ingestion (Day 2, Milestone 06)

Run from the WAVE root with the existing development .env, Neon connection and initialized local Qdrant collection. Stop the server before the live command because only one process can own the Qdrant directory. Keep `LIVE_AI_ENABLED=false`. No additional dependencies are needed.

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini check
.\.venv\Scripts\python.exe -m pytest backend -q
.\.venv\Scripts\python.exe -m pip check
# Explicit live check. Uses an hourly admission and at most 20 GitHub GETs.
.\.venv\Scripts\python.exe -m backend.app.ingestion_smoke --live
# Start the normal worker and API after the smoke process exits.
.\.venv\Scripts\python.exe -m backend.app.main
```

In [local Swagger](http://127.0.0.1:8000/docs) select **Try it out** and **Execute** for each operation. Keep the same browser and origin. These steps make another live retrieval.

1. POST /api/v1/sessions with no body. The browser manages the HttpOnly cookie.
2. POST /api/v1/repositories with `{"url":"https://github.com/pypa/sampleproject"}` and a fresh Idempotency-Key. Keep the three IDs in the 202 response.
3. GET /api/v1/jobs/{id} every 2–5 seconds until succeeded or failed. On failure inspect the safe error code. Respect any retry delay.
4. GET /api/v1/repositories, /api/v1/repositories/{id}, /api/v1/repositories/{id}/snapshots and /api/v1/snapshots/{id}. Use the matching IDs. Check the commit, retained paths, coverage and `semantic_indexed=true` after success.
5. DELETE /api/v1/repositories/{id}, confirm its GET returns 404 and poll the returned cleanup job. DELETE /api/v1/sessions/me last. The revoked session cannot poll its own cleanup.

**15 December 2026 observations.** Alembic 0002 matched Neon. 163 offline tests passed and pip check found no broken requirements. The explicit ASGI smoke used two temporary sessions, real GitHub, Neon and local Qdrant. The worker persisted commit `621e4974ca25ce531773def586ba3ed8e736b3fc` with 7 of 12 files (5 Python, 2 text), 10,621 bytes, 278 lines, 3 unsupported types, 2 ignored-directory exclusions and zero indexed files. All stored hashes, line counts and blob identities matched. GitHub reported 38 remaining after 11 requests. Counts and quota can change. Three foreign reads returned 404. Repository deletion left the other session intact. Scoped vector count and remaining test records were zero after cleanup. No repository embeddings were created. A temporary local Qdrant test verified removal of a matching synthetic point while preserving two controls. A separate two-connection Neon check confirmed one winning lease, renewal, expired takeover and stale-write rejection.

## Read-only GitHub retrieval (Day 2, Milestone 05)

The internal service uses HTTPX and GitHub REST API version `2026-03-10`. It accepts only HTTPS GitHub repository roots, with optional trailing slash and .git suffix. Requests go only to `api.github.com`. The standalone retrieval check performs no redirects, clones, repository execution, AI calls or storage writes. Use public repositories only. Leave `GITHUB_TOKEN` empty for anonymous access. If needed, configure a public read-only token locally. Never paste credentials into command arguments.

From the project root in PowerShell, the first command uses HTTPX MockTransport. The second explicitly contacts GitHub and is capped at 20 requests including retries. It prints metadata and aggregate statistics without printing downloaded source.

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/test_github.py -q
.\.venv\Scripts\python.exe -m backend.app.github_smoke --live
```

Observed on 15 December 2026 using [pypa/sampleproject at the verified commit](https://github.com/pypa/sampleproject/tree/621e4974ca25ce531773def586ba3ed8e736b3fc). The public repository reported main as its default branch, size 133 KiB and Python as its primary language. The repository-level language endpoint reported 2,133 Python bytes. Repository metadata and language totals are observations at request time. Only the tree and blobs are pinned to the resolved commit.

| Measurement | Observed |
|---|---|
| Commit | `621e4974ca25ce531773def586ba3ed8e736b3fc` |
| Root tree | `c7d439931f56fa21023a7a0e615b91f5699c1827` |
| Complete recursive tree | 17 entries, 5 directories, 12 files |
| Eligible and included | 7 files including 5 Python files, 10,621 bytes, 278 lines |
| Excluded before download | 2 ignored-directory files and 3 unsupported types |
| Content checks | 7 screened, 0 modified, 0 suspected-secret skips |
| Anonymous requests | 11, with 49 remaining in the last response |

Counts may change on future runs. This is an established public repository smoke check, separate from the planned owned evaluation fixture. No indexing or accuracy benchmark was performed.

Defaults are 150 eligible files, 100 KiB per file and 2 MiB total source. Individual oversized files are excluded. Truncated trees or excessive eligible counts or aggregate bytes fail the retrieval. Both metadata limits and actual streamed bytes are checked. A retry consumes the remaining byte and request budgets. Optional docs and manifests can be disabled with `GITHUB_INCLUDE_DOCS` and `GITHUB_INCLUDE_MANIFESTS`. See [.env.example](.env.example) for timeout and request settings. Source is untrusted UTF-8 text. Suspected secret files are skipped whole. Detection is heuristic and can miss secrets or flag harmless examples.

## Workspace sessions (Day 2, Milestone 04)

Run the database setup below first. The local server binds to loopback. Development accepts its own loopback origins on the configured port. The root `.env` needs no new key for local sessions. Keep `LIVE_AI_ENABLED=false`. Credentialed cross-origin access is restricted to exact origins. Use the same hostname throughout. Do not print the cookie jar or put session tokens in scripts.

```powershell
.\.venv\Scripts\python.exe -m pytest backend -q
.\.venv\Scripts\python.exe -m pip check
# Explicit real Neon test. Two simulated browser clients share a rollback-only outer transaction.
.\.venv\Scripts\python.exe -m backend.app.session_smoke --live
.\.venv\Scripts\python.exe -m backend.app.main
```

In a second PowerShell window, use the following commands to create an actual development workspace. The last operation queues cleanup and invalidates access. Physical removal runs while the backend is awake. Prefer the rollback-only smoke command for disposable checks.

```powershell
$base = "http://127.0.0.1:8000"
$headers = @{ Origin = $base }
Invoke-RestMethod -Method Post -Uri "$base/api/v1/sessions" -Headers $headers -SessionVariable waveSession
Invoke-RestMethod -Uri "$base/api/v1/sessions/me" -WebSession $waveSession
Invoke-RestMethod -Method Delete -Uri "$base/api/v1/sessions/me" -Headers $headers -WebSession $waveSession
```

For Swagger open [local API docs](http://127.0.0.1:8000/docs) in a fresh private window. Select **Try it out** and **Execute** on POST /api/v1/sessions with no body. GET /api/v1/sessions/me should return the same workspace ID. The browser manages the HttpOnly cookie. GET /api/v1/jobs/{id} with a fresh UUID should return 404. DELETE /api/v1/sessions/me returns 202. The next GET /api/v1/sessions/me returns 401. A successful owner job lookup and cross-workspace checks use the synthetic fixtures in the live command. Only authenticated development sessions can submit ingestion jobs.

Production requires `APP_ENV=production`, an explicit JSON list of HTTPS origins in `CORS_ALLOWED_ORIGINS`, and a private random `PROXY_SECRET` of at least 32 characters. A trusted same-origin HTTPS proxy must strip incoming `X-Wave-Proxy` and `X-Wave-Client-IP`, inject its server-only credential and verified client IP, and forward the original Origin and cookie. Without a verified address the backend limits by peer IP. Creation and unlock each default to 10 attempts per IP and 60 total per rolling minute per process. Use `SESSION_REQUESTS_PER_IP` and `SESSION_REQUESTS_GLOBAL` to configure them. Swagger and the OpenAPI schema are development-only. No proxy deployment or AI unlock is active.

## Database integration (Day 2, Milestone 03)

Keep `LIVE_AI_ENABLED=false`. For a fresh checkout copy `.env.example` to the root `.env` once and set `DATABASE_URL` to the Neon TLS connection string. Do not overwrite an existing file. Shell settings take precedence. Sessions use the pooled endpoint with two connections maximum, five seconds to wait for the pool, eight seconds to connect and a ten-second query timeout. Alembic uses a direct connection. For Neon it removes the host's `-pooler` suffix unless you supply `DATABASE_DIRECT_URL`. Use a matching direct URL to the same database and branch.

Use `QDRANT_MODE=local` and `QDRANT_LOCAL_PATH=.qdrant-data`. Leave `QDRANT_URL` and `QDRANT_API_KEY` blank. Paths resolve under the project root. One server process owns the local directory. Stop the server before running a separate storage command. Local persistence requires a persistent filesystem. An ephemeral hosting restart, redeploy or spin-down can lose vectors. Cloud remains optional for a future approved deployment with `QDRANT_MODE=cloud`, an HTTPS URL and backend API key. No cloud cluster was provisioned.

Run from the WAVE root after dependency installation. Review the target database before upgrading. The first command applies pending migrations.

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini current
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini check
.\.venv\Scripts\python.exe -m backend.app.database.storage
```

The last command initializes or verifies the model-versioned collection. A size, distance or metadata mismatch stops initialization without replacing existing data. The local database smoke test below requires the cached model described in the next section. It uses the configured Neon database in a rollback-only transaction and a separate local smoke collection with unique synthetic scopes. It sends no requests to Groq or Gemini. Default Pytest uses temporary local collections and mocked remote services.

```powershell
.\.venv\Scripts\python.exe -m backend.app.database_smoke --live
```

At Milestone 03 both Neon endpoints returned 1 at revision 0001. Milestone 06 advanced the verified schema to 0002. Synthetic CRUD, ownership constraints, active-job uniqueness and rollback passed. Three real 384-dimensional vectors supplied four distinct points across two workspaces and three snapshots. Cosine scores were 0.893616 for the relevant source and 0.354971 for the control. Reopening retained the points. Scoped deletion preserved the other snapshots. Cleanup removed the synthetic records and points.

Start the backend as above. `Invoke-RestMethod http://127.0.0.1:8000/ready` checks PostgreSQL schema availability and Qdrant collection compatibility. Expect HTTP 200 when ready or 503 when either store is unavailable. `/health` remains independent. Neither endpoint exposes credentials.

## Local embeddings (Day 2, Milestone 02B)

Install the pinned dependencies above. For a new checkout, copy `.env.example` to `.env` if absent. Use `EMBEDDING_PROVIDER=fastembed`, `EMBEDDING_MODEL=BAAI/bge-small-en-v1.5` and `EMBEDDING_DIMENSION=384`. No API keys are needed for the local check. Keep `LIVE_AI_ENABLED=false`.

```powershell
# First use, fetch the pinned weights and tokenizer into ignored .fastembed-cache/
.\.venv\Scripts\python.exe -m backend.app.embedding_smoke --download
# Subsequent runs use only cached files
.\.venv\Scripts\python.exe -m backend.app.embedding_smoke
```

FastEmbed 0.10.0 uses the quantized ONNX export [Qdrant/bge-small-en-v1.5-onnx-Q](https://huggingface.co/Qdrant/bge-small-en-v1.5-onnx-Q/tree/aa8f8b060edb00e03bfdd08813a2949946c8ba55) with ONNX Runtime 1.32.0 on one CPU thread. The five files total about 64.1 MiB. Loading is deferred until first use. A missing cache fails locally. Synthetic text stays on the computer. No application route invokes AI.

Measured offline on Windows x64, Python 3.14.2, 15 December 2026. The cached load includes imports and excludes the download. Timings are individual samples.

| Process | Load | Document / repeat | Query / repeat | RSS before / final | Peak working set |
|---|---:|---:|---:|---:|---:|
| Local smoke | 1.637 s | 34.73 / 31.66 ms | 23.46 / 25.06 ms | 47.1 / 223.8 MiB | 255.8 MiB |
| FastAPI and provider SDKs imported | 1.528 s | 39.01 / 36.39 ms | 26.78 / 26.08 ms | 79.3 / 251.2 MiB | 282.9 MiB |

All five vectors per run had 384 finite values. Repeated document and query vectors had zero maximum absolute difference. The empty-list question scored 0.737533 cosine similarity with a division-by-zero explanation and 0.335384 with a gardening passage. This is one sanity check. Retrieval accuracy on Python repositories remains unmeasured.

[Render Free](https://render.com/docs/compute-plans) lists 512 MB and 0.1 CPU. A single process is a candidate for a trial. Measure actual Linux peak memory, CPU latency and concurrent work before deployment. [Free services lose runtime files on spin-down](https://render.com/docs/free), so plan to bundle the cache during build. No deployment was attempted.

## Provider validation (15 December 2026)

Historical Milestone 02 measurements below. Groq remains approved. Gemini was superseded by local FastEmbed after access denial. The retained Gemini adapter requires an explicit matching provider, model and key. No automatic fallback. The default unit tests mock provider calls. An explicitly authorized Groq-only check uses `.\.venv\Scripts\python.exe -m backend.app.provider_smoke --live --provider groq` with `LLM_API_KEY`. Omitting the provider flag checks Groq and the configured embedding provider.

| Live operation | Outcome | Client elapsed | Reported tokens |
|---|---|---|---|
| Groq catalog | Both approved models listed | 874.5 ms | N/A |
| Groq openai/gpt-oss-120b text | PASS | 320.6 ms | 102 |
| Same model, strict JSON code diagnosis | PASS, ZeroDivisionError for [] | 682.0 ms | 246 |
| Gemini gemini-embedding-001 document | Access denied | 614.5 ms | Unknown |
| Gemini model metadata diagnostic | embedContent listed | 458.2 ms | N/A |
| Gemini query, separate diagnostic | HTTP 403, free-tier billing restriction | 699.9 ms | Unknown |

These are individual observations. The 20B alternative was listed only. Neither Gemini request returned a vector. The former 768-dimensional setting was never verified. The CLI stops after the first failed operation per provider. No billing changes or fallback models. No benchmark was run.

The remote provider CLI uses a 20-second default timeout and zero retries. Daily local ceilings are six Groq calls and four Gemini calls per UTC day. Each attempt reserves 1,536 or 256 tokens respectively, including failures and catalog checks, with up to 512 completion tokens. Smaller configured limits take precedence. Ignored `.provider-usage/` files record occupied slots only. These conservative per-checkout limits do not measure account-wide quotas. Application AI remains disabled pending confirmed global limits and durable quota accounting.

## How we work with Codex

Product decisions, requirements, architecture and AI logic are decided by the product owner. Codex implements approved changes. Each implementation prompt specifies objective, existing context, technical requirements, constraints, expected output, acceptance tests, what Codex must explain and a completion report. Codex inspects existing code before modifying it, runs relevant tests and reports failures honestly.
