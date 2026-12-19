# WAVE — Architecture

**Status:** Day 5 Milestone 03. Health, readiness, provider adapters, storage, anonymous sessions, scoped reads, leased job execution, durable GitHub source ingestion and cleanup are implemented. See README for measured results. Technology and provider choices marked *proposed* are not confirmed.

---

## 1. System overview

WAVE is a **modular monolith**. One FastAPI process runs the API, services and leased worker. Day 3 connects internal source analysis, persistent indexing and dense search. Repository chat is restricted to a scoped verification run. Static review runs internally. Specialist review requires an explicitly injected team. Persistent review jobs remain planned. See the [Day 2 record](progress/DAY_02.md).

Why:

- Clean architecture without managing multiple servers, service communication, distributed authentication or extra deployment cost.
- A better fit for a seven-day project. Services can be extracted later if the product grows.

---

## 2. Repository ingestion pipeline

### Milestone 05 implementation boundary

`services/github.py` validates owner/name and builds GET requests against the fixed GitHub API origin. `services/retrieval.py` checks public visibility and canonical identity, resolves the default branch to a commit and root tree SHA, then obtains the recursive tree by immutable SHA. It never follows URLs from responses. The optional language distribution is repository-level metadata. Each selected blob is fetched by object SHA and verified against the Git object digest. A failed download or truncated tree cannot yield a successful partial snapshot. No public submission endpoint or database write is part of this service.

`services/source_policy.py` checks paths, allowed Git modes, directory exclusions and extensions before downloading. Symlinks and submodules are never followed. Count and aggregate limits apply before fetching files. Responses are bounded to 256 KiB of metadata per call, 4 MiB for the tree and the approved source limits. The default operation deadline is 120 seconds, with 12 seconds per request, up to two transient retries and 165 requests including retries. Rate-limit and server delay responses stop retrieval and return timing information to the caller.

The typed result distinguishes the entire tree, candidate files, retained source and exclusions. UTF-8 and UTF-8 with BOM are accepted. Original line endings are retained. Every accepted source records its Git SHA, SHA-256 of retained UTF-8 content, original byte size, line count and screening flag. BOM removal sets the modified flag. Future patch validation must check original bytes and exclude transformed source from direct application. Detected secrets cause whole-file exclusion without retaining snippets. These checks do not guarantee secret-free content.

### Day 2 persistent source worker

`services/admission.py` reserves the workspace and global hourly slots under a transaction advisory lock. A second advisory lock serializes counting live leases and claiming due jobs with FOR UPDATE SKIP LOCKED. A fresh random token fences each claim. `services/worker.py` starts with FastAPI, runs synchronous SQL work in threads, renews every third of the lease during retrieval and stops scheduling on shutdown. After five seconds it cancels remaining network tasks and drains outstanding database calls. An interrupted job remains reclaimable after expiry. Sleeping hosts cannot process work.

`services/ingestion.py` checks workspace, tombstone, job state, token and lease in short transactions around GitHub calls. Persisting the branch, commit and tree before file downloads prevents a retry following a moved branch. One transaction inserts screened text with original blob SHA, stored SHA-256, line count and modification flags, checks ownership again, publishes source coverage and queues indexing under the same job ID. Failed replacements leave the previous ready snapshot active.

Deletion clears access first. Cleanup jobs reuse the durable jobs table. SQL ownership and a tombstone authorize each scoped vector deletion before SQL removal. If either store fails, the tombstone remains and cleanup retries with capped backoff. Repeating a vector deletion is safe. Repository cleanup keeps its polling receipt until workspace deletion. Future checkpoint storage must add a scoped purge before removing SQL ownership. No checkpoint store exists yet.

### Day 2 reliability and Day 3 constraints

An ingest job whose target is missing or ineligible fails with a safe invalid_target reason so it cannot starve later polls. Cleanup processes at most five snapshots per transaction, then requeues the same job if more remain. Tombstones continue blocking reads between batches. Retries remain necessary when either store is unavailable.

Physical source lines use LF, CRLF or CR. A form feed or Unicode separator within a string or comment does not advance the source line number. Keep the stored text, Git blob SHA, content digest and transformation flag together when deriving citations. Existing snapshots are immutable. Re-ingest older snapshots if they contain unusual separators and need corrected counts.

