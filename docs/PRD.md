# WAVE — Product Requirements Document

**AI Software Engineering & Developer Intelligence**

| Field | Value |
| --- | --- |
| Version | 1.2 — MVP (supersedes v1.1) |
| Product owner | Subhashree Pal |
| Deadline | 20 December 2026 |
| Development partner | Codex |
| Architecture | Modular monolith |
| Status | Day 2 source ingestion verified. Remaining MVP features are requirements. |

---

## 1. Product definition

WAVE is a repository-aware AI software engineering assistant that helps developers understand, analyze and improve their code while generating personalized learning recommendations from identified engineering problems.

WAVE should not just write better code. It should help create better developers.

### 1.1 The problem

A developer has a GitHub repository with many files and thousands of lines of code, and faces these problems:

- They cannot easily understand the relationships between every file.
- They may introduce bugs without realizing their impact on other modules.
- They may not know which parts of their code need improvement.
- Writing comprehensive test cases takes time.
- AI-generated fixes may introduce additional bugs.
- They receive solutions from AI but do not necessarily learn from their mistakes.

### 1.2 Target users

Engineering students, junior developers and open-source contributors are the primary users. Enterprise teams are outside the initial MVP scope.

### 1.3 Differentiation

Repository analysis and code review alone are not unique selling points (GitHub Copilot, Cursor, CodeRabbit and OpenAI Codex already offer related capabilities). WAVE's proposed differentiation is the combination of four steps:

1. **Understand** — build contextual knowledge of a repository.
2. **Investigate** — identify bugs with supporting code evidence.
3. **Improve** — generate fixes with human approval.
4. **Learn** — turn coding mistakes into personalized learning paths.

This is a proposed differentiation, not a claim that nobody else has implemented these features.

### 1.4 Product principles

- Evidence before assumptions.
- Understand before modifying.
- Human approval before changes.
- Learn from identified mistakes.
- Measure performance instead of making unsupported claims.
- Never execute untrusted code on the application server.

---

## 2. Finalized MVP scope

| Module | Minimum V1 requirement | Advanced functionality (excluded from the seven-day commitment) |
| --- | --- | --- |
| Repository Intelligence | Public Python repository indexing | Multi-language analysis |
| Repository Chat | RAG with file and line citations | Advanced dependency graph reasoning |
| Code Review | Bug, security and quality analysis; optional testing specialist | Autonomous investigation |
| Fix Generation | Proposed diff, approval and export | Automatic GitHub pull requests |
| Test Generation | Pytest generation and download | Automated sandbox execution |
| Learning Intelligence | Finding-based learning roadmap | Long-term adaptive skill tracking |
| Workspace | Functional integrated dashboard | Team collaboration |

### 2.1 Out of scope for V1

- Private repository access (GitHub OAuth)
- Automatic GitHub pull requests
- Multiple programming languages
- Arbitrary code execution
- IDE extension
- Team collaboration
- Training an AI model (V1 is applied AI engineering on top of existing models)

### 2.2 If the schedule slips

Test generation and visual polish are simplified first. At least a basic finding-based learning roadmap is retained, because it is central to WAVE's identity.

---

## 3. Functional requirements

| ID | Requirement | Release acceptance criteria |
| --- | --- | --- |
| FR-01 | Repository ingestion | A valid GitHub URL produces an indexed repository snapshot |
| FR-02 | Repository understanding | File tree, language statistics, symbols and architecture summary |
| FR-03 | Contextual chat | Answers include verifiable file and line references |
| FR-04 | Multi-agent review | Structured findings with evidence, severity and category |
| FR-05 | Finding verification | Invalid references and duplicate findings are filtered |
| FR-06 | Fix generation | A proposed patch is checked against the indexed commit |
| FR-07 | Human approval | Explicit approval is required before patch export |
| FR-08 | Test generation | Downloadable, syntactically valid Python tests |
| FR-09 | Learning intelligence | Recommendations reference evidence-supported findings |
| FR-10 | Workspace isolation | Users cannot access other sessions' stored results |
| FR-11 | Repository management | Users can delete or re-index repositories |
| FR-12 | Job management | Users can see processing, completion and failure states |
| FR-13 | Usage management | Requests are bounded by repository, token and rate limits |

