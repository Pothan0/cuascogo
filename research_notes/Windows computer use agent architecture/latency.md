# Latency levers for an LLM-driven Windows computer-use agent (as of 2026-12-27)

Labels: **[M]** measured by the source's authors, **[V]** vendor claim, **[D]** official documentation, **[E]** read only as a search excerpt or abstract, **[I]** inference. arXiv full texts were read through a summarising fetch tool; recheck a table before quoting it externally. "Context" means the baseline measurements supplied with this assignment.

## Which levers rank highest, by evidence and expected gain?

### Takeaway
Making fewer model calls beats making each call faster. Validated batching and verified replay have the strongest evidence. Most hosted "speed" features either exclude gpt-4.1-mini or act on a small share of a 2.6 s call. The model also retires on 2027-04-14, so tune on its successor.

### Cited Findings
- gpt-4.1-mini is "Deprecated" on Azure and retires **2027-04-14**. The listed replacement is gpt-6-luna (Global/Data Zone) or gpt-5-mini (Regional) [D, 2026-12-16] — [Retirement schedule](https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/model-retirement-schedule)

### Inferences
| Rank | Lever | Evidence | Expected effect here [I] |
|---|---|---|---|
| 1 | Validated multi-action batches | Strong on step counts, thin on wall time | Context: ~10 s to ~3.4 s for four batchable actions; much less on tasks that rarely batch |
| 2 | Verified replay of known tasks | Good, 2026 papers | About 50-60% on repeats, near zero on new tasks |
| 3 | Newer SDK, warm-up at launch | Fix confirmed upstream | Removes seconds of cold start; no per-step gain |
| 4 | Successor model plus priority tier | Documented, not measured here | Unknown; A/B test |
| 5 | Smaller or no screenshot | Token arithmetic certain, latency gain unproven | Probably modest |
| 6 | Cache-friendly prompt order | Documented | Modest at 4k tokens |
| 7 | Streaming with early action parsing | Mechanism documented | Saves only the output tail |
| 8 | Speculative parallel calls | Good in other domains | Complex; irreversible UI actions limit it |
| - | Predicted outputs, Responses WebSocket | Unsuitable / undocumented on Azure | Do not plan on them |

### Gaps
- No source measured these levers together on a Windows UIA agent. The ranking is judgement.

## Multi-action, batched and speculative execution: what is reported, at what success cost, and how is it validated?

### Takeaway
Batching cuts steps by 11-52% with roughly flat success in UFO2, but on small samples and without wall-clock figures. Validate every action against live UI state and stop at the first mismatch.

