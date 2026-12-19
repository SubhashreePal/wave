# Day 6 engineering and acceptance guide

## Milestone 05 acceptance update

On 19 December 2026, Edge submitted the private shop fixture through local evaluation transport. The real worker indexed 10 chunks. Ruff found F821 on line 9. Bandit reported no issues. Four expected concerns were recorded separately before analysis. The configured Groq model returned three parser cases (599 tokens, 1223 ms) and a grounded shipping answer (407 tokens, 720 ms). The syntax-validated test download matched the persisted code and was never run. The decimal parsing assumption overstated the supported input length. Local Python limits decimal conversion to 4300 digits. GitHub permalinks and freshness checks cannot work for this unpublished fixture.

The live learning request used 376 tokens. A subsequent client timeout interrupted inspection. PostgreSQL retained a completed job and one generated topic. A fresh browser session using the saved workspace cookie retrieved the roadmap with AI disabled and followed the evidence back to Ruff F821. The topic scored two points for a single medium-severity finding. Coverage remained partial because the review was static only.

## Milestone 04 requirements audit (historical)

| PRD | Implemented path | Verification boundary |
| --- | --- | --- |
| FR-01, FR-02, FR-11 | Read-only pinned ingestion, screened file tree, language and symbol counts, folder/import summary, indexed names, reindex and deletion | Earlier real pypa/sampleproject import retained seven files and indexed 16 chunks. This run used fixture transport and real local embeddings. Folder and import facts describe structure only. Reindex resolves the branch again. There is no continuous upstream polling. |
| FR-03 | Scoped retrieval and verified citations or abstention | Edge rendered a pinned citation with a simulated answer. A fresh live UI answer is pending. |
| FR-04, FR-05 | Static tools and three optional specialists, evidence checks, consolidation and partial coverage | Three fixture findings in a partial report. Earlier live checks were synthetic. This is not an accuracy benchmark. |
| FR-06, FR-07 | Exact replacements, validated diff, digest approval and freshness-gated download | Edge approved and downloaded with simulated generation and upstream freshness. No automatic application. |
| FR-08 | Snapshot symbol suggestions, target validation, deterministic rendering, syntax validation and download | Simulated response passed. Live generation is pending. Generated tests remain unexecuted. |
| FR-09 | Deterministic evidence scoring, linked lessons and empty state | Simulated lesson traced to its review. Earlier synthetic live learning passed. |
| FR-10, FR-12, FR-13 | Cookie sessions, scoped jobs and artifacts, leases, progress polling, UTC allowances and rate limits | Two Edge contexts, foreign access denial, restored grant, reservation race, exhausted controls and scoped cleanup. |

Final local checks passed on revision 0008 with 346 backend tests, nine browser tests, TypeScript, Vite build, frontend lint, focused Ruff, pip check, Alembic current/check and Git whitespace checks. The protected-file scan found no real configured secret in the checked files or built assets. Docker Desktop's Linux engine was unavailable.

The integration used a temporary Neon schema and temporary local vectors. It recorded seven simulated responses and 700 synthetic tokens. It removed the schema. A separate temporary process accepted the owner-configured code after supplying the two missing workspace limits, rejected a wrong code, restored the grant, reported zero slots and revoked its disposable session. No production credentials entered the frontend build.

SQL persists results. The browser retains job and generated-artifact IDs in this tab's session storage. Keep this tab open for those shortcuts. The API has no general list for past test, conversation, roadmap or patch IDs. The indexed name preview is limited to 200 distinct entries, and suggestions do not imply test eligibility.

## Local startup

