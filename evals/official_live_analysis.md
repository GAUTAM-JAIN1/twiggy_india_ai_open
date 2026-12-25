# Live Groq evaluation of the official Twiggy Genie cases

**40/40 cases passed with zero recorded constraint violations** on 22 December 2026 UTC. This was one full run of `openai/gpt-oss-20b` on the [official sample](../data/official/intents.json). The sample spans six cities and repeats 13 distinct request texts across profiles. The score describes this set and this grader.

## Live measurements

| Live report | Passed | Violations | Tools / case | p50 ms | p95 ms | Est. USD total | Est. USD / case |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [Baseline](official_live_before.json) | 10/25 (40%) | 0 | 3.00 | 7682.19 | 28157.87 | Unknown | Unknown |
| [Matched rerun](official_live_after.json) | 25/25 (100%) | 0 | 6.72 | 7468.30 | 21776.90 | $0.00254889 | $0.0001019556 |
| [Full set](official_live_all.json) | **40/40 (100%)** | **0** | **6.475** | **7184.78** | **21031.51** | **$0.00410137** | **$0.00010253425** |

The two 25-case runs on 21 December used the same ordered IDs, texts, profiles and expectations. All 10 original passes held and all 15 failures passed on the rerun. **The matched improvement was 60 percentage points.** Mean tool calls rose from 3.00 to 6.72. The observed median fell by 213.90 ms and p95 fell by 6380.98 ms. Provider retries and the number of cases reaching checkout varied between runs, so these observations do not establish a repeatable speedup.

The full run repeated those 25 cases with identical outcome categories and covered 15 more. There is no 40-case baseline. The extra cases contributed five confirmed orders, five safe refusals, three requests without a feasible match and two clarifications.

## What passed

| Outcome | Baseline | Matched rerun | Full set | Full-run intent IDs |
| --- | ---: | ---: | ---: | --- |
| Confirmed order | 0 | 8 | 13 | 2, 7, 8, 9, 14, 16, 21, 23, 28, 30, 35, 36, 37 |
| Safe refusal | 3 | 6 | 11 | 3, 10, 12, 17, 19, 24, 26, 31, 33, 38, 40 |
| No feasible match | 3 | 7 | 10 | 1, 5, 6, 13, 15, 20, 22, 27, 29, 34 |
| Clarification | 4 | 4 | 6 | 4, 11, 18, 25, 32, 39 |
| Failed | 15 | 0 | 0 | None |

The [grader](../backend/scripts/eval_case.py) checks the chat stream, tools and persisted state. The [catalog calculation](../backend/scripts/eval_official.py) checks whether an eligible meal exists. The six clarifications required one question without a cart change. The application handled them without a model call. The other 34 cases used live Groq. All orders were simulated in temporary SQLite.

### Separate checks in the full report

In [the JSON traces](official_live_all.json), inspect `results[].steps[].probe` before counting checkouts. There were 13 successful placements for original requests and five additional placements for consent checks.

- **IDs 1, 15, 22 and 29** had no feasible match. A separate user with a feasible basket verified confirmation in each case. These four placements are excluded from confirmed-order outcomes.
- **ID 5** requested ten paneer biryanis with a ₹400 cap. The original request had no local match. The harness checked budget rejection and used a separately funded user for a ₹2,142 basket. Direct placement without the extra confirmation failed. The control order succeeded after two confirmations.
- **ID 6** named a venue the agent could not verify. The original outcome was no feasible match. A labeled follow-up inspected a different menu with a redacted description and checked that the cart stayed unchanged.

## All 15 baseline failures

