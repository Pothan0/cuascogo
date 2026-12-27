# Model options for a low-latency Windows computer-use agent (checked 2026-12-27)

Labels: **[V]** vendor claim, **[I]** independent measurement, **[S]** seen only in a search summary, page not read. Prices are USD per 1M tokens.

## 1. What replaces gpt-4.1-mini on Azure, and what is fast enough?

### Takeaway
gpt-4.1-mini is already deprecated and retires on 2027-04-14. Microsoft names `gpt-6-luna` as the Global/Data Zone replacement, at a quarter of the input price. The two candidates to benchmark first are `gpt-6-luna` (reasoning `none` and `low`) and `claude-haiku-5-5`. Both are on Azure, cost $0.10/$0.50 and support computer use.

### Cited Findings

**Lifecycle (Microsoft, updated 2026-12-16)**
- gpt-4.1-mini (2025-04-14): Deprecated, retires 2027-04-14. Replacement: Global/Data Zone `gpt-6-luna` (2026-09-22), Regional `gpt-5-mini`. "Auto-update to default" deployments are upgraded automatically — [Retirement schedule](https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/model-retirement-schedule)
- "Deprecated" means only subscriptions that have already deployed that version can create deployments. Retired models return `410 Gone`, and dates cannot be extended — [Lifecycle policy](https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/model-retirements)
- Retirement dates: gpt-5-mini 2027-07-13; gpt-5.4-mini and nano 2027-09-21; gpt-5.6-luna 2028-01-11; gpt-6-luna 2028-03-11 — [Retirement schedule](https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/model-retirement-schedule)