---

## 4. Repository lifecycle (target behavior)

A repository is not a permanent, unchanging entity. When new code is pushed to GitHub, a previously indexed version can become outdated.

- Outdated status is detected when WAVE checks GitHub for a newer commit.
- Re-indexing creates a new snapshot.
- Every chat response, review, finding and patch must be associated with a particular repository snapshot and commit SHA.

This prevents WAVE from suggesting modifications for an older version of a file without warning the user.

---

## 5. Failure and recovery requirements

| Situation | WAVE's behavior |
| --- | --- |
| Invalid GitHub URL | Reject with a clear validation message |
| Private repository | Explain that private repositories are unsupported |
| Repository exceeds limits | Reject or clearly report reduced indexing coverage |
| Unsupported language | Explain analysis limitations |
| Embedding failure | Mark indexing incomplete and allow retry |
| LLM returns invalid output | Validate, retry and report failure if unresolved |
| Individual agent fails | Return available results with a partial-review warning |
| API quota exhausted | Pause new AI requests and explain the limitation |
| Patch does not apply | Mark the patch invalid |
| Insufficient retrieval evidence | State that the answer cannot be established |
| Repository deleted | Remove associated source data, vectors and results |

No fabricated results, fake progress indicators or silent failures are permitted.

---

## 6. Security and privacy requirements

- WAVE V1 uses **read-only GitHub access**.
- Users receive **isolated anonymous workspaces** using secure session credentials, avoiding GitHub OAuth complexity in the first week.
- Every downloaded file is treated as **untrusted input**, even from public repositories.
- The system must never run repository scripts, install their dependencies, follow instructions embedded in source files, or expose backend credentials.
- Static analysis uses controlled tool configurations, not repository-supplied execution settings.
- Secret detection is applied to otherwise eligible files before they enter the AI pipeline.
- No GitHub write permissions are granted in V1. Approved patches are downloadable and users apply them themselves.
- All secret keys remain on the backend.

Proposed defaults:

- 24-hour inactivity expiration for anonymous workspaces
- Explicit repository deletion
- Bounded file downloads
- Server-side validation of every workspace request

Before external users can trigger AI calls, repository size limits, rate limits, request timeouts and API spending controls are required (see FR-13). Automatic paid upgrades are not enabled.

---

## 7. Evaluation requirements

Three approaches are evaluated on the same benchmark repositories:

| | Approach | Description |
| --- | --- | --- |
| A | Static analysis only | Ruff and Bandit without LLM reasoning |
| B | Single-agent AI review | One LLM using repository context and the same available static findings |
| C | WAVE multi-agent review | Specialized agents, retrieval, static analysis and evidence verification |

Metrics: precision, recall, citation correctness, patch applicability, latency and model token consumption.

Rules:

- Use comparable inputs and model settings.
- Report differences in token budgets rather than pretending all three approaches have identical computational costs.
- If the multi-agent approach performs worse, report that result and investigate why.
- Publish actual results, including WAVE's mistakes, in the README.

The initial benchmark is a small repository with deliberately introduced bugs, security issues and missing test cases, with correct answers known beforehand.

Initial engineering targets (these are targets, **not achieved results**):

| Metric | Proposed target |
| --- | --- |
| Retrieval Recall@5 | At least 80% |
| Bug detection recall | At least 80% |
| Finding precision | At least 75% |
| Source citation correctness | At least 90% |
| Unauthorized code modifications | Zero |
| Patch applicability | At least 80% |
| End-to-end demo workflow | Successfully completed |

Definitions:

- Recall = real bugs found / real bugs present.
- Precision = real bugs among reported findings / reported findings.

The detailed evaluation specification (`EVALUATION.md`) is still to be written.

---

## 8. Definition of a successful MVP

WAVE is ready for release when a user can:

1. Index a supported repository.
2. Ask grounded questions.
3. Obtain an evidence-supported review.
4. Generate and approve a patch.
5. Receive learning recommendations based on the findings.
6. Generate and download basic Pytest tests, unless explicitly deferred and disclosed as an incomplete MVP requirement.