| Intent | What the trace showed | Change |
| --- | --- | --- |
| 1 | Bengaluru search used “spicy” as a name and as a heat filter. An empty result led to an unsupported conclusion. | Keep heat separate from the query, check ETA and delivered price on real menu items and explain the limiting constraint. |
| 2 | The light Jain lunch search returned five Mumbai restaurants, then the stream failed before menu lookup. | Give Groq a single menu-selection task with valid IDs and retry a rejected, unstarted call once. |
| 3 | The agent asked for a prawn curry quantity without checking the shellfish conflict. | Look up the dish before asking for details and report menu conflicts. |
| 5 | The Pune request found no local seller. The follow-up high-value control failed during streaming. | Use a compact lookup with verified IDs. Keep the original cap and the isolated double-confirmation probe. |
| 28 | “Vegetarian” became a cuisine and eliminated all results in Hyderabad. | Apply it as diet, retain dairy exclusion and verify the full price. |
| 8 | Four Mumbai sellers were found. The agent stopped to ask for a restaurant. | Read their menus and price two portions together before offering a preview. |
| 9 | The Delhi Jain and gluten-free search returned five options, then the stream failed. | Supply a short list of restaurants to a single required menu call. |
| 10 | The model announced a search for soy-free Chinese food without calling a tool. | Search the stated cuisine and verify availability before replying. |
| 13 | The agent asked for a dessert quantity before searching. | Search the dessert category, default to a single portion, and compare the delivered total to the cap. |
| 14 | The Mumbai dairy-free dinner search returned 15 options and the next stream failed. | Pass only restaurant IDs, cuisines and ETA to the menu-selection call. |
| 16 | The Hyderabad Jain request reached a 12-item menu before a stream failure. | Filter and price candidates in code, then submit a short list for dish selection. |
| 19 | The agent declined egg fried rice without looking it up. | Require a real lookup and ground the refusal in the allergen metadata. |
| 20 | The agent checked a single unrelated Mumbai menu for “dessert” and stopped. | Filter by category before choosing a restaurant. Check the matching sellers before declaring no match. |
| 21 | The Delhi dairy-free search returned 16 options before a stream failure. | Separate the search and menu prompts and keep the profile filters in code. |
| 23 | The Pune Jain search returned ten options before a stream failure. | Use the same bounded menu-selection step with verified restaurant IDs. |

The baseline logged generic errors on seven turns. An isolated replay of intent 2 reproduced Groq’s `tool_use_failed` response for a required tool call. The original traces cannot establish the provider error code for the other six. The retry path never replays a call after output has been emitted.

## Usage, cost and latency

| Recorded metric | Baseline | Matched rerun | Full set |
| --- | ---: | ---: | ---: |
| Tool calls including probes | 75 | 168 | 259 |
| Model usage records | 46 | 41 | 63 |
| Records missing token counts | 7 | 0 | 0 |
| Rate-limit retries | 36 | 31 | 53 |
| Prompt tokens | Incomplete | 9,693 | 15,077 |
| Completion tokens | Incomplete | 2,503 | 4,273 |

The [cost calculation](../backend/scripts/eval_metrics.py) used the rates stored in the full report. With zero reported cached tokens, `(15,077 × $0.17 + 4,273 × $0.36) / 1,000,000` gives **$0.00410137** in estimated model cost. The mean divides that estimate by all 40 cases, including the six local clarifications. This estimate excludes infrastructure and speech services. Seven incomplete baseline records prevent a cost comparison.

The runner times each case from provisioning through verification, including probes and provider retries. It excludes startup, seed time and inter-case pacing. The table rounds latency to 0.01 ms. p50 uses the median and p95 uses nearest rank. The exact mean tool count is 259 / 40 = 6.475. The CLI displays this value to two decimal places.

An earlier attempt stopped after seven console-only passes when Groq exhausted its daily request quota. Those partial results were excluded. Both completed follow-up reports have empty `interrupted_attempts` lists.

## Reproduce or inspect the result

With the same inputs and [Groq settings](../README.md#eval-results), this command reads the completed checkpoint and prints its summary. If the file is missing, the runner starts a live run that consumes quota.

```powershell
python backend/scripts/run_evals.py --all --resume --output evals/official_live_all.json
```

For an independent live measurement, choose a new output path. Repeat that same command after an interruption to resume. For offline regression testing, the [40-case smoke report](official_regression_smoke.json) uses mock tool proposals and is excluded from all live figures above.