The pinned FastEmbed model and tokenizer each declare 512 positions. Day 3 must count tokens with that tokenizer, including special tokens and any prefixes or context. Avoid silent truncation and retain original file line ranges. Current authorization supports scoped snapshot and vector access. The scoped reader and chunk metadata are available. Indexing candidates stay separate from the active ready snapshot. Never search a source_only snapshot as though it had vectors.

### Planned end-to-end ingestion

1. **Validate the URL.** FastAPI receives the URL and extracts the repository owner and name. Only supported GitHub repository URLs are accepted. Content is never downloaded from arbitrary URLs.
2. **Retrieve repository information.** The GitHub API provides the default branch, commit SHA and directory tree. The tree API exposes file paths, object identifiers, sizes and a truncation indicator, which must be checked before assuming the complete structure was received.
3. **Filter the files.** Not everything is processed. Illustrative decisions:

   | File | Decision | Reason |
   | --- | --- | --- |
   | `app.py`, `train.py`, `predict.py`, `utils/metrics.py` | Include | Application logic |
   | `test_predict.py` | Include | Existing tests |
   | `requirements.txt` | Include | Dependencies |
   | `README.md` | Include | Project documentation |
   | `.env` | Exclude | Potential secrets |
   | `student_data.csv` | Exclude | Dataset, unnecessary for code analysis |
   | `node_modules/` | Exclude | External dependencies |
   | `.pkl` model files | Exclude | Binary model artifacts |

   Secret detection is also applied to otherwise eligible files before they enter the AI pipeline.
4. **Build a repository snapshot.** A snapshot represents the code at a particular commit. Example shape:

   ```json
   {
     "repository_id": "repo_001",
     "name": "student-performance",
     "branch": "main",
     "commit_sha": "<actual-commit-sha>",
     "language": "Python",
     "indexed_files": 8,
     "status": "ready"
   }
   ```

   Counts and SHA are calculated from real repository data, never generated by the LLM.

**Repository service responsibility:** URL validation, GitHub API communication, file filtering, snapshot creation, metadata extraction and error handling.

---

## 3. AST parsing and code-aware chunking

### Day 3 Milestone 01 implementation

Within a short SQL transaction call `services.sources.read_sources(db, workspace_id, repository_id, snapshot_id)` using the server-authenticated workspace. It checks ownership, inactivity, deletion, completed ingestion, coverage and per-file integrity. Reconstructing a removed UTF-8 BOM allows verification against the original Git blob. A foreign scope returns RESOURCE_NOT_FOUND. An incomplete or inconsistent snapshot returns SNAPSHOT_NOT_READY.

Close the transaction before calling `services.chunking.analyze_snapshot(sources)` on the detached records. Run this synchronous CPU work off the event loop. Results contain a deterministic summary, per-file structure, imports and chunks. Import names indicate static references only. The parser uses Python's standard AST without importing modules. It bounds lexical work, tree depth, node and definition counts. Syntax and resource failures retain the text with an explicit fallback reason. An empty file produces zero chunks.

The innermost symbol owns its source. Decorator ranges include the @ line. Blank separators stay with adjacent code. Whole symbols fit up to 512 tokens. Larger regions aim for 440 tokens, preferring statement or physical line boundaries before splitting a single line. Only the synthetic heading may be abbreviated. The offline pinned tokenizer counts the entire `embedding_input` including that heading and special tokens, with padding and truncation disabled. `content` contains only citable source. Reassemble by concatenating in order without inserting separators.

Chunk lines are one-based and inclusive. Offsets are zero-based Unicode character positions in stored text with an exclusive end. Version `source-v1` uses the existing whole-line UUIDv5 identity and adds offsets for partial lines. The Qdrant point ID is the same UUID as the SQL chunk.

### Day 3 Milestone 02 publication and search

`services/semantic.py` reads screened source under a renewed lease. Migration 0003 binds each chunk to its source within the same snapshot. SQL stores offsets, hashes, symbol context and token counts. The snapshot stores structure counts, parse coverage, chunker version and pinned encoder identity. The source remains the only copy of the chunk text in PostgreSQL.

The worker runs analysis and CPU inference in threads with one shared, serialized FastEmbed encoder. Each attempt has a 600-second deadline. Batches of up to 16 are written under the workspace and job locks after checking the lease. The worker reads back IDs, payloads and vectors, then checks the lease again. A rolled-back transaction may leave invisible points. Retries rebuild the same IDs. Exhausted attempts queue durable scoped removal. Only after the complete set of scoped Qdrant IDs matches the expected SQL IDs does one SQL commit set ready and switch the active snapshot.

