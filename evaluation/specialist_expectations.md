# Preliminary specialist smoke cases

Defined before generation for synthetic fixture commit 5cc58689acbb2dff5fdd5ab4f5b479fb91ffaa5b. Keep this file outside the indexed fixture. Compare the explanation and location against the expected behavior. No formal score or tuning on these examples.

| Role | Location | Expected concern | Clean control |
|---|---|---|---|
| Bug | stats.py 1–2 | An empty list makes mean divide by zero. | count returns the length, including zero. |
| Security | expressions.py 1–2 | eval interprets arbitrary expressions if input is untrusted. Reachability is unknown. | parse_integer uses int for numeric conversion. |
| Quality | labels.py 1–3 | The repeated strip and lowercase transformation is redundant. | label_length uses one length operation. |

These controls exercise specific concerns only. Count a control as observed only if it was included in the corresponding role's prompt.

## 17 December 2026 preliminary outcome

One run used real local FastEmbed and Qdrant, a temporary SQLite database, a local fixture transport and Groq openai/gpt-oss-120b. Static analysis scanned all three Python files and retained one tool finding. Three HTTP attempts, no retries, 4.295 seconds for the graph. Each request reserved 1,536 tokens. The completion allowance was 384 in this run.

| Specialist | Validation result | Time | Reported total tokens |
|---|---|---:|---:|
| Bug | Malformed response | 1,560 ms | Unavailable |
| Security | Invalid finding | 709 ms | 478 |
| Quality | Invalid finding | 1,071 ms | 666 |

No expected defect received an accepted specialist finding. No file qualified for complete AI coverage. No reliable conclusion about clean controls or defect detection is possible. The 1,144 reported tokens exclude the bug request. Rejected content was not retained, so the precise field failures cannot be reconstructed.

After the run, named fields replaced the positional format. An offline check using the same fixture and real retrieval with mock responses confirmed correct target and control selection and evidence mapping. It selected three, two and two chunks for bug, security and quality respectively out of six eligible chunks. No file was covered by all roles. The revised format was then tested in Milestone 02B. These are engineering observations, not an accuracy benchmark.

## Milestone 02B controlled verification

The earlier bug failure was in local response handling after the adapter returned. Security and quality failed per-finding validation. Original field-level causes are unknowable from the retained categories. The correction used strict named objects, explicit ID and verbatim quote instructions, and more specific safe rejection codes. The fixture, model and validators' evidence requirements stayed fixed.

Each role received its expected target and clean control. Three Groq requests used 1,593 reported tokens with no retries. Total graph time was 3.972 seconds.

| Role | Accepted evidence | Tokens | Generation |
|---|---|---:|---:|
| Bug | stats.py mean, empty sequence division by zero | 531 | 1,196 ms |
| Security | expressions.py parse_user_input, direct eval of supplied text | 528 | 905 ms |
| Quality | labels.py normalize_label, repeated strip and lower | 534 | 904 ms |

All three quotes matched source. No controls were flagged. Bandit separately reported B307. The security response inferred a server compromise scenario that the fixture does not establish. AI findings remain unverified. Each role covered two of six chunks. No file received every specialist pass, so the graph correctly marked overall coverage partial despite zero failed agents.
