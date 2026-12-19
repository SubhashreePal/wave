# WAVE

**Understand your code. Become a better engineer.**

WAVE is an engineering workspace for public Python repositories. Ask a question about a specific commit, inspect a review finding, and decide whether to export a proposed change. Each step leads back to the code that informed it.

[![Live Website](https://img.shields.io/badge/Live_Website-FF6200?style=for-the-badge&logo=vercel&logoColor=white)](https://wave-engineering-demo.vercel.app/)
[![Interactive Demo](https://img.shields.io/badge/Interactive_Demo-141414?style=for-the-badge&logo=github&logoColor=white)](https://wave-engineering-demo.vercel.app/demo)

Explore all six WAVE modules with interactive sample data.
No installation, registration or API keys required.

[Local installation](#local-installation) · [Architecture](#architecture) · [Evaluation](#evaluation) · [API reference](docs/FRONTEND_CONTRACT.md)

![WAVE landing page with the interactive demo and workspace entry points](docs/images/home.png)

## Why WAVE?

A new contributor often needs to answer three questions before changing unfamiliar code. Where does this behavior come from? What could go wrong? How can I check my understanding?

WAVE keeps those questions tied to one immutable repository snapshot. For example, when asked what shipping costs **at** the free-delivery threshold, WAVE retrieved the implementation and cited the exact lines that determine whether equality counts.

![A saved WAVE answer explaining the shipping threshold and citing shop.py lines 24–29](docs/images/answer.png)

## Six ways to work with a repository

| Feature | What you can do |
| --- | --- |
| Repository intelligence | Import a public GitHub repository, explore its file tree and Python symbols, and check which files were indexed. |
| Repository chat | Ask questions grounded in the selected snapshot. Inspect file and line citations or see when evidence is insufficient. |
| Multi-agent review | Inspect Ruff and Bandit diagnostics alongside optional bug, security and quality specialists. See which files and agents were covered. |
| Fixes and approval | Preview a validated single-file diff, review risks and assumptions, then approve the exact patch digest or reject it. Export rechecks the upstream commit. |
| Pytest generation | Select a function or method and download a syntax-checked test file. Review assumptions before running it in your own trusted environment. |
| Learning roadmaps | Trace a recommended topic and practice exercise to supported findings, with priority scores calculated from severity and frequency. |

<details>
<summary>See the indexed repository and symbol inventory</summary>

![WAVE showing a ready snapshot, eight Python functions and a completed learning job](docs/images/workspace.png)

The workspace and answer screenshots show saved results from a small, unpublished acceptance fixture. Its source was supplied through the local evaluation adapter. The running application used PostgreSQL, FastEmbed and Qdrant. The landing page identifies its example data separately.

</details>

## Architecture

```mermaid
flowchart TD
    UI["React workspace"] -->|Cookie and same-origin API| API["FastAPI"]
    API -->|Authorize and enqueue| DB[("PostgreSQL")]
    DB <-->|Jobs, leases and artifacts| Worker["Background worker"]
    Worker -->|Read pinned public files| GH["GitHub REST API"]
    Worker --> Parse["Screening, Python AST and chunking"]
    Parse --> Embed["FastEmbed on CPU"]
    Embed --> Q[("Qdrant Local")]
    Worker --> Retrieve["Scoped retrieval"]
    Retrieve --> Q
    Retrieve -->|Recheck ownership and source| DB
    Worker --> Graph["LangGraph review and approval"]
    Graph --> Static["Ruff and Bandit"]
    Graph --> Gate["AI authorization and usage limits"]
    Retrieve --> Gate
    Gate --> Groq["Groq GPT-OSS 120B"]
    Groq --> Validate["Schema and evidence checks"]
    Validate --> DB
```

**Retrieval-augmented generation (RAG).** WAVE splits screened source around Python definitions, preserving paths, line ranges and commit identity. The tokenizer checks the complete embedding input against the 512-token limit. FastEmbed turns documents and queries into 384-dimensional vectors. Qdrant ranks candidates by cosine similarity within the selected workspace and snapshot. WAVE reloads the matching source from PostgreSQL, checks provenance and maps the model's evidence IDs to citations. Insufficient evidence can trigger abstention.

**Review and approval.** LangGraph coordinates static checks and bounded specialist passes. WAVE checks supporting excerpts, consolidates overlapping observations and reports partial coverage. For a proposed fix, the model suggests an exact replacement. Python constructs the diff and checks it against the original source. A persistent checkpoint records the human decision. Approval permits download only. WAVE never pushes changes to analyzed repositories.

| Layer | Technology |
| --- | --- |
| Frontend | React, TypeScript, Vite, Tailwind CSS, React Router, TanStack Query, Lucide, Motion |
| API and jobs | FastAPI, Pydantic, SQLAlchemy, Psycopg, Alembic, PostgreSQL |
| Code intelligence | Python AST, Ruff, Bandit, LangGraph |
| Retrieval and generation | FastEmbed with BAAI/bge-small-en-v1.5, Qdrant Local, Groq with openai/gpt-oss-120b |
| Verification | Pytest, Playwright, Microsoft Edge |

## Local installation

These commands use PowerShell on Windows with Git, Python 3.14, Node.js 24 and npm 11. Use a dedicated empty PostgreSQL database for the full workspace. The development setup was tested with Neon over TLS.

### 1. Try the interface

```powershell
git clone https://github.com/SubhashreePal/wave.git
Set-Location wave
Set-Location frontend
npm.cmd ci
npm.cmd run dev
```

Open [Explore Demo](http://127.0.0.1:5173/demo) for a labeled sample experience without a database or AI key. Leave Vite running.

### 2. Configure the backend

In a second PowerShell window at the cloned repository root, create the virtual environment and local configuration.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Edit the ignored root `.env`. Never put credentials in the frontend or in a `VITE_` variable.

| Setting | Local configuration |
| --- | --- |
| `DATABASE_URL` | PostgreSQL connection URL. For Neon use the pooled endpoint with TLS. |
| `DATABASE_DIRECT_URL` | Direct URL for migrations on the same database. Optional when the direct Neon hostname can be derived. |
| `CORS_ALLOWED_ORIGINS` | Set to `["http://127.0.0.1:5173"]` and use that hostname consistently. |
| `QDRANT_MODE`, `QDRANT_LOCAL_PATH` | Keep `local` and `.qdrant-data`. The directory needs persistent storage and one backend owner. |
| `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `EMBEDDING_DIMENSION` | Keep `fastembed`, `BAAI/bge-small-en-v1.5` and `384`. Local inference needs no API key. |
| `GITHUB_TOKEN` | Optional public read-only access. Anonymous GitHub requests have stricter limits. |
| `LIVE_AI_ENABLED` | Keep `false` for indexing, browsing and static review. |

### 3. Initialize storage and start WAVE

Run the following before starting the backend. The embedding setup downloads a pinned model on first use.

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini check
.\.venv\Scripts\python.exe -m backend.app.embedding_smoke --download
.\.venv\Scripts\python.exe -m backend.app.database.storage
.\.venv\Scripts\python.exe -m backend.app.main
```

Open [the workspace](http://127.0.0.1:5173/app) and check **Session → Check services**. The [health endpoint](http://127.0.0.1:8000/health) checks the process. [Readiness](http://127.0.0.1:8000/ready) checks PostgreSQL and Qdrant. Import a small public Python repository using its root GitHub URL, wait for **Ready**, then open **Review**.

### Optional controlled AI access

For authorized local use, set `LLM_API_KEY` and a private random `DEMO_ACCESS_CODE` of 16–256 characters in the root environment file. Keep the approved provider and model from [.env.example](.env.example). Verify the provider allowance before enabling any requests. The following example shows the application's local ceilings. Use lower limits if the account requires them.

```dotenv
LLM_MAX_CONTEXT_TOKENS=1536
LLM_MAX_OUTPUT_TOKENS=384
LLM_DAILY_REQUEST_LIMIT=6
LLM_DAILY_TOKEN_LIMIT=9216
WORKSPACE_DAILY_REQUEST_LIMIT=3
WORKSPACE_DAILY_TOKEN_LIMIT=4608
```

Stop the backend, then start a temporary session from the root.

```powershell
$env:LIVE_AI_ENABLED='true'
try { .\.venv\Scripts\python.exe -m backend.app.main }
finally { Remove-Item Env:LIVE_AI_ENABLED -ErrorAction SilentlyContinue }
```

Refresh the workspace and select **Unlock AI**. Grants last up to one hour. A specialist review can use three requests. The shared checkout ledger and PostgreSQL quotas limit usage by UTC day. Provider limits may apply sooner. Creating an empty `.ai-disabled` file in the project root blocks new AI calls.

## Evaluation

| Check | Observation |
| --- | --- |
| [Preliminary retrieval study](docs/progress/DAY_03.md) | Across two small fixtures, all 20 positive queries had a relevant result in the top five. MRR@5 was 0.9375. Four of six negative queries still returned candidates at the configured threshold. |
| [Specialist review](docs/progress/DAY_04.md) | Three live specialists each identified their assigned synthetic concern. Each saw two of six chunks. Matching an expected concern does not establish exploitability or full coverage. |
| [Acceptance workspace](docs/PREDEPLOYMENT.md) | The local fixture produced 10 chunks. Static checks found the undefined name among four expected concerns and raised no alarms on four controls. |
| Live generation | A cited answer correctly explained the shipping threshold. Three generated parser cases passed syntax checks and downloaded unchanged. The stored roadmap linked the undefined-name lesson to Ruff F821. |

These small, project-owned samples demonstrate individual workflows. They do not estimate accuracy on arbitrary repositories. The retrieval annotations await independent review. The full six-module browser integration used simulated GitHub and Groq responses. Live results above came from separate controlled checks.

### Run the regression checks

The V1 release check passed 347 backend tests and nine Edge browser tests. The browser regressions intercept API traffic. The saved roadmap and its supporting review were also reopened through the production frontend build against Neon with live AI disabled.

Run from the repository root with the cached model available and Microsoft Edge installed. The regular test suites use controlled fixtures and make no live AI requests.

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests -q
.\.venv\Scripts\python.exe -m pip check
Set-Location frontend
npm.cmd run lint
npm.cmd run build
npm.cmd test
```

## Safety and limitations

- V1 supports public Python repositories. Default limits are 150 eligible files, 100 KiB per file and 2 MiB total eligible source.
- Anonymous workspaces expire after 24 hours of inactivity. Keep the same browser profile and hostname. Some artifact shortcuts are scoped to the current tab.
- WAVE screens source before storage and indexing. Detection can miss secrets. With AI enabled, selected excerpts can leave the machine for Groq. Only analyze code you are authorized to share.
- WAVE never executes downloaded repository code, generated patches or generated tests. Syntax checks cannot prove correctness. One generated assumption overstated Python's decimal string conversion limits.
- Patch downloads require fresh upstream verification. A local evaluation fixture without a public upstream cannot satisfy that gate.
- Local vectors and usage records require durable storage. Hosting and production restart behavior remain unverified.

## Future improvements

Evaluate retrieval against independently reviewed repositories, improve abstention on unrelated questions, and make past artifacts easier to reopen across browser tabs. Validate storage recovery and memory requirements under realistic load before deployment.

[Product requirements](docs/PRD.md) · [System design](docs/ARCHITECTURE.md) · [Evaluation protocol](docs/EVALUATION.md) · [API contract](docs/API_CONTRACT.md)

**Author** · [Subhashree Pal](https://github.com/SubhashreePal)