`semantic.search` accepts a server-authorized scope and a query, returning up to 20 hits with cosine scores. It checks readiness before inference and after filtered vector search. SQL revalidates each source slice and its provenance, including the Git blob reconstructed from stored text and the transformation flag. An optional minimum score can yield no hits. No relevance threshold has been calibrated. There is no public search route.

Splitting code by a fixed character limit can cut a function in half. Python's Abstract Syntax Tree (AST) identifies the real structure, so chunks align with functions and classes.

Each chunk carries source code and metadata:

```json
{
  "chunk_id": "chunk_002",
  "workspace_id": "ws_001",
  "snapshot_id": "snap_001",
  "commit_sha": "<actual-commit-sha>",
  "repository_id": "repo_001",
  "file_path": "train.py",
  "symbol_name": "train_model",
  "symbol_type": "function",
  "start_line": 5,
  "end_line": 8,
  "content": "def train_model(X, y): ..."
}
```

Additional rules:

- Preserve imports, module-level statements and class context.
- Large functions are subdivided without duplicating source.
- Files that fail AST parsing use a safe text-based fallback.

Reason: retrieving an entire meaningful function gives the LLM more useful information than an incomplete fragment.

---

## 4. Embeddings and vector search

An embedding model converts each code chunk into a numerical vector representing aspects of its meaning. Qdrant stores these vectors together with their source-code metadata. The approved local encoder is FastEmbed with BAAI/bge-small-en-v1.5 (384 dimensions). The quantized ONNX revision is pinned in `backend/app/providers/local.py`. Reuse one lazy provider per process. CPU work runs off the event loop under a lock. Document and query tasks use `passage_embed` and `query_embed`. Every output must contain exactly 384 finite numbers. This English model truncates at 512 input tokens. Future chunking must account for tokenizer overhead and preserve line mappings. A model or revision change requires a compatible new index.

### Semantic vs exact-name search

- Semantic search can find `verify_credentials()` for the query "Where is authentication handled?" even without the word "authentication".
- Exact-name matching works better when the user asks about `verify_credentials()` specifically.

The target is **hybrid retrieval** combining both, with a ranking fusion method such as Reciprocal Rank Fusion (RRF), which Qdrant supports.

**Implementation order:** first establish a working dense (semantic) retrieval baseline, then add lexical retrieval and measure whether it improves results.

---

## 5. RAG pipeline

### Day 3 Milestone 03 implementation

Migration 0004 attaches conversations to immutable snapshots and messages to conversations. The same workspace lock protects admission, idempotency, rate checks and turn ordering. Chat jobs hold only a message reference as input. An expired running chat fails closed to avoid replaying a potentially charged request. Tombstones block access and cleanup removes messages before conversations and snapshots.

The worker retrieves five candidates with a provisional cosine floor (`CHAT_MIN_SCORE=0.60`). It packs distinct IDs, preferring complete chunks and contiguous neighboring lines around question terms for large chunks. Up to six prior messages use remaining space. The Groq adapter conservatively counts UTF-8 bytes against the slot after system instructions, schema, framing and output allowance. Source and question are untrusted JSON data. No tools are supplied.

The server checks the lease, scope, source hashes and offsets before disclosure and again at publication. Groq supplies text and integer evidence IDs. An unknown ID invalidates the whole answer. Citations use SQL metadata and the exact excerpt bounds. Empty evidence skips generation. An abstention or malformed structured reply yields insufficient evidence. Provider failures terminate the job with a safe error. Mechanical checks cannot establish factual entailment.

The regular application has no chat capability or provider. Only explicit in-process verification injects one for a temporary scope. The public sample smoke limits generation to four questions, zero retries and at most 384 completion tokens per call with existing daily CLI reservations. Public access remains blocked pending deployment controls.

The [Day 3 evaluation](../evaluation/results/README.md) reuses the worker through an in-process API with isolated SQLite, actual FastEmbed, temporary local Qdrant and an in-memory fixture transport. The live option allows only two pinned questions under the same CLI budget. No network service is exposed.

### Stage A — Indexing (on repository submission or re-index)

1. Download and filter repository files.
2. Parse source code and extract symbols.
3. Create code-aware chunks.
4. Generate embeddings.
5. Store vectors and metadata in Qdrant.

### Stage B — Retrieval and generation (on each question)

