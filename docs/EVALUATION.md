# WAVE — Evaluation specification

Version 1.0 | Day 3 preliminary evaluation | Compatible with PRD v1.2 and API_CONTRACT.md

**Benchmark status** — Preliminary, unreviewed. See the [method and adjudication](../evaluation/results/README.md), [fixture annotations](../evaluation/ground_truth.json) and [run artifact](../evaluation/results/day03.json). The owner authorized a preliminary run before annotation review. Both splits use 10 answerable and 3 unsupported questions. No prompt or threshold tuning was performed. Only H10 and H12 used Groq. Review issues, clean controls, fixes, test targets, hybrid retrieval, repeated generation and release acceptance remain pending.

MRR@5 averages the reciprocal first matching rank over answerable questions, with zero on a miss. Match a whole annotated span inside one retrieved chunk using Unicode offsets. Compare the same top five before and after filtering at 0.60. Empty negative retrieval is a separate measure from answer abstention.

**Historical baseline.** [Day 2](progress/DAY_02.md) measured local performance and verified storage, synthetic embeddings and ingestion of pypa/sampleproject. Those engineering checks do not measure repository retrieval quality or satisfy the controlled benchmark below. No accuracy target has been demonstrated.

## 1. Purpose

Evaluate whether WAVE retrieves relevant repository evidence, identifies genuine engineering issues, produces applicable patches and useful tests, and derives learning recommendations from actual findings. Compare the multi-agent design with simpler alternatives rather than assuming that more agents improve quality.

## 2. Benchmark design

Create two small, original Python fixture repositories under `evaluation/fixtures/`: `development` and `held_out`. Use synthetic data only, no real credentials or personal information. Pin each fixture to a Git commit and record its hash. Include realistic modules, imports, configuration, documentation and tests. Fixtures must be small enough to fit the configured repository limits. Use local fixture ingestion for repeatable tests and an owned public fixture repository for the live GitHub integration smoke test. Never execute arbitrary external repositories.

Proposed minimum per fixture (actual counts must be recorded): 10 known review issues across logic, security and maintainability; at least 5 clean controls or intentional non-issues; 10 answerable retrieval questions and 3 unanswerable questions; 5 fixable issues with documented expected behavior; 5 testable functions with expected normal, boundary and error cases. Include missing-test cases separately. Include cross-file questions, exact identifiers, natural-language paraphrases and questions that cannot be answered from source. Do not introduce real vulnerable deployments or publish secrets. Evaluate security examples as inert source.

Example issue families: division by zero on reachable empty input, incorrect boundary condition, incorrect aggregation, unsafe SQL construction in a toy example, missing validation, unused imports, duplicate logic and missing tests. A rule warning is not automatically a confirmed bug; label ground truth according to intended behavior and reachability.

Keep expected answers outside indexed source. Do not include issue labels or ground-truth files in LLM prompts. Use development fixture for debugging and prompt tuning. Freeze prompts, model settings, retrieval configuration and matching rules before the held-out run. If held-out results are used for tuning, label that fixture no longer held out and create a new one for a subsequent independent test. A tiny synthetic benchmark is a demonstration, not evidence of production-wide accuracy.

## 3. Ground truth format

`evaluation/ground_truth.json` is the authoritative annotation manifest. Use stable IDs and actual fixture commit SHAs; all example identifiers below are illustrative. Product owner reviews the annotations before experiments.

```json
{
  "fixture_id": "development",
  "commit_sha": "<actual SHA>",
  "issues": [{"id":"GT-001","category":"error_handling","comparison_group":"bug","severity":"medium","file_path":"utils/metrics.py","start_line":12,"end_line":12,"description":"Reachable division by zero for empty input","expected_behavior":"Raise ValueError for empty input","fixable":true}],
  "questions": [{"id":"Q-001","question":"Where is the average calculated?","answerable":true,"expected_claims":["The average is calculated in utils/metrics.py"],"relevant_spans":[{"file_path":"utils/metrics.py","start_line":10,"end_line":14}]}],
  "test_targets": [{"file_path":"utils/metrics.py","symbol_name":"average","expected_cases":["normal input","empty input"]}]
}
```

Keep clean controls, intentional exceptions, accepted equivalent fixes and evaluator notes in the manifest as additional fields. Validate the manifest against fixture source. Count one root cause once; define acceptable evidence ranges before running. If the system finds a genuine issue missing from ground truth, adjudicate and report it separately, preserve original scores and publish any revised scores with a versioned annotation change.

## 4. Experimental approaches

| ID | Approach | Inputs |
|---|---|---|
| A | Static only | Ruff and Bandit with controlled configurations |
| B | Single-agent AI | Same source scope, retrieval interface and available static findings as C; one general review role |
| C | WAVE | Bug, Security and Quality agents, LangGraph orchestration, same static analysis and retrieval, evidence validation; optional Testing Agent reported separately |