**Capability support**
- `gpt-6-luna`, `gpt-5.6-luna` and `gpt-5.4-mini` list image input, structured outputs, Responses API and computer use. `gpt-5.4-nano` does not list computer use — [Models sold by Azure, 2026-12-16](https://learn.microsoft.com/en-us/azure/foundry/foundry-models/concepts/models-sold-directly-by-azure)
- `gpt-6-luna` defaults to `medium` reasoning but accepts `none`, which Microsoft recommends for latency-critical work. No access request is needed — [Reasoning guide, 2026-12-16](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/reasoning)
- `claude-haiku-5-5` is GA in Foundry, both Azure-hosted and Anthropic-hosted. It supports structured outputs, computer use and `disabled` thinking. It uses the Anthropic Messages API and needs a Marketplace subscription — [Claude in Foundry, 2026-12-16](https://learn.microsoft.com/en-us/azure/foundry/foundry-models/concepts/claude-models)
- Azure's `computer` tool returns a batched `actions[]` array, accepts one screenshot per request, and recommends 1440x900 or 1600x900 for click accuracy — [Computer Use, 2026-12-03](https://learn.microsoft.com/en-us/azure/foundry-classic/openai/how-to/computer-use)

**Price and latency.** TTFT is Artificial Analysis "time to first answer token" **[I]**, a trailing average on the vendor's own API, not Azure, and not a screenshot workload.

| Model | In / cached / out | TTFT | Output tok/s |
|---|---|---|---|
| gpt-4.1-mini | 0.40 / 0.10 / 1.60 | 2.60 s | 55 |
| gpt-4.1-mini priority | 0.70 / 0.175 / 2.80 | not found | not found |
| gpt-5.4-mini | 0.75 / 0.075 / 4.50 | 1.22 s non-reasoning; 4.24 s medium | 125; 178 |
| gpt-5.4-nano | 0.20 / 0.02 / 1.25 | not checked | not checked |
| gpt-5.6-luna | 0.20 / 0.02 / 1.20 | not checked | not checked |
| **gpt-6-luna** | **0.10 / 0.01 / 0.50** | **1.09 s non-reasoning; 2.03 s low; 4.85 s medium** | 112; 112; 120 |
| **claude-haiku-5-5** (prompts up to 100k) | 0.10 / 0.01 / 0.50 | 5.24 s low; non-reasoning not found | 257 (max effort) |
| Gemini 3.5 Flash-Lite | 0.30 / 0.03 / 2.50 | 4.71 s (default `minimal`) | 315 |

- Azure prices: Global Standard, short context, East US 2 — [Azure Retail Prices API](https://prices.azure.com/api/retail/prices?$filter=armRegionName%20eq%20'eastus2'%20and%20contains(meterName,'luna')), queried 2026-12-27 (same query with other meter names)
- Latency — [4.1-mini](https://artificialanalysis.ai/models/gpt-4-1-mini), [5.4-mini](https://artificialanalysis.ai/models/gpt-5-4-mini-non-reasoning), [6-luna](https://artificialanalysis.ai/models/gpt-6-luna-low), [Haiku 5.5](https://artificialanalysis.ai/models/claude-haiku-5-5), [Flash-Lite](https://artificialanalysis.ai/models/gemini-3-5-flash-lite)
- Haiku price — [Anthropic pricing](https://platform.claude.com/docs/en/about-claude/pricing). Flash-Lite price — [Google, 2026-07-21](https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-6-flash-3-5-flash-lite-3-5-flash-cyber/); cached price **[S]** — [Vercel](https://vercel.com/ai-gateway/models/gemini-3.5-flash-lite)
- Priority processing is listed for gpt-4.1-mini and gpt-5.4-mini, but N/A for gpt-6-luna — [Azure pricing page](https://azure.microsoft.com/en-us/pricing/details/azure-openai/)

**Decisions API: a new option that fits "pick one element"**
- `/openai/v1/decisions` takes text and/or images plus `predicate`, `choice` or `score` questions. It returns typed answers with per-option probabilities and a `confidence` value instead of generated text. Up to 400 questions per request — [Decisions API, 2026-11-06](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/decisions)
- It supports only `gpt-6-luna`, and **East US 2 is excluded** from the rollout. No latency figure is published — [same page](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/decisions)

### Inferences
- At an assumed 3,000 input and 100 output tokens, uncached, one decision costs about $0.0014 on gpt-4.1-mini, $0.0027 on gpt-5.4-mini, $0.0012 on Flash-Lite and $0.00035 on gpt-6-luna or Haiku 5.5.
- Independent TTFT for gpt-4.1-mini (2.60 s) is close to this project's 2.6 s p50. That suggests much of the delay is the model/service rather than local code. Moving to a non-reasoning newer mini could save roughly 1 to 1.5 s per call; this needs an A/B test on real screenshots.
- Leaving `gpt-6-luna` at its default `medium` effort would probably be **slower** than today. Set the effort explicitly, especially if auto-upgrade is on.
- If the UI Automation tree already gives candidate elements, a Decisions `choice` over them could remove output generation and supply a confidence signal for escalation. It cannot write text to type, so it complements the Responses API.

### Gaps
- No published Azure-specific latency for these models at low or no reasoning. The Azure figures found are for Luna at max effort (about 56 s) and are irrelevant here.
- No GUI benchmark was found for gpt-4.1-mini, or for gpt-6-luna at `none`/`low`.
- The Azure reasoning guide is ambiguous on whether `temperature` is accepted by GPT-6 models. Test before migrating.

## 2. Frontier computer-use models

### Takeaway
Original OSWorld-Verified scores now cluster at 75-86% and are nearly all self-reported. OSWorld 2.0 and 2.1 are harder and separate models better. Among cheap models, Anthropic reports Haiku 5.5 well ahead of gpt-6-luna.

### Cited Findings

**OSWorld-Verified** (page dated 2026-12-26; all **[V]** except where noted) — [BenchLM](https://www.benchlm.ai/benchmarks/osworld-verified)

| Model | Score | Azure? | In / out price |
|---|---|---|---|
| Qwen3.8 Max | 86.1 | not checked | not checked |
| Claude Fable 5 | 85.0 | yes (preview) | 10 / 50 |
| Claude Opus 4.8 | 83.4 | yes | 5 / 25 |
| Gemini 3.6 Flash | 83.0 | not found in Azure lists | 1.50 / 7.50 |
| Claude Sonnet 5 | 81.2 | yes | 2 / 10 |
| GPT-5.5 | 78.7 | yes | 5 / 30 |
| GPT-5.4 | 75.0 | yes (registration) | 2.50 / 15 |
| **Gemini 3.5 Flash-Lite** | 74.0 | not found in Azure lists | 0.30 / 2.50 |
| Claude Sonnet 4.6 | 72.1 (run by benchmark team) | yes | 3 / 15 |
| **GPT-5.4 mini** | 72.1 | yes | 0.75 / 4.50 |
| GPT-5.4 nano | 39.0 | yes | 0.20 / 1.25 |

- BenchLM warns that lab-reported and benchmark-run scores are not directly comparable — [BenchLM](https://www.benchlm.ai/benchmarks/osworld-verified)
- Google confirms 74.0% for Flash-Lite and 83.0% for 3.6 Flash, both with a built-in computer-use tool **[V]** — [Google, 2026-07-21](https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-6-flash-3-5-flash-lite-3-5-flash-cyber/)

**OSWorld 2.1, offline subset [V, Anthropic]:** Sonnet 5.5 83.9%, **Haiku 5.5 72.4%**, **gpt-6-luna 48.9%**, Haiku 4.5 15.7%. The effort level behind the headline figures is not stated — [Anthropic, 2026-10-07](https://www.anthropic.com/news/claude-haiku-5-5)

**OSWorld 2.0**
- Best binary success is 44.3% (Claude Opus 5, max). GPT-5.6 Sol (max) scores 27.3%, GPT-5.5 13% and Sonnet 4.6 9.3% — [Snorkel leaderboard](https://snorkel.ai/leaderboard/os-world-2-0/)
- OpenAI says only that Luna at **max** effort beats GPT-5.6 Sol at medium, at a tenth of the cost **[V]** — [OpenAI](https://openai.com/blog/introducing-gpt-6-sol-and-luna). Third parties list Luna (max) at 58.1 or 52.7 partial credit; unreconciled **[S]** — [Vellum](https://www.vellum.ai/blog/gpt-6-sol-and-luna-benchmarks-explained), [AnotherWrapper](https://anotherwrapper.com/tools/llm-pricing/evals/osworld-2-0-offline-partial)

**Escalation-tier prices**
- gpt-6-sol and gpt-6.2-sol 2/10; gpt-6.3-astra 8/40 — [Azure Retail Prices API](https://prices.azure.com/api/retail/prices?$filter=armRegionName%20eq%20'eastus2'%20and%20contains(meterName,'6.2'))
- Claude Sonnet 5.6 2/10; Opus 5.6 4/20 — [Anthropic pricing](https://platform.claude.com/docs/en/about-claude/pricing)
- Sonnet 5.6 is GA and Azure-hosted; Opus 5.6 is Anthropic-hosted only. Thinking cannot be disabled on either — [Claude in Foundry](https://learn.microsoft.com/en-us/azure/foundry/foundry-models/concepts/claude-models)

### Inferences
- High scores mostly come from high reasoning effort, which conflicts with a 1-2 s decision budget. Do not assume a max-effort score applies at `none` or `low`.
- These benchmarks are mainly Linux desktops. Windows performance needs the project's own task suite.

### Gaps
- No independent, same-harness comparison of Haiku 5.5, Luna, GPT-5.4 mini and Flash-Lite was found. The Haiku/Luna gap comes from Haiku's vendor.

## 3. Open GUI models: is any practical on this machine?

### Takeaway
**No open vision-language GUI model looks practical as the live decision maker on an i5-13500H with Iris Xe and 16 GB.** No published benchmark on that exact hardware was found, so this is a strong inference rather than a measured result. A detector-only component is the only plausible local vision piece. Use Colab T4 for offline experiments.

### Cited Findings

Scores are from the models' own authors **[V]**. OSWorld-V = OSWorld-Verified; SS-Pro = ScreenSpot-Pro.

| Model (parameters) | Licence | OSWorld-V | SS-Pro | WebVoyager |
|---|---|---|---|---|
| Fara1.5-4B (4.5B), browser only | MIT | n/a | not found | 80.8 |
| Fara1.5-9B (9.4B), browser only | MIT | n/a | not found | 86.6 |
| Fara-7B (8.3B), browser only | MIT | n/a | not found | 73.5 |
| GUI-Owl-1.5-2B (2.1B) | MIT | 43.5 | 57.8 (70.4 zoom) | not reported |
| GUI-Owl-1.5-4B (4.4B) | MIT | 48.2 | 66.8 (75.6 zoom) | not reported |
| GUI-Owl-1.5-8B (8.8B) | MIT | 52.3 | 71.1 (77.8 zoom) | 69.9 |
| UI-TARS-1.5-7B (8.3B) | Apache-2.0 | 27.4 | 49.6 **[S]** | not found |
| OpenCUA-7B (8.3B) | MIT | 26.6 | 50.0 | not found |
| GTA1-7B (8.3B), grounding | MIT | not found | 50.1 **[S]** | not found |
| Holo3.1 0.8B / 4B / 9B | Apache-2.0 | chart only | chart only | not found |
| Qwen3-VL-2B / 4B | Apache-2.0 | not found | not found | not found |

- Sources: [Fara1.5](https://www.microsoft.com/en-us/research/articles/fara1-5-computer-use-agent), [GUI-Owl card](https://huggingface.co/mPLUG/GUI-Owl-1.5-8B-Instruct), [GUI-Owl paper](https://arxiv.org/pdf/2602.16855), [OpenCUA card, including UI-TARS row](https://huggingface.co/xlangai/OpenCUA-7B), [UI-TARS review](https://lilting.ch/en/articles/ui-tars-gui-agent), [GTA1](https://arxiv.org/html/2507.05791v3), [Holo3.1](https://huggingface.co/blog/hcompany/holo31). Licences and parameter counts are from the Hugging Face model metadata, e.g. [Fara1.5-4B](https://huggingface.co/microsoft/Fara1.5-4B)
- Windows signal: GUI-Owl-1.5-8B scores 31.7 on "WindowsAA", against 52.3 on OSWorld-Verified — [GUI-Owl card](https://huggingface.co/mPLUG/GUI-Owl-1.5-8B-Instruct)
- Fara1.5 (2026-05-21; weights 2026-07-22) is browser-only; desktop software is described as future work. The 9B is offered in Foundry — [Microsoft Research](https://www.microsoft.com/en-us/research/articles/fara1-5-computer-use-agent)
- Holo3-35B-A3B leads the open mid-size group, but its score conflicts: 82.6% — [BenchLM](https://www.benchlm.ai/benchmarks/osworld-verified) — versus 77.8% on its card **[S]** — [model card](https://huggingface.co/Hcompany/Holo3-35B-A3B)
- OmniParser V2 (YOLO detector plus Florence-2 captioner): 0.6 s/frame on an A100 and 0.8 s on an RTX 4090. The new `icon_detect_v3` is MIT; the original detector is AGPL-3.0 — [model card](https://huggingface.co/microsoft/OmniParser-v2.0)

**Local latency evidence**
- Holo3.1-35B-A3B on an NVIDIA DGX Spark: 3.3 s per step after optimisation, down from 6.8 s **[V]** — [H Company, 2026-06-02](https://huggingface.co/blog/hcompany/holo31)
- Fara1.5-4B's card says to use a GPU and lists A6000, A100, H100 and B200 as tested — [model card](https://huggingface.co/microsoft/Fara1.5-4B)
- Lunar Lake iGPU (Core Ultra 7 258V, newer than Iris Xe), Llama-2-7B Q4, text only: 536 tok/s prompt, 25 tok/s generation **[I]** — [llama.cpp #23313, 2026-06](https://github.com/ggml-org/llama.cpp/discussions/23313)
- Closest Iris Xe match (i5-1335U, Gemma 4 E2B, Vulkan, text only): about 360 tok/s prompt, 21 tok/s generation **[S]**; page returned 403 — [Neura Market](https://www.neura.market/directories/perplexity/blog/devto-5233404)

### Inferences
- A 1600x900 screenshot is roughly 1,400 visual tokens, assuming 32-pixel patches. At 360 tok/s, reading those tokens alone takes about 4 s on a 2B-class model, before image encoding, the text prompt and output. A 4-9B model would be slower, so local inference loses to the 2.1-2.6 s cloud call.
- At 16-bit, 4B-class weights need about 9 GB and 9B-class about 19 GB. A T4 (16 GB) can hold the former; the latter needs quantisation.
- OmniParser already takes 0.8 s on an RTX 4090, so the full pipeline should be much slower here. The detector without captioning may be usable as a fallback where UI Automation exposes nothing, but must be timed locally.

### Gaps
- No measured CPU, Iris Xe, NPU or T4 latency was found for **any** of these GUI models, nor CPU timing for `icon_detect_v3`.

## 4. Routing and cascades

### Takeaway
Step-level escalation has real measured support: near-large-model accuracy at far lower cost and up to 45.8% lower latency. The gain requires a small model that is both competent and fast.

### Cited Findings

**StepWise (arXiv 2604.27151), measured on OSWorld using 2x H100**

| Policy | Success | s/request | $/task |
|---|---|---|---|
| EvoCUA-8B only | 43.3% | 2.6 | 0.022 |
| Kimi K2.5 only | 60.1% | 8.3 | 0.132 |
| **EvoCUA-8B, then Kimi** | **58.2%** | **4.5** | **0.051** |
| Qwen3-VL-8B only | 30.8% | 3.9 | 0.018 |
| Qwen3-VL-8B, then Kimi | 59.3% | 6.5 | 0.078 |

- In the EvoCUA/Kimi cascade, 48.2% of tasks escalated at least once and 40.5% of steps ran on the large model — [StepWise](https://arxiv.org/html/2604.27151)
- Escalation is triggered by two 149M-parameter ModernBERT monitors, "stuck" (F1 91.5%) and "milestone" (F1 62.0%). They beat fixed-interval checks, 58.2% to 55.1% — [StepWise](https://arxiv.org/html/2604.27151)
- Adaptive VLM Routing claims up to 78% savings, but its computer-use figures are **projections**, "not measured end-to-end on CUA tasks" — [arXiv 2603.12823](https://arxiv.org/html/2603.12823)

### Inferences
- A weaker small model escalates more (66.9% of tasks for Qwen3-VL-8B), which erodes the latency gain.
- "Stuck" detection is the better first trigger: it is far more accurate than milestone detection, and simple rules (unchanged screen, repeated action, failed postcondition) can approximate it without training.
- Suggested ladder to test: deterministic UI Automation match with no model call; then gpt-6-luna (`none`, or Decisions `choice`) or Haiku 5.5; then Sonnet 5.6 or gpt-6.2-sol when stuck, low-confidence or high-risk.

### Gaps
- No measured cascade was found on Windows, on Azure-hosted models, or using the Decisions API's confidence value as the trigger.