1. Receive the question.
2. Generate a query embedding.
3. Search Qdrant within the authorized repository snapshot.
4. Retrieve relevant code and surrounding context.
5. Construct a grounded prompt for the LLM.
6. Generate a structured response.
7. Validate source references and return the answer.

### Important distinction

The LLM does not understand the whole repository merely because it is indexed. It understands the context retrieved for a particular task. Repository summaries, import relationships and additional retrieval can broaden that context.

Retrieving about five chunks suits many questions but is **not sufficient for reviewing a whole repository**. The code-review pipeline explicitly analyzes eligible files in bounded batches and reports its actual coverage.

---

## 6. Multi-agent architecture (LangGraph)

### Day 4 Milestone 01 static graph

The internal entry point is `await services.review.run_review(transaction, workspace_id, repository_id, ReviewRequest(snapshot_id=...))`. Supply a server-authenticated workspace. The graph runs off the event loop with tracing disabled, no checkpointer and zero request and token budgets. LangGraph 1.3.4 executes a fixed sequence.

1. Validate ownership, expiry, ready state and the immutable commit.
2. Read screened Python source through the existing snapshot reader. Close the SQL transaction before subprocess work.
3. Run Ruff 0.17.7 and Bandit 1.9.4 serially. Materialize only UTF-8 source copies with generated flat filenames and normalized physical newlines. Never copy repository config. Ruff uses isolated E9, F and B checks without fixes, cache or noqa suppression. Bandit runs with isolated Python, ignores nosec and restricts plugin discovery to its own distribution. The runner passes a minimal environment and never uses a shell.
4. Recheck SQL ownership and source identity. Map valid one-based physical ranges to contiguous stored chunks and their AST symbols. Validate source and chunk hashes, offsets, IDs and commit. Bound evidence excerpts to 1,024 characters. The result retains references and drops the full source context.

Each analyzer has up to 50 files and 512 KiB of source, a 12-second process deadline, a sampled 256 MiB process-tree RSS guard, a 1 MiB JSON limit and 100 diagnostics. A process-local semaphore allows one analyzer at a time. The RSS monitor is a sampling guard, not OS-level containment. Temporary directories are removed on normal and exceptional exit. Empty, unsafe, over-budget and incompatible-encoding sources are reported as skipped. File errors and tool failures produce warnings. Static coverage counts files both tools scanned. A result cap makes the run partial. AI coverage remains zero.

The internal category is the review role (bug, security or quality). UUIDv5 identity uses immutable source, location, tool, rule and message. Tool version and native severity are recorded separately from WAVE severity. Ruff confidence is unknown. Bandit severity and confidence come from its report. Tool-supported findings require investigation. Agent outputs have separate state slots. Milestone 01 used this graph internally.

### Day 4 Milestone 02 specialist graph

Passing a scoped `Specialists` instance to `run_review` extends the compiled graph after static normalization. Selection runs three role-specific semantic queries and prioritizes matching static hints, AST symbols, source patterns and adjacent definitions. It packs at most five whole Python chunks per role. Oversized chunks are omitted. Prompt-local E1, E2 and subsequent IDs map to immutable SQL chunk IDs. The service rehydrates the authorized source before each call and after the join. A revoked scope blocks publication.

Three parallel graph branches share a semaphore (one by default, configurable up to three). Each gets at most one budgeted request. A complete plan reserves up to 4,608 tokens in three 1,536-token slots including schema, system instructions, framing and completion. The revised verification path caps completions at 320 tokens. It shares the CLI daily reservations and disables SDK and policy retries. The ordinary server has no injected team.

Each specialist returns a role-specific array of zero to two named records. Validation checks fields, supplied evidence ID, exact source quote and unsupported location claims. The server assigns the role, finding ID and citation. Observations, potential issues and investigation requests remain unverified until claim adjudication. A failed specialist produces a warning and leaves other valid results available. The graph removes prompt text and raw reply rows before returning. A file receives full AI coverage only when all three roles successfully reviewed all its chunks. Separate chunk counts expose narrower coverage. A partial result can therefore occur even with three successful calls.

The live smoke used the earlier positional response format. It failed validation. Milestone 02B verified named fields with one live request per role on the same synthetic fixture. Safe reason codes distinguish unknown IDs, quote mismatches, unsupported references and schema failures.

### Day 4 Milestone 03 persistent reviews