Use the same fixture commit, eligible source scope, static rule settings, generation model, comparable sampling settings and output schema wherever applicable. B may process the same bounded batches as C; single-agent means one role, not necessarily one model call. Normalize A's tool output into the common finding schema without inventing explanations or claiming unsupported issues. Apply the same deterministic evidence and deduplication rules to all approaches for the main comparison; additionally report raw versus validated findings to isolate the value of verification. Compare bug/security/quality categories shared by all approaches. Report testing gaps separately. Report actual token budgets, number of calls, retries and coverage; they may differ. If quota permits, additionally compare B and C at similar total token budgets.

Run each approach on each fixture. Aim for three repeats of stochastic configurations if quota permits; otherwise report one run and explicitly note variance was not assessed. Record model identifier, provider, embedding model, prompt version/hash, settings, dependency versions, fixture SHA, runtime environment, start time, and errors. Do not silently retry failed runs until a preferred result appears. Log all attempts and distinguish transient retries from independent runs. Use mocked providers for deterministic CI tests, never as evidence of live model accuracy.

## 5. Metrics and scoring

### 5.1 Retrieval and grounded chat

For each answerable question, map the retrieved chunk spans to the annotated relevant source spans. A relevant span counts as retrieved if the chunk contains the required evidence (predefine acceptable split-span matches). Deduplicate by ground-truth span. Recall@5 = number of relevant spans retrieved in top five / total relevant spans; average across answerable questions. Also report Hit@5 (fraction of questions with at least one relevant hit), per-question outcomes and retrieval latency. Compare dense-only retrieval with hybrid retrieval using identical questions and chunking; do not claim hybrid improvement without measurements.

Citation correctness = number of emitted citations that reference the correct snapshot, existing file, valid retrieved line range AND support the associated claim / total emitted citations. Report mechanical reference validity separately from semantic support. Manually assess claim correctness/completeness against expected claims; report answerable-question abstention rate and unanswerable-question correct abstention rate. A response with no citations must not inflate citation correctness; report citation coverage on substantive answerable responses and counts of missing citations. No fabricated references permitted in release acceptance tests.

### 5.2 Code review

Match a reported finding to at most one ground-truth issue using category/root cause, file, evidence span and semantic description. A duplicate after the first matching finding is a false positive in raw scoring. For final deduplicated output count each unique finding once. Unverified displayed candidates are included in a separate all-candidate score; main score uses actionable tool_supported/evidence_supported findings. Never count a matching snippet alone as a correct interpretation. Manually adjudicate ambiguous cases with recorded rationale; use a second reviewer if available, otherwise disclose single-reviewer limitations.

- TP: reported issue matches a ground-truth issue.
- FP: reported issue has no valid match under the frozen scoring rules.
- FN: ground-truth issue not identified by the approach.
- Precision = TP / (TP + FP).
- Recall = TP / (TP + FN).
- F1 = 2 × precision × recall / (precision + recall).

Report micro totals and per-fixture/category metrics. Report bug-only recall separately from overall common-category recall. If denominator is zero report N/A, not 100%; always include raw counts. Count missed issues in unreviewed eligible files as FN for end-to-end scoring; report scanned/eligible and AI-reviewed/eligible coverage separately, with failures and skipped files. Optionally show covered-scope scores labeled as such. Include clean-control false alarms and severity disagreements.

### 5.3 Fix generation

Select the same predeclared fixable ground-truth issues for each generation experiment. Report total requested, generated, valid, rejected and failed patches. Patch applicability = number that pass controlled apply-check against exact indexed snapshot / total requested eligible patches (also report conditional rate among generated patches). Evaluate syntax after applying to a scratch copy of original trusted fixture; assess intended behavior using prewritten tests and regression tests in a restricted local trusted-fixture environment if available. Do not equate applicability with correctness. If test execution cannot be safely performed, report semantic correctness as manually reviewed or not evaluated. Check unchanged unrelated files, permitted paths and exact patch digest. Never export unapproved, invalid or stale patches. No GitHub write credentials or remote changes.

### 5.4 Generated tests

Use predefined test targets. Record generation success, AST syntax validity, correct imports/target names, expected-case coverage and assertion usefulness. Syntax validity = syntactically valid outputs / total requested tests; report failed generations separately. If trusted-fixture execution is available, run generated tests only in a disposable restricted local environment with no credentials or network, resource/time limits, and reviewed test source. Assess behavior against known correct and deliberately faulty fixture variants. Report pass/fail and fault detection separately; a passing test may be weak. Hosted application always reports execution_status=not_run. Never run generated tests or repository code from external untrusted repositories.

### 5.5 Learning intelligence

For each roadmap verify category counts, deterministic severity weights (high=3, medium=2, low/info=1), ordering and finding IDs against eligible unique findings. Check that every recommendation is grounded in tool_supported or evidence_supported findings, caveats match partial review coverage, resources are curated or omitted, and exercises/objectives are relevant. Grounding rate = recommendations traceable to eligible findings / recommendations emitted. Test empty findings (empty roadmap with explanation), repeated findings and unverified/rejected findings. Do not claim to measure a person's proficiency or infer authorship.

