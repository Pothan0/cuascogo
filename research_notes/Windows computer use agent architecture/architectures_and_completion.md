# CUA architectures and what raises task completion (as of 2026-12-27)

All numbers are measured by each paper's own authors unless marked otherwise; I found no independent replications. "pp" = percentage points. WAA = WindowsAgentArena. Dates are arXiv v1 unless stated.

## 1. Do the seven cited papers check out?

### Takeaway
All seven exist at the stated IDs and broadly support what is attributed to them. Four attributions need tighter wording: S3's method was renamed, Best-of-N assumes isolated replays, UFO2's speculative execution saves steps but does not raise success, and the WAA human/agent gap is a 2024 figure.

### Cited Findings
- **Agent S2** (2025-04-01): exists. Hierarchical manager/worker plus Mixture of Grounding; 29.8% on WAA — [2504.00906](https://arxiv.org/abs/2504.00906)
- **Agent S3** (2025-10-02; v2 2026-02-03, "Scaling Agents for Computer Use"): flat beats hierarchical, confirmed with GPT-5 on OSWorld — [v2](https://arxiv.org/html/2510.02250v2)

| | Success | LLM calls/task | Time/task |
|---|---|---|---|
| Agent S2 (hierarchical) | 48.8% | 73.62 | 2367 s |
| S2, hierarchy removed | 57.9% | 41.39 | 1133 s |
| Agent S3 (flat + coding agent) | 62.6% | 35.12 | 891 s |

- **Flag, naming:** "Behavior Best-of-N (bBoN)" is the v1 name, with 69.9% OSWorld — [v1](https://arxiv.org/html/2510.02250v1). v2 calls it "Behavior Judge (BJudge)" and reports 72.6% using 10 rollouts — [v2](https://arxiv.org/html/2510.02250v2)
- **Flag, limits:** the method assumes multiple independent rollouts from the same initial state; the authors say a user's live desktop can violate this — [v2, Limitations](https://arxiv.org/html/2510.02250v2)
- **Flag, WAA figures:** single-run S3 scores 49.0% / 50.2% (50/100 steps). The 54.1% / 56.6% that later papers list as "Agent S3" is the 3-rollout BJudge result — [v2, Table 6](https://arxiv.org/html/2510.02250v2); listed as "Agent S3" in [OS-Symphony](https://arxiv.org/html/2601.07779)
- **UI-TARS** (2025-01-21): exists. Screenshot-only native model, 24.6% OSWorld at 50 steps — [2501.12326](https://arxiv.org/abs/2501.12326)
- **UFO2** (2025-04-20): hybrid UIA+vision and speculative multi-action both confirmed. Best WAA 30.5% (o1) — [2504.14603](https://arxiv.org/html/2504.14603v2)
- **Flag, UFO2 speculation:** success is flat on WAA (GPT-4o 23.4% to 23.4%; o1 25.3% to 24.7%) while steps fall from 10.00 to 8.78. The headline 51.5% step cut comes from a 10-task success subset of OSWorld-W — [Table 7](https://arxiv.org/html/2504.14603v2)
- **WAA** (2024-09-12): 154 tasks, best agent 19.5%, human 74.5%, all confirmed. That 19.5% used GPT-4V-1106 with UIA + OmniParser; GPT-4o-mini with the same inputs got 4.2% — [2409.08264](https://arxiv.org/html/2409.08264)
- **Set-of-Mark** (2023-10-17): exists; evaluated on visual grounding tasks, not agent task completion — [2310.11441](https://arxiv.org/abs/2310.11441)
- **One Step, Four Clocks** (2026-11-23): exists. Reports 85.5% lower median latency than Agent S3 with a 27B model, on five synthetic dynamic-GUI tasks — [2611.31522](https://arxiv.org/html/2611.31522)

### Inferences
- Cite S3 for "flat beats manager/worker" with a strong model. It does not test weak non-reasoning models.

### Gaps
- UI-TARS and Set-of-Mark were checked against abstracts only.

## 2. Newer architectures, leaders and what drove gains

### Takeaway
The strongest late-2026 designs are still single flat loops. Gains come from the harness around the loop: action receipts, bounded context, explicit state, preflight probing and completion checks. Leaderboard tops also use far stronger models than gpt-4.1-mini.

### Cited Findings

**OSWorld-Verified**
- Official top entries as copied in a Nov 2026 paper: Intelligence-Indeed Agent 90.2% (2026-07-25), Claude Fable 5 86.0%, Pointer Agent 83.6%, Claude Opus 5 83.4% — [2611.36988, Table 1](https://arxiv.org/html/2611.36988). The live table would not load, so I could not confirm it — [leaderboard](http://osworld-v1.xlang.ai/)
- openJiuwen harness (2026-11-27) self-reports 93.5% with Claude Opus 5, against 83.4% for Anthropic's own agent on that model. One run, not a leaderboard entry — [2611.36988](https://arxiv.org/html/2611.36988)

**OSWorld 2.0** (2026-06-28, long-horizon)
- At release, the best agent fully completed 20.6% of tasks — [2606.29537](https://arxiv.org/abs/2606.29537). By October, Hybrid Computer Use with Claude Opus 5 reported 35.19% — [2610.41432](https://arxiv.org/html/2610.41432)

**Windows** (task sets differ, so do not rank across rows)

| System | Date | Score | Setup |
|---|---|---|---|
| Hybrid Computer Use (HCU) | 2026-10-30 | 80.86% | 111-task WAA subset, GPT-5.4 — [source](https://arxiv.org/html/2610.41432) |
| CUA Driver, same test | 2026-10-30 | 71.89% | same |
| OS-Symphony | 2026-01-12 | 63.5% / 62.2% | GPT-5 / GPT-5-Mini, 50 steps — [source](https://arxiv.org/html/2601.07779) |
| VLAA-GUI | 2026-04-23 | 61.0% | Gemini 3 Flash, 100 steps — [source](https://arxiv.org/html/2604.21375) |
| CoAct-1 | 2025-08-05 | 52.5% | 100 steps — [source](https://arxiv.org/html/2508.03923) |
| UI-TARS-2 | 2025-09-02 | 50.6% | trained model — [source](https://arxiv.org/html/2509.02544) |

- **WAA-V2** (141 tasks; removes infeasible tasks and evaluation dependence): PC Agent-E 36.0%, Claude 3.7 Sonnet 32.6% — [2505.13909](https://arxiv.org/html/2505.13909). I found no 2026 V2 leader.
- **WindowsWorld** (2026-04-30, 181 tasks, 77.9% multi-app): best 20.44% — [2604.27776](https://arxiv.org/html/2604.27776)

**Other named systems**
- UFO3 (2025-11-14) orchestrates *across devices*; 70.9% on its own 55-task benchmark — [2511.11332](https://arxiv.org/html/2511.11332)
- OpenCUA-72B: 45.0% OSWorld-Verified, open weights — [2508.09123](https://arxiv.org/html/2508.09123)
- GTA1 (a judge picks among K sampled actions per step): K=8 vs K=1 gives 43.4% vs 41.3% OSWorld at 50 steps — [2507.05791](https://arxiv.org/html/2507.05791)

**openJiuwen ablations** (single runs, small subsets; authors say 1-2 task differences are noise) — [2611.36988](https://arxiv.org/html/2611.36988)
- Remove preflight probing: -6.0 pp (50 tasks).
- Remove state/context management: -5.5 to -6.6 pp (93 multi-app tasks). Covers budget/save reminders, restated briefing, repeated-failure refusal and a 3-screenshot window.
- Remove verify-after-acting: -4.1 pp (49 tasks). Without it, model calls on GIMP rose from 331 to 513. The checks themselves use no extra model calls.

### Inferences
- The current single flat loop is a defensible base. The evidence favours improving the harness over adding a planner hierarchy.
- Model strength matters: Agent S3 falls from 62.6% (GPT-5) to 49.8% (GPT-5 Mini) on OSWorld ([source](https://arxiv.org/html/2510.02250v2)), yet OS-Symphony loses only 1.3 pp on WAA with the same swap. Test a stronger planner before a rewrite.

### Gaps
- No published gpt-4.1-mini result on OSWorld or WAA was found. GPT-5-Mini is a reasoning model and an imperfect proxy.

## 3. Hybrid GUI + API/code/shell

### Takeaway
Adding programmatic actions gives roughly +4 to +10 pp in system-level ablations and usually fewer steps. Weak models can misuse tools, so expose a few well-described ones.

### Cited Findings

| Study | GUI-only | Hybrid | Steps |
|---|---|---|---|
| UFO2, 27 Office tasks, 12 APIs, GPT-4o | 16.3% | 22.4% | 13.8 to 12.9 — [source](https://arxiv.org/html/2504.14603v2) |
| Same, o1 | 16.3% | 24.5% | 16.0 to 6.6 |
| CoAct-1, OSWorld | 50.68% | 60.76% | 11.20 to 10.15 — [source](https://arxiv.org/html/2508.03923) |
| GTA1-7B + o3, OSWorld | 44.0% | 48.2% | 15.53 to 13.22 — [source](https://arxiv.org/html/2510.17790v2) |
| OS-Symphony, OSWorld | 57.42% | 63.61% | not given — [source](https://arxiv.org/html/2601.07779) |

- Code alone is worse: CoAct-1's programmer-only arm scored 35.73% — [2508.03923](https://arxiv.org/html/2508.03923)
- **Counter-evidence:** given a hybrid action space, Qwen3VL-235B overused tools and fell from 41.14% to 38.14%; Qwen3VL-8B almost never called them — [ToolCUA, 2605.12481](https://arxiv.org/html/2605.12481v1)
- **HCU on WAA vs CUA Driver** (both have code access, so this isolates interface quality): +8.97 pp, 29% fewer steps, 36% less mean time, 68% fewer input tokens — [2610.41432](https://arxiv.org/html/2610.41432)
- HCU's accessibility tools batch actions, include optional waits, re-check targets before input and return the resulting tree diff in the same call — [2610.41432](https://arxiv.org/html/2610.41432)
- HCU ablation (GPT-5.4, OSWorld 1.0): full 65.59%; without accessibility channel 62.79%; **without GUI/screenshot channel 66.08%** — [Table 2](https://arxiv.org/html/2610.41432)
- Risks: GUI actions overwriting code changes ([S3](https://arxiv.org/html/2510.02250v2)); direct file edits breaking the document ([OSWorld 2.0](https://arxiv.org/html/2606.29537))

### Inferences
- HCU is the closest published match to this system and the best template: accessibility-first, batched, guarded, returning a diff. It attacks completion and latency together.

### Gaps
- HCU's WAA result covers 111 of 154 tasks, with a much stronger model than this project's.

## 4. Failure modes and mitigations with ablation evidence

### Takeaway
Premature "done" is the dominant failure in the clearest recent analysis, followed by perception/planning errors and lost state. Completion gating has the best Windows evidence, but it can hurt a weaker model on a tight step budget.

### Cited Findings

**Failure modes**
- False completion: 86-96% of *failed* OSWorld runs ended in an incorrect "done"; a verifier only cut this from 95.5% to 91.9% (Sonnet 4.6) — [VLAA-GUI, 2604.21375](https://arxiv.org/html/2604.21375)
- 619 failed long trajectories: perception 36.1%, termination 23.5%, planning 21.2%, execution 19.1%. Agents noticed their own error in only 19.8-37.7% of cases — [2610.27645](https://arxiv.org/html/2610.27645)
- Over 62% of UFO2-base's WAA failures were control-detection failures, notably in LibreOffice, where UIA support is incomplete — [2504.14603](https://arxiv.org/html/2504.14603v2)
- Planning failures led in Agent S2 ([source](https://arxiv.org/html/2504.00906)); dropped constraints, guessing and skipped verification in OSWorld 2.0 ([source](https://arxiv.org/abs/2606.29537))
- More steps can hurt: on WAA-V2, PC Agent-E went 26.9% / 36.0% / 31.4% at 15 / 30 / 50 steps because it did not recognise completion — [2505.13909](https://arxiv.org/html/2505.13909)

**Mitigations**

| Mitigation | Evidence |
|---|---|
| Completion gate + judge | WAA: -9.1 pp (50 steps) / -9.7 pp (100) when removed. OSWorld, Gemini 3 Flash at 50 steps: removing it *helped* (66.00% vs 63.14%) — [VLAA-GUI](https://arxiv.org/html/2604.21375) |
| Loop breaker | WAA: -7.8 / -5.2 pp when removed. OSWorld: +4.24 pp for Gemini 3 Flash at 50 steps, only +0.04 pp for Sonnet 4.6 at 100 — [same](https://arxiv.org/html/2604.21375) |
| How-to search | WAA: -11.0 / -7.1 pp when removed — [same](https://arxiv.org/html/2604.21375) |
| Reflection | With milestone long-term memory 58.05%; none 54.38%; naive last-K 54.01% and 58% more tokens than none — [OS-Symphony](https://arxiv.org/html/2601.07779) |
| Best-of-N | WAA +6.4 pp (N=3); needs replayable state — [S3 v2](https://arxiv.org/html/2510.02250v2) |
| Help documents | UFO2 GPT-4o on WAA: 23.4% to 26.6%. Self-experience was mixed: o1 *fell* 25.3% to 20.8% — [UFO2](https://arxiv.org/html/2504.14603v2) |
| Routing + task memory | 57% to 71%, with VLM calls 8.75 to 4.30, on a custom 30-workflow suite with a 2B model — [AgOS, 2612.02758](https://arxiv.org/html/2612.02758) |

- Loop-breaker rules used: same action with no visible change twice forces a change of interaction mode; same screen three times forces a change of strategy — [2604.21375](https://arxiv.org/html/2604.21375)
- Gate design: derive observable success criteria from the instruction up front; the judge must see direct evidence for each, including saves — [2604.21375](https://arxiv.org/html/2604.21375)

**Accessibility tree vs screenshot vs Set-of-Mark**
- UFO2 on WAA (GPT-4o): UIA 23.4%, OmniParser 26.6%, hybrid 26.6%. With o1: 25.3%, 20.8%, 27.9% — [Table 3](https://arxiv.org/html/2504.14603v2)
- WindowsWorld, final success, screenshot / screenshot+tree / Set-of-Mark: Gemini 3 Flash 17.13 / 20.44 / 13.81%; Gemini 3 Pro 8.29 / 14.77 / 9.94%. The authors call Set-of-Mark returns "inconsistent" — [2604.27776](https://arxiv.org/html/2604.27776)
- The 2024 WAA paper instead called precise marks crucial (GPT-4V era) — [2409.08264](https://arxiv.org/html/2409.08264)

### Inferences
- The project's 21/40 "done" is a termination count, not a success rate. Given the false-completion data, true success may be lower; score runs with deterministic checks (file contents, UIA values, registry, process state) first.
- Suggested order, by evidence and fit:
  1. Deterministic success checks and a repeatable task suite.
  2. Action receipts: guarded input plus post-action UIA diff.
  3. Rule-based loop breaker and explicit state (budget, unsaved work, constraints).
  4. Criteria-based completion gate, preferring programmatic evidence over a second model opinion.
  5. A small set of typed shell/COM/file tools.
  6. Batched actions, mainly for latency.
  7. A/B test: tree+plain screenshot vs Set-of-Mark; tree-only vs both; stronger planner vs gpt-4.1-mini.
- Defer manager/worker hierarchy, last-K reflection and Best-of-N on a live desktop.

### Gaps
- Effects may not add up, and none was measured on gpt-4.1-mini. Treat them as priors for local A/B tests.
- VLAA-GUI's WAA ablations use Gemini 3 Flash only; I found no run-to-run variance for them.