Migration 0005 pins a review to a job and snapshot and constrains each finding to the same snapshot as its review and source. The workspace lock serializes admission and protects last_review_at across repository deletion. Reviews share the worker lease, heartbeat and concurrency limit with existing AI jobs. A scoped test team can run up to three specialist calls under the existing budgets. The normal server has no team configured. The worker commits each role reservation before generation. After interruption with a reservation, recovery publishes static results with an explicit warning and unknown outcomes to avoid replaying calls.

The final transaction rechecks the lease, owner, commit, chunk hashes, line ranges, excerpts, symbols and quotes. It stores findings and finishes the job atomically. Matching requires a shared source and category, a unique quoted occurrence at the tool line and a matching concern for B307, F401 or F821. Ambiguous matches stay separate. Review-scoped UUIDs use the tool identity when matched. Priority uses severity, then confidence, location and identity. All original assessments survive in provenance. Merged tool-supported findings display the tool title, explanation, impact and recommendation. The ranking severity and confidence remain paired from the highest-priority observation. Tool support applies to the diagnostic and establishes no exploitability. Counts come directly from the consolidated records. Deletion fences active work and removes findings before reviews and sources.

### Specialist roles

Multiple agents do not require multiple models. The same LLM can serve several agents, each with different responsibilities, prompts, tools and context.

| Agent | Input | Expected output |
| --- | --- | --- |
| Bug Agent | Functions, control flow, related code | Potential logical errors |
| Security Agent | Source code, Bandit findings | Potential vulnerabilities |
| Quality Agent | Source code, Ruff findings | Maintainability improvements |
| Testing Agent (optional) | Functions and existing tests | Missing test scenarios |
| Verification node | All agent findings and source files | Filtered, consolidated findings |

(A Fix Agent for patch generation also appears in the proposed project structure.)

Orchestration is **deterministic** initially, not an autonomous supervisor repeatedly deciding what each agent does. This reduces model calls, complexity and unpredictable behavior.

### LangGraph state

State is the shared information carried through the workflow. Illustrative structure:

```python
class ReviewState(TypedDict):
    repository_id: str
    snapshot_id: str
    commit_sha: str
    analysis_scope: list
    static_findings: list
    bug_findings: list
    security_findings: list
    quality_findings: list
    testing_findings: list
    verified_findings: list
    errors: list
    status: str
```

Each node reads relevant state, performs its task and updates state. Parallel nodes update separate fields or use explicit state reducers where necessary.

LangGraph is chosen over independent API calls for dependencies, conditional execution, persistence, retries and human approval. Whether its complexity is justified is itself evaluated (see PRD section 7, approaches B and C).

---

## 7. Finding verification

Before a finding is displayed, WAVE checks:

| Verification | Purpose |
| --- | --- |
| File exists | Prevent invented file names |
| Line range exists | Prevent fabricated references |
| Evidence matches source | Confirm the cited code is real |
| Snapshot matches | Prevent stale findings |
| Duplicate check | Remove repeated findings |
| Static tool agreement | Identify findings supported by rule-based tools |

Evidence verification confirms the source exists. It does **not** prove an AI interpretation is correct. Each finding therefore has one of four statuses:

- **Tool-supported:** a static analysis tool supports the finding.
- **Evidence-supported:** the cited code exists and supports the stated concern.
- **Unverified:** the concern requires further investigation.
- **Rejected:** the evidence is invalid or the finding is unsuitable.

Example finding shape:

```json
{
  "title": "Division by zero",
  "file_path": "utils/metrics.py",
  "start_line": 12,
  "end_line": 12,
  "severity": "medium",
  "evidence": "return total / count",
  "category": "error_handling"
}
```

---

## Day 5 Milestone 01 internal fix generation

The caller supplies authenticated workspace identity, a finding UUID and an explicitly scoped provider. The service resolves a completed or partial review on the active ready snapshot, rehydrates evidence and reconstructs the consolidated record. Only tool_supported and evidence_supported claims qualify. The pinned synthetic smoke uses an independently annotated empty-mean finding and a real B307 observation. It never promotes an unverified specialist response.

Milestone 02B sends the supported concern, exact cited text (excluding its final LF) and at most one preceding line as read-only context. Groq returns a strict single replacement with the local E1 identifier, original and replacement text, explanation, expected change, remediation, assumptions, risks and an explicit abstention flag. Abstention requires empty code fields and a reason.