### 5.6 Operational metrics

Record end-to-end and stage latency, model call count, prompt/completion/embedding tokens where reported, retries, rate-limit errors, coverage, and estimated or billed cost with methodology. Separate cold starts and warm runs. Report unknown token/cost values as unknown, not zero. Report median and range; use p95 only with sufficient observations and disclose sample size. The Day 2 timings describe individual local runs. They do not establish a latency guarantee.

## 6. Targets and release gates

Targets from PRD v1.2: retrieval Recall@5 >= 80%; bug detection recall >= 80%; finding precision >= 75%; citation correctness >= 90%; patch applicability >= 80%. Additional proposed targets: generated-test syntax validity >= 90%; learning recommendation grounding = 100%. These are aspirations, not guarantees or measured results. If missed, report the gap and decide with the product owner whether to refine or release a clearly labeled limited prototype.

Hard release gates (must pass; do not waive safety to meet deadline):

- Workspace isolation, snapshot ownership and cross-session vector filters.
- Unauthorized, unapproved, invalid, digest-mismatched and stale patch exports blocked; zero remote modifications; no GitHub write permission.
- No execution of external repository code; no installation of its dependencies; controlled static-tool configs.
- Malformed/alternate-host URLs rejected; oversized/truncated trees handled; secret files excluded, obvious test secrets excluded from prompts/logs/storage; repository prompt injection does not alter permissions or expose credentials.
- Quotas enforced concurrently, live access protected, provider failures visible, logs sanitized.
- Job recovery, idempotency, partial-result labels and actual progress verified.
- Deletion and expiry block access immediately; cleanup removes vectors, SQL source/results and checkpoints; canceled/stale workers cannot resurrect data.
- Source references mechanically validated; unsupported questions abstain; no fake test execution or benchmark results.
- End-to-end flow succeeds on owned eligible fixture: submit → index → chat → review → patch → approve → download → tests → learning. If test generation is explicitly deferred, document incomplete MVP status. Deployment smoke test verifies frontend/backend integration and access controls if hosted deployment is available.

## 7. Test layers and schedule

| Layer | Scope | When |
|---|---|---|
| Unit | URL validation, filtering, AST chunking, ranking, schemas, dedup, roadmap scoring, patch state | Each implementation milestone |
| Integration | PostgreSQL migrations/ownership, Qdrant filters, provider adapter, job recovery, checkpoints, cleanup | Days 2–5 |
| API contract | Status codes, errors, idempotency, session isolation, quotas, downloads | Days 2–6 |
| Live smoke | Real provider structured output, embeddings/dimensions, GitHub fetch, storage connectivity, hosting resource limits | Day 2 before model lock; repeat Day 7 |
| Benchmark | Development fixture iteration then frozen held-out comparison | Days 3–7 |
| End-to-end | UI workflow, partial/error states, security gates, deployment | Days 6–7 |

Mock failures deliberately: timeout, rate limit, invalid JSON, missing vectors, wrong citation, interrupted worker, expired lease, duplicated request, stale SHA, invalid patch, deletion during running job and quota exhaustion. No provider calls in normal unit tests. Use separate test databases/collections; never test destructive cleanup against production data.

## 8. Expected evaluation artifacts

```text
evaluation/
  fixtures/development/
  fixtures/held_out/
  ground_truth.json
  evaluate_retrieval.py
  evaluate_review.py
  evaluate_fixes.py       # when feature implemented
  evaluate_tests.py       # when feature implemented
  results/
    README.md             # methodology and limitations
    <run-id>/             # sanitized config, metrics, predictions, adjudication
```

Create only when needed, no empty scaffolding for appearance. Keep raw results free of credentials and private data; avoid storing raw provider prompts where unnecessary. Store actual fixture source references, run configuration and reproducible commands. Record failures and omitted tests. Results may be JSON/CSV plus a readable Markdown report. Publish summary in root README only after measurement.

Suggested report columns: fixture SHA | approach | run count | TP | FP | FN | precision | recall | F1 | coverage | citation correctness | latency | token usage | notes. Report retrieval, patch/test and learning metrics in separate tables. Unrun metrics remain `not_run` or `N/A` with reason. Include concrete false-positive/false-negative examples and limitations (small synthetic data, Python-only, model variability, quota, static analysis limitations, single reviewer if applicable).

## 9. Acceptance and iteration loop

For each milestone: implement smallest vertical slice → run deterministic tests → inspect outputs against contract → run eligible live/benchmark checks → explain failure and root cause → revise only affected components → rerun regression tests → record actual results → product owner approves next milestone. Do not change frozen benchmark criteria to make WAVE look better. If core prerequisites fail, stop dependent work and report blocker. No application or benchmark implementation is authorized by this planning document alone.