Follow the [local installation guide](../README.md#local-installation). Use the same hostname and browser profile throughout. Never start a second backend on the same vector directory. Stop the foreground process with Ctrl+C after jobs finish.

## Acceptance checklist

- [ ] Confirm Session → Check services, reload and verify the same workspace. Check that /demo stays separate.
- [ ] Select a ready snapshot or import a small public Python repository with permission. Check commit, paths, language counts, symbols and progress. Use fewer than 151 eligible files and at most 2 MiB total. Check a failed snapshot gives an actionable reason.
- [ ] For a separately authorized Pytest verification, check the daily allowance first. For the dedicated synthetic check, stop the backend first and run `.\.venv\Scripts\python.exe -m evaluation.artifact_smoke --neon --live-tests` from the root with live mode off. This consumes one request. Restart the controlled backend for Chat. Reserve manual Tests UI generation for separate authorization. Choose an eligible simple synchronous function by path and name, inspect assumptions and download without executing.
- [ ] Use Chat on a ready snapshot. Ask a specific source question and check pinned paths and line ranges. One request.
- [ ] Run static Review with AI off. Schedule specialist review separately with three available slots. Inspect severity, evidence and incomplete coverage. Reviews are limited to one per workspace per rolling hour.
- [ ] With separately authorized budget, propose a fix from an eligible finding. Check the exact diff, approve only after inspection and download only if current. Reject a separate proposal. Never automatically apply it.
- [ ] Open Learning from a review. Verify supporting finding IDs or a genuine empty result. Check foreign access from another profile and delete only disposable data.

## Production packaging and limits

The Compose configuration uses Caddy for TLS, same-origin routing, proxy credentials and SPA fallback. FastAPI is private. A single worker process owns Qdrant. No production rollout has been performed. Docker Compose configuration was validated without secrets. Image builds, TLS, proxy behavior, restart persistence and hosted load remain gates.

For a later approved staging check on a Docker Linux engine, use an isolated matching PostgreSQL database and vector volume. Copy production.env.example once to ignored .env.production. Supply TLS database URLs, an independent random hex PROXY_SECRET of at least 32 random bytes and an exact PUBLIC_ORIGIN with no trailing slash. Place a trusted matching fullchain.pem and privkey.pem in ignored secrets/tls. Default binding is loopback HTTPS on 8443. Never expose port 8000. Keep AI off until access and provider controls are approved. Production imports require the grant even when Groq capacity is exhausted. Keep the same usage volume for the lifetime of the provider allocation. Never use a fresh volume to obtain additional allowance.

```powershell
docker compose --env-file .env.production config --quiet
docker compose --env-file .env.production build
docker compose --env-file .env.production run --rm api python -m alembic -c backend/alembic.ini upgrade head
docker compose --env-file .env.production run --rm api python -m alembic -c backend/alembic.ini check
docker compose --env-file .env.production run --rm api python -m backend.app.database.storage
docker compose --env-file .env.production up -d
Invoke-RestMethod https://localhost:8443/ready
```

The build requires package registries and the pinned FastEmbed model. The API runs non-root and loads the model offline. Perform migration and collection setup with the API stopped. Back up the SQL database, vector and usage volumes together. Never attach fresh vectors to existing ready SQL snapshots. Never scale the local vector owner horizontally. Use `docker compose --env-file .env.production down` without volume removal. An operator can stop new AI calls immediately with `docker compose --env-file .env.production exec -u 0 api touch /wave/.ai-disabled` and must also disable live mode in the environment before recreating the container.

Measured on Windows after local indexing and review, the API process had a 434 MiB peak working set and 713 MiB private allocation at sampling. These exclude child processes. The model cache occupied 64 MiB and the small vector directory about 142 KiB. Budget at least 1 GiB for a trial and measure under load before selecting a host. This estimate is not a tested minimum.

Existing local hardware with a persistent disk is the practical no-new-cost demo option. [Render Free](https://render.com/docs/free) loses filesystem data and cannot attach a persistent disk. [Hugging Face Spaces](https://huggingface.co/docs/hub/spaces-overview) documents nonpersistent default disk and a paid-plan requirement for new compute Spaces. Neither is verified for this architecture. A free static frontend alone cannot host the private proxy, Neon worker and vector store. Keep hosting, live generation and the formal evaluation gates open.