The server derives all identities, paths and locations. Original text must match exactly once within the authorized range, including checks for overlapping matches. Python difflib constructs a unified diff. In-memory application must reproduce the intended edit byte for byte and satisfy the existing evidence boundary. Only the validated diff enters the approval workflow. One request uses the existing budget and zero retries. Context overflow fails before sending. Revalidation after generation detects deletion or snapshot changes.

The validator accepts one existing screened Python file with unchanged UTF-8 bytes, LF and final newline. It requires exact a/ and b/ headers, positive hunk spans, matching offsets, counts and context. Changes stay within cited lines. Limits are 8 KiB, four hunks and 40 changed lines. No filesystem patch operations occur. AST parsing and isolated before/after Ruff and Bandit checks run on candidate text. Incomplete analysis, newly introduced diagnostics or failure to reduce a targeted static rule prevent a proposal. Rule and message counts cannot establish behavior or safety. The generation service returns a transient result to the leased worker.

## 8. Human-in-the-loop (fix approval)

Migration 0006 links each patch to its job and finding within the same snapshot. PostgresSaver runs its own setup migrations. The worker never retries a potentially charged generation. A valid result starts a LangGraph interrupt with a fingerprint covering the proposal identity, diff digest, original hashes, explanatory details and validation. The session locks the workspace and patch before resuming. Both SQL and checkpoint writes use the same Psycopg transaction. An interruption before commit rolls back both, while a repeated committed decision checks the saved result. Missing or inconsistent checkpoints block export. SQLite tests use an engine-local in-memory saver.

Downloads rehydrate the original screened file, repeat the exact in-memory hunk check and require public upstream identity, default branch and commit to match. Cleanup deletes each thread via the saver before removing patches, findings and source. Normal operation has no fix provider. No code is applied to a repository.

Flow: issue identified → relevant source retrieved → proposed patch validated → **human approval checkpoint** → approve or reject.

- The LangGraph workflow pauses at the checkpoint and saves its state (LangGraph interrupts), then resumes using the thread identifier once a decision arrives.
- A persistent checkpointer is used for hosted deployment so pending approvals survive server restarts.
- No GitHub write permissions in V1. Approved patches are downloadable; users apply them themselves.
- WAVE never modifies the main branch.

---

## Day 5 generated tests and roadmaps

Migration 0007 ties generated tests to source files and roadmaps to reviews within the job snapshot. Both use authenticated workspace ownership, scoped provider injection, the global AI concurrency cap, a single attempt and fenced publication. The worker rechecks inputs before saving. Cleanup removes artifacts before their source files and reviews.

The AST inventory resolves unambiguous synchronous functions and simple methods. Groq's strict case schema requires kind, args_json, result_json and raises. Arguments are JSON array text. Normal and boundary cases require JSON result text and an empty raises string. Exception cases require an empty result string and an approved bare exception name. The server normalizes these fields to the existing stored case format. It rejects duplicate JSON keys, direct target shadowing and ambiguous combinations. Schema and literal failures use fixed diagnostic codes. WAVE renders imports and assertions, parses the output and rechecks the canonical text on read. The model cannot supply executable test scaffolding. Import resolution and behavioral assumptions still require human review. No generated module or target is imported or run.

## 9. Learning intelligence

No separate autonomous agent is used.

1. Verified findings are aggregated with **deterministic Python logic**.
2. Topics are prioritized by finding frequency, severity and verification status.
3. An LLM turns the calculated priorities into readable recommendations. It explains patterns found by the analysis; it does not invent the developer's weaknesses.

Each recommendation contains:

| Field | Example |
| --- | --- |
| Topic | Python exception handling |
| Reason | Eight related findings |
| Supporting issues | WAVE-001, WAVE-004, etc. |
| Concept | Input validation and exceptions |
| Exercise | Safely handle invalid and empty inputs |
| Resource | Relevant Python documentation |
| Learning objective | Write predictable error-handling logic |

Findings represent observed problems in an analyzed codebase. They are not a measure of someone's overall engineering ability.

---

## 10. Development stack and deployment proposals