### Cited Findings
**OSWorld-Human** (2025-06-19, revised 2026-05-18) [M]
- Planning plus reflection is 76-96% of Agent S2 task latency — [full text](https://arxiv.org/html/2506.16042)
- Grouping actions that are valid from one observation cuts human-trajectory steps: Calc 13.2 to 4.5, Writer 7.5 to 3.2, OS 3.9 to 2.0, Chrome 5.8 to 4.3 — [full text](https://arxiv.org/html/2506.16042)

**UFO2 speculative multi-action** (2025-04) [M] — [full text](https://arxiv.org/html/2504.14603)
- One call predicts k (control, operation) pairs. Before each action it checks UIA `IsEnabled` and `IsVisible`, executes, then refreshes context. Any failure stops the batch and replans. Step averages cover only tasks solved in both modes (about 30 WAA, 10 OSWorld-W); no wall time was measured.

| Benchmark / model | Steps, single to speculative | Success, single to speculative |
|---|---|---|
| WAA / GPT-4o | 10.00 to 8.78 (-12%) | 23.4% to 23.4% |
| WAA / o1 | 9.95 to 8.85 (-11%) | 25.3% to 24.7% |
| OSWorld-W / GPT-4o | 13.30 to 7.40 (-44%) | 22.4% to 24.5% |
| OSWorld-W / o1 | 6.80 to 3.30 (-51%) | 24.5% to 26.5% |


**Speculative Actions** (v2 2026-04-23, ICLR 2026) [M]
- A fast model guesses the next action while the authoritative model runs. Accuracy reaches 55% and latency falls up to about 20%. Speculation must be limited to reversible or sandboxed effects — [full text](https://arxiv.org/html/2510.04371)

**Speculative Macro Commit** (2026-09) [M] — [full text](https://arxiv.org/html/2609.03236)
- AppWorld: 355.7 s to 195.9 s (-45%), with success 41.67% to 40.48%. It used three GPUs against one for the baseline.

### Inferences
- `IsEnabled` plus `IsVisible` is a weak guard: a control can be enabled yet mean something else. Also check automation ID, name, control type, foreground window and expected value.
- End a batch before anything destructive, any navigation, or any control that does not exist yet.

### Gaps
- No wall-clock batching result for a mini-class model was found, and UFO2 does not report batch abort rates.

## Plan and trajectory caching or replay: hit rates, savings and failure handling?

### Takeaway
Replay removes most model calls on repeat tasks and roughly halves time. Blind replay is dangerous; published systems re-verify each step and fall back to the live agent.

### Cited Findings
**EchoPath** (v2 2026-12-10) [M] — [full text](https://arxiv.org/html/2609.16635)
- OSWorld-Verified, 159 stored tasks: 91.2% success, median 127.5 s, against 91.8% and 315.7 s for a prompt-memory baseline (about -60% time, -96% tokens).
- Only externally verified runs become memories. Click targets are matched by image crop (score at least 0.78, margin at least 0.02). A failed match triggers a bounded one-step repair; a structural mismatch returns to fresh planning. The gate correctly rejected only 78% of incompatible starting states.

**DeltaReplay** (2026-10-08, Android) [M] — [full text](https://arxiv.org/html/2610.11707)
- Each step is replayed, re-grounded or discarded. Same-task step latency falls 21.7 s to 9.3 s (-57%); overall 24.8 s to 19.7 s.
- **Naive replay dropped same-template success to 9.1%**, against 86.4% for the full method.

**Agentic Plan Caching** (v2 2026-01) [E]
- Adapts cached plan templates: 50.31% lower cost, 27.28% lower latency, 96.61% of optimal accuracy; not a GUI study — [arXiv](https://arxiv.org/abs/2506.14852)

**ActionEngine** (2026-02-24) [E]
- An offline crawl builds a state machine, then one call writes a whole program. Reported on WebArena Reddit: 95% success against 66%, 2x lower latency, vision-based repair on failure — [arXiv](https://arxiv.org/abs/2602.20502)

**Products**
- Skyvern: launch figures 278.95 s to 119.92 s and $0.11 to $0.04 per run [V, E] — [blog](https://skyvern.com/blog/asking-ai-to-build-scrapers-should-be-easy-right). Cached-code failure falls back to the agent and regenerates code [E] — [docs](https://www.skyvern.com/docs/developers/features/code-caching.md)
- Stagehand: the server cache key combines instruction, page content and options, using variable names rather than values. A miss calls the LLM. No benchmark figures are given [D] — [docs](https://docs.stagehand.dev/v3/best-practices/caching)

### Inferences
- Suggested key [I]: UIA identifiers with image crops as fallback, normalised intent, app and version, and starting-window fingerprint, with user values as named slots. Store only runs whose end state was independently verified.

### Gaps
- No production hit rates were found. Measure repeat frequency in real task logs before investing.

## Azure OpenAI levers: what is available for gpt-4.1-mini and its successors?

### Takeaway
gpt-4.1-mini gets automatic caching, provisioned throughput and streaming. It is not listed for priority processing or 24-hour cache retention, and predicted outputs do not fit this workload.

### Cited Findings
**Prompt caching** [D, 2026-11-06] — all from [Microsoft Learn](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/prompt-caching)
- Needs "a minimum of 1,024 tokens" with the first 1,024 identical. Later hits come in 128-token steps on GPT-5.5 and earlier.
- Images count, but "the detail parameter must be set the same across requests". Tool definitions are cached, and a structured-output schema is prefixed to the system message.
- `prompt_cache_key` helps routing on pre-GPT-5.6 models. Above about 15 requests per minute per prefix and key, some requests may miss.
- In-memory cache clears after 5-10 idle minutes, one hour at most. The 24-hour list includes gpt-4.1 and gpt-5.4 but **not gpt-4.1-mini or gpt-5.4-mini**.
- GPT-5.6 and later add explicit breakpoints (including after `input_image`) and a 30-minute or 12-hour TTL, with possible cache-write charges. Sending those parameters to older models returns HTTP 400.

**Priority processing** [D, 2026-12-16] — [Microsoft Learn](https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/priority-processing)
- Set `service_tier: "priority"` on Global Standard or US Data Zone Standard. The table lists gpt-5.4-mini ("99% > 100 TPS") and gpt-4.1; **gpt-4.1-mini and gpt-6-luna are absent**. Some requests may drop to standard; check `service_tier` in the response.

**Provisioned throughput** [D, 2026-12-16] — [Sizing](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/provisioned-throughput-sizing)
- gpt-4.1-mini: minimum 15 PTU global/data zone or 25 regional; target "99% > 90 TPS". gpt-6-luna and gpt-5.4-mini: "99% > 100 TPS".

**Deployment type** [D, 2026-08-12]: global routes to any available datacenter; provisioned gives "lower and more consistent latency than Global Standard" — [Microsoft Learn](https://learn.microsoft.com/en-us/azure/foundry/foundry-models/concepts/deployment-types)

**Tokens and streaming**
- "Each prompt token adds little time compared to each incremental token generated." Streaming "doesn't change the time to get all the tokens". Microsoft advises a low `max_tokens` and separate deployments per workload [D, 2026-06-05] — [Latency guide](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/latency)
- Default streaming buffers output for content filtering. Asynchronous Filter removes the buffering but delays violation signals. The page covers Chat Completions only [D, 2026-12-16] — [Content streaming](https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/content-streaming)

**Predicted outputs** [D, 2026-06-05]
- gpt-4.1-mini is supported, but the feature is "text-only" and incompatible with tools/function calling — [Microsoft Learn](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/predicted-outputs)

**WebSocket mode**
- OpenAI's own API: "up to roughly 40% faster" for rollouts with 20+ tool calls; connections last 60 minutes [V] — [OpenAI guide](https://developers.openai.com/api/docs/guides/websocket-mode.md)
- **Azure support is unconfirmed.** A text search of Microsoft's [Responses how-to](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/responses) (2026-08-18) on 2026-12-27 found no mention of it.

**Successors**
- gpt-6-luna and gpt-5.4-mini accept images and support `reasoning.effort: none`. Luna **defaults to medium**; 5.4-mini defaults to none [D] — [Luna](https://developers.openai.com/api/docs/models/gpt-6-luna.md), [5.4-mini](https://developers.openai.com/api/docs/models/gpt-5.4-mini.md)

### Inferences
- Cached p50 of 1,280 equals 1,024 + 2x128, which suggests only the static prefix is hitting. Order: instructions, tools and schema, stable task text, append-only history, then the volatile UI list and screenshot.
- At the 90 TPS target, 80 output tokens take about 0.9 s. If standard deployments run near that, adding the 1.1-1.5 s text floor explains most of a 2.6 s call, and why trimming input showed little gain.
- Streaming helps if the action comes first in the JSON and runs once its object is complete and validated. It helps batches most: action 1 can run while actions 2-4 generate.

### Gaps
- No official time-to-first-token figures were found for these models. The API gateway metrics named in the latency guide can split the 2.6 s into first-token and generation time.

## How do image size and detail map to tokens, and do crops, diffs or text-only decisions help?

### Takeaway
On gpt-4.1-mini, `detail: "low"` does not shrink the image, which likely explains the "no clear gain" result [I]. Only fewer pixels cut tokens.

### Cited Findings
- Tokens = ceil(width/32) x ceil(height/32) x multiplier: **1.62** for gpt-4.1-mini; 1.2 for gpt-5.4-mini and gpt-5.6-luna [D] — [OpenAI vision guide](https://developers.openai.com/api/docs/guides/images-vision)
- For gpt-4.1-mini, low, high and auto "use the same sizing limits": 2,048 px and 6,144 patches [D] — [same guide](https://developers.openai.com/api/docs/guides/images-vision)
- On gpt-5.4-mini, `low` "can use more tokens than `high`". On gpt-5.6-luna, `low` does shrink, to 512x512 [D] — [same guide](https://developers.openai.com/api/docs/guides/images-vision)

### Inferences
Computed with the formula, assuming 16:9:

| Size | gpt-4.1-mini | 1.2x models |
|---|---|---|
| 1600x900 | 2,349 | 1,740 |
| 1280x720 | 1,491 | 1,104 |
| 1024x576 | 934 | 692 |

- The screenshot is therefore over half of the ~4,000 input tokens.
- Most promising policy: decide from UIA text alone when the target is uniquely named, and attach a screenshot when the tree is sparse, ambiguous or unchanged after an action. A/B test success as well as time.

### Gaps
- No controlled latency study of UIA-only against screenshot decisions on mini models was found.
- gpt-6-luna is missing from the sizing table; read its usage counts.

## Why is `import openai` slow, and what fixes it?

### Takeaway
It is a known, fixed defect. Version 3.16.1 stops loading unused types, but 3.x also changes the HTTP client library.

### Cited Findings
- Issue #2819 (2026-01-12) reports about 2 s on Windows 11 with v2.15.0, blamed on `openai.types`. A maintainer closed it on 2026-09-18, citing a fix in **v3.16.1** — [Issue #2819](https://github.com/openai/openai-python/issues/2819)
- A contributor's profile of 3.3.1 put 62% of import time in `openai.types`, half of that unused Assistants types — [same issue](https://github.com/openai/openai-python/issues/2819)
- The fix loads resources on first access, so some cost moves there — [PR #3898](https://github.com/openai/openai-python/pull/3898)
- v3.0.0 (2026-08-12) is breaking: HTTPX2 replaces `httpx`, so custom `httpx` clients must migrate — [Changelog](https://github.com/openai/openai-python/blob/main/CHANGELOG.md)

### Inferences
- Local check for these notes, not a published source: the system Python 3.13.5 has openai 2.31.0, which predates the fix. Three runs gave 6.0-9.6 s import, 1.6-4.5 s client build and ~2 s for first `.responses` access; `httpx` alone took 1.2-1.4 s plus ~2 s for a client. Machine load was uncontrolled, so treat these as relative. `openai.types` was about 86% of import time in the profile.
- Order of remedies: upgrade to a current 3.x with a pinned version and regression tests; import and warm the client in a background thread at launch; use raw HTTP only if that is still too slow, since it means owning retries, streaming and errors.

### Gaps
- No published before/after timing for v3.16.1 on Windows was found, and it was not installed or tested here.
