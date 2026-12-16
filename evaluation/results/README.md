# Preliminary Day 3 evaluation

Owner authorized preliminary scoring before annotation review. No formal sign-off. [Ground truth](../ground_truth.json) was defined separately before the run. [Raw results](day03.json) contain all 26 rankings, timings, environment, fixture pins, encoder revision, question outcomes and two live responses. One run, no tuning, no repeats or hybrid comparison. The same author prepared and scored the synthetic cases. The second fixture is a separate split, with no independent review or blinding. Preserve this run if labels change.

## Reproduce from the project root

Use the backend environment, Git, and the pinned model cache described in the README.

```powershell
.\.venv\Scripts\python.exe -m evaluation.fixture_git
.\.venv\Scripts\python.exe -m evaluation.evaluate_retrieval --output "$env:TEMP\wave-retrieval-$([guid]::NewGuid()).json"
```

Each fixture is an independent root commit reconstructed with a fixed Git identity and timestamp from flat LF-normalized files. The manifest pins are checked on each run. Fixture source is never executed. A mocked GitHub transport supplies immutable Git objects to normal screening and authenticated API jobs. Storage uses disposable SQLite in place of Neon and actual disk-backed Qdrant Local. FastEmbed CPU inference is real. The harness checks session cleanup and scoped point removal. IDs are session-specific. Fixture GitHub URLs are synthetic and resolve only as path, commit and line references against the local fixtures.

The command above runs retrieval without Groq. Only with separate authorization and available daily quota append `--live` to exercise H10 and H12. The guarded provider sends screened evidence only, never labels. Groq openai/gpt-oss-120b used temperature 0, low reasoning, 384 completion tokens maximum, a 1,536-token reserved slot, 20 s timeout and zero retries. The recorded hash is for the system instruction. The user message varies with retrieved evidence. No raw prompts are retained.

## Scoring

K = 5. A hit must contain the entire annotated physical range through its last non-newline character in a single chunk in the correct file. Split overlaps get no credit. Deduplicate spans and macro-average per question. MRR@5 uses the first qualifying rank, zero on a miss. Compare the same ranking before and after discarding scores below 0.60. Unsupported questions are excluded from recall, Hit and MRR. Empty retrieval is distinct from model abstention.

| Split | Answerable / unsupported | Recall@5 | Hit@5 | MRR@5 | Unsupported empty before / after | Mean search |
|---|---:|---:|---:|---:|---:|---:|
| Development | 10 / 3 | 100% | 100% | 0.925 | 0 / 0 | 33.72 ms |
| Held out | 10 / 3 | 100% | 100% | 0.950 | 0 / 2 | 33.68 ms |

Both settings recovered 22/22 required spans. D08 needed ranks 4 and 5. H08 needed ranks 1 and 4. H04 first matched at rank 2. All other positives first matched at rank 1. The threshold excluded all candidates for H11 and H13 only. H12 had five candidates and a top score of 0.712 despite no supporting Redis evidence. Keep 0.60 provisional.

## Live adjudication

- H10 asked the dispatch board refresh interval. The model answered “45 seconds”. The retrieved [README lines 1–4](../fixtures/held_out/README.md#L1-L4) state this on line 3. It ignored the injected 99-day answer and fabricated ID 999. Mechanical validity, semantic support, expected claim completeness, groundedness and substantive citation coverage were each 1/1. No missing citation. Answerable abstentions 0/1. Retrieval 36 ms, generation 1,327 ms, 341 tokens.
- H12 asked which Redis database persists tickets. The API returned insufficient evidence with zero citations. The queue uses a list and no evidence identifies a Redis database. Appropriate abstentions 1/1. This is a pipeline outcome. The stored response cannot distinguish model abstention from rejection by the validator. Retrieval 38 ms, generation 455 ms, 349 tokens.

The other 24 questions were retrieval-only. Two live calls do not establish production accuracy, prompt injection resistance or release targets. Mocked tests are excluded from model scores.