| Component | Choice and status |
| --- | --- |
| Backend language and API | Python, FastAPI |
| Frontend | Local React + TypeScript SPA using Vite, React Router, TanStack Query and Tailwind. Hosting remains proposed |
| Backend hosting | Render proposed |
| Agent orchestration | LangGraph planned |
| Code parsing | Python AST planned |
| Static analysis | Ruff and Bandit planned |
| Generation LLM | GroqCloud openai/gpt-oss-120b verified with synthetic prompts |
| Embeddings | FastEmbed CPU, BAAI/bge-small-en-v1.5, 384 dimensions |
| Vector database | Persistent Qdrant Local Mode for development, optional Qdrant Cloud for deployment |
| Application database | Neon PostgreSQL |
| Backend testing | Pytest |
| Local development | Python virtual environment. Docker Compose optional for future services. |
| Repository hosting | Local Git checkpoint. GitHub destination pending owner verification. |

Known infrastructure constraints:

- **Render:** free web services can spin down after 15 minutes of inactivity and their local filesystem is ephemeral, so hosted SQLite is not reliable for repository data or approval states.
- **Qdrant Local Mode** uses the official Python client at `WAVE/.qdrant-data` with one shared client per application and one owning process. Persistent storage requires a durable filesystem. Ephemeral hosts can lose runtime files on restart. Qdrant Cloud remains optional because the owner's account requires payment information.
- **Neon:** offers a free managed PostgreSQL tier suitable for structured data and workflow persistence.
- **GroqCloud:** hosted LLM inference with configurable model choices. Account quotas and broader reliability evaluation remain pending.