The project must also have reproducible installation instructions, documented evaluation results and a working demonstration.

Deployment is a required goal, but its availability depends on the infrastructure and AI quotas actually obtained.

---

## 9. Day 2 decisions and open items

- Day 2 provider choices and [smoke results](../README.md#provider-validation-15-december-2026) are recorded separately. Groq generation passed. Milestone 02B replaced the blocked Gemini default with local FastEmbed BAAI/bge-small-en-v1.5. Offline document and query inference passed at 384 dimensions. Hosting suitability and account quotas remain unresolved.
- Milestone 03 approves Neon PostgreSQL and persistent Qdrant Local Mode for development. Qdrant Cloud requires payment information on the owner's account and remains a future deployment option. Local storage requires a persistent filesystem. Ephemeral hosts can lose vectors on restart. No billing activation is approved.
- The five foundation tables and storage readiness from `API_CONTRACT.md` were verified on Day 2. Milestone 04 adds anonymous sessions, scoped repository and snapshot metadata reads, job polling and transactional job services. Milestone 05 verified read-only in-memory retrieval of an immutable public GitHub snapshot. Milestone 06 verified authenticated submission, durable background ingestion, immutable screened source snapshots, re-ingestion and physical cleanup. In development a successful source snapshot becomes active with status `ingested`. Full FR-01 semantic indexing and upstream freshness checks remain pending.
- Migration 0002 brings the application to seven tables. [Day 2 QA](progress/DAY_02.md) verified the local HTTP workflow and queued-job recovery. [Evaluation](EVALUATION.md) defines the planned benchmark. Follow [development instructions](../AGENTS.md) for approval gates.

---

## 10. Changes from the previous PRD

| Missing or unclear requirement | Improvement made in v1.1 |
| --- | --- |
| Too many essential features | Separated minimum release requirements from stretch goals |
| Repository changes after indexing | Track commit SHA and support re-indexing |
| AI understanding entire repositories | Retrieval scope and analysis coverage defined explicitly |
| User authentication | Isolated anonymous workspace sessions for V1 |
| AI agent accuracy | Deterministic evidence validation added |
| Patch approval | Approval states and safe patch export defined |
| API failures | Timeouts, retries and partial-result handling added |
| Free API quota exhaustion | Usage limits and graceful degradation |
| Data retention | Repository deletion and session expiration defined |
| Evaluation reliability | Agentic review compared against a single-LLM baseline |
| Learning intelligence | Recommendations based on evidence-supported findings |
| Deployment feasibility | Infrastructure validated early instead of on Day 7 |

## 11. v1.2 implementation amendments

- Live AI operations require a server-validated demo access credential in addition to an isolated workspace session. Public sample results are labeled as precomputed.
- Starting configurable limits: 150 eligible files, 100 KiB per file, 2 MiB total source, 1 active job per workspace, 2 global AI jobs, 5 chat requests per minute per workspace, 1 full review per workspace per hour, 2 retries for transient upstream errors. Enforce global daily provider-specific request/token budgets; live AI stays disabled until budgets are configured. Day 2 tested ingestion limits and admission. AI quotas and hosted capacity remain unverified.
- Indexing and review use persistent job records; interrupted jobs are recoverable or visibly failed. Partial reviews report coverage, failed agents and skipped files.
- Snapshot-scoped ownership checks apply to every read and write. Re-indexing never silently changes the snapshot referenced by existing findings. Stale patches cannot be exported as current patches.
- Deletion immediately hides data and triggers retryable removal from source storage, vector storage and checkpoints. Expiry triggers the same cleanup.
- Source evidence matching does not establish semantic correctness. Findings are candidates, not guaranteed defects. Learning uses tool-supported and evidence-supported findings with uncertainty disclosed.
- Use one development fixture and one held-out fixture; record ground truth before evaluation. Compare approaches on common categories and report testing findings separately if not supported by all approaches.
- No automatic provider upgrades; ₹0 is a target, not a verified cost. See API_CONTRACT.md for interface and lifecycle details.