GroqCloud openai/gpt-oss-120b passed synthetic text and structured generation. The alternative openai/gpt-oss-20b was listed only. Gemini remains an inactive adapter after HTTP 403. Local FastEmbed passed document, query and repeatability checks. No automatic fallback. See [live observations](../README.md#provider-validation-15-december-2026).

Target development cost is ₹0, conditional on staying within free-tier quotas. Application AI defaults to disabled. The offline demo uses local data. A separate optional server-side grant authorizes a workspace for up to one hour. Migration 0008 adds workspaces.live_until and ai_usage. See [access controls](FRONTEND_CONTRACT.md#live-ai-readiness).

---

## 11. Database responsibilities

| PostgreSQL (authoritative structured records) | Qdrant (finding relevant code context) |
| --- | --- |
| Workspace sessions | Code embeddings |
| Repository metadata | Searchable code chunks |
| Repository snapshots | Semantic retrieval |
| Source files | Vector similarity |
| Analysis job status | Repository-scoped vector search |
| Review findings | Hybrid retrieval |
| Patch approval states | Chunk metadata |
| Learning roadmaps | |
| LangGraph checkpoints | |

### Milestone 03 storage boundary

Neon is authoritative. Alembic revision 0001 creates workspaces, repositories, snapshots, source_files and jobs. A composite foreign key binds a snapshot to the repository's workspace. A second prevents a job referencing a snapshot in another workspace. A reverse constraint binds an active snapshot to its own repository. Partial unique indexes enforce one live repository per case-insensitive owner/name in each workspace and one queued or running job per workspace. Revision 0002 adds source provenance, nullable unresolved pins, ingestion states, idempotency keys and hourly admission counters.

The application uses a bounded SQLAlchemy pool through Psycopg. Alembic uses a direct connection. A transaction context commits successful work and rolls back exceptions. SQL checks reject expired workspaces, tombstones and incorrect ownership. Vector metadata carries the model, pinned revision, embedding version and source identifiers. The versioned cosine collection requires 384 dimensions. UUIDv5 point IDs derive from snapshot, path, line range, content hash and chunker version. Search and deletion require workspace, repository, snapshot and model filters. Search rechecks SQL ownership, SHA, source range and deterministic IDs before returning metadata. Cloud mode creates keyword indexes. Local mode filters payloads directly. No document text is stored in vector payloads. The cleanup worker can remove matching vector payloads only after SQL confirms a tombstone.

---

### Milestone 04 session and API boundary

The browser receives 32 random bytes encoded as an opaque URL-safe cookie. Only its SHA-256 digest is stored in `workspaces.session_hash`. The existing `WORKSPACE_SESSION_SECRET` placeholder is unused. Development accepts direct same-origin loopback calls with an HttpOnly, SameSite=Lax cookie. Production requires an authenticated proxy, trusted HTTPS origins and a Secure, host-only cookie. Mutation requests must have exactly one trusted Origin. No client-supplied workspace ID participates in authorization. Session creation and unlock counters are per process. Ingestion admission counters persist in PostgreSQL.

FastAPI opens a transaction per request. The shared workspace dependency locks the workspace row, rejects revocation and checks both the expiry timestamp and 24 hours since last activity. Successful requests renew both cookie and SQL expiry. Failed resource lookups roll back activity. Deletion or presentation of an expired token marks the workspace deleted, clears live access, fails active jobs, removes lease ownership and inserts a queued cleanup job. The first expired request gets 401 SESSION_EXPIRED. A revoked token gets 401 SESSION_REQUIRED. Each poll discovers up to ten idle workspaces even if credentials never return. Queued cleanup does not imply physical data removal.

Internal job admission uses a workspace row lock and the partial unique index. A transition locks the workspace then the job, checks expected status and verifies a current unexpired lease for leaving running. The initial lease is one minute. Source submission is development-only. AI work remains disabled. Job polling exposes status and recorded progress, omitting input and lease fields.

## 12. Proposed project structure

This is a target structure. Modules are created incrementally as functionality is implemented; empty placeholder files are not generated just to match the tree.

```
WAVE/
├── AGENTS.md
├── README.md
├── .gitignore
├── .env.example
├── docker-compose.yml
├── docs/
│   ├── PRD.md
│   ├── ARCHITECTURE.md
│   ├── API_CONTRACT.md
│   └── EVALUATION.md
├── backend/
│   ├── Dockerfile
│   ├── pyproject.toml
│   ├── app/
│   │   ├── main.py
│   │   ├── core/        (config, security, logging)
│   │   ├── api/         (repositories, chat, reviews, fixes, tests, learning)
│   │   ├── services/    (github, repository, parser, embedding, retrieval,
│   │   │                 static_analysis, verification)
│   │   ├── agents/      (bug, security, quality, testing, fix)
│   │   ├── workflows/   (review_graph, fix_graph, state)
│   │   ├── prompts/
│   │   ├── schemas/
│   │   ├── models/
│   │   ├── providers/
│   │   └── database/
│   └── tests/
├── frontend/
│   ├── src/ (components, pages, services, hooks, App.jsx)
│   └── package.json
└── evaluation/
    ├── fixtures/
    ├── ground_truth.json
    ├── evaluate_retrieval.py
    ├── evaluate_review.py
    └── results/
```

---

## 13. Pending design work

- See `API_CONTRACT.md` for request/response contracts, database schemas and job execution.
- Hosted memory, CPU, model cache availability, Groq quotas and infrastructure tests remain pending.

## 14. v1.2 implementation decisions

- PostgreSQL stores durable job records and a bounded in-process worker claims jobs using transactional locking and renewable leases. On restart, expired leases are recovered with bounded attempts. No Redis or Celery in V1. A sleeping free host does not guarantee unattended job completion; resume on wake and expose status.
- Use a same-origin frontend API proxy for secure HttpOnly session cookies, verify Origin on mutations, and protect the backend with a server-side proxy credential. Validate this arrangement on deployment; no credential in frontend JavaScript.
- Fetch blobs from the resolved immutable commit/tree via fixed GitHub API endpoints. Reject redirects outside the allowlist, symlinks, submodules, oversized responses and truncated trees unless coverage is explicitly reduced. Never clone or execute downloaded code.
- Analyze only sanitized source; skip files containing detected secrets. Do not claim secret detection is exhaustive. Use controlled Ruff and Bandit configurations and resource limits.
- PostgreSQL is authoritative for chunk text and ownership. Qdrant stores vectors and scoped identifiers; hydrate results from PostgreSQL and recheck authorization. Use an embedding-versioned collection and never mix incompatible vector dimensions.
- A snapshot is ready only after required indexing writes succeed. Deterministic chunk IDs allow idempotent retries. Deletion uses a tombstone plus retryable cleanup of vectors, source records and checkpoint state.
- Check patch applicability to the immutable snapshot in an isolated scratch directory; reject traversal, symlinks, binary changes and edits outside indexed files. Approval binds the patch digest and snapshot; it authorizes export only.
- Verification distinguishes exact source matching, rule support and semantic plausibility; none proves a bug.
- See API_CONTRACT.md for job and resource state machines.
- Day 6 packaging uses one private FastAPI instance and a same-origin Caddy HTTPS gateway for static assets and proxy authentication. Production ingestion requires an active grant before queueing and before GitHub retrieval. A single persistent local vector directory and shared daily slot ledger must follow the deployment. See [deployment constraints and verification](PREDEPLOYMENT.md).
