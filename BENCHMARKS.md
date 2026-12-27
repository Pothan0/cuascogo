# Benchmarks

Every number here came from code in this repository. They are kept in three separate groups because they measure different things, and mixing them is how a project ends up claiming a result it does not have:

1. **Live desktop runs** — the real agent on a real Windows desktop with a real model. Three runs are described in detail here; section 2.1 summarises all 40 saved runs.
2. **Controlled probe** — the decision call in isolation against a synthetic UI state, no desktop input, 3 reps per condition. Raw JSON in `experiments/results/`.
3. **Local micro-benchmarks** — capture, settle and observer costs, measured on their own.

Provenance: the live-run figures are transcribed from each run's own `metrics.json` / `[TASK REPORT]` into `experiments/results/live_baseline_20261224_20261225.md`, because `task_traces/` holds desktop screenshots and is gitignored. The probe and micro-benchmark figures are read straight from the JSON files named below.

## 1. The headline

**The sub-second action target is not met with a hosted model, and no configuration in this repo meets it.** The dominant cost is the model reasoning call that precedes every action.

| Run (Windows desktop, Azure `gpt-4.1-mini`, high-detail 1600 px, verifier on) | Steps | Wall time | Model time | Share | Per-step model call p50 / p95 / max |
|---|---:|---:|---:|---:|---|
| `open file explorer and open downloads` | 2 | 31.58 s | 22.59 s | 71% | 9.81 / 15.05 / 15.05 s (n=2) |
| `open calculator and calculate 12 + 8` (failed, hit step budget) | 20 | 318.74 s | 218.92 s | 69% | 7.25 / 26.10 / 28.37 s (n=20) |
| `open calculator and add 2 and 3` (Stage 0 instrumented check) | 8 | 49.14 s | 33.86 s | 69% | 3.19 / 11.44 / 11.44 s (n=8) |

Local work per step — wall time minus model time — is 1.9-5.0 s across those three runs. A hosted decision costs 2-8 s on its own, so tuning the local loop cannot reach the target. A decision path that does not wait on a hosted model is the only thing that can.

## 2. Live desktop runs

### 2.0 Synthetic before and after (27 December 2026)

Real task loop, guard and Azure gpt-4.1-mini against a drawn Calculator ("add 2 and 3"). No real desktop clicks, small samples. Real desktop results are in `docs/ENGINEERING_LOG.md`.

| Condition | Before the fixes | After |
|---|---|---|
| Unrelated corner changes every 1.5 s | 0/4, every plan rejected | 3/3, 18.5-22 s |
| Buttons shift while the model is thinking | 0/1, every plan rejected | 3/3, 26-31 s, only correct buttons |

**Start-up, `openai` package against `azure_http.py`.** Six runs each, alternating, on the same laptop. Each run did the real start-up work (warm-up, UI Automation, one screen capture that was discarded), then sent a blank image to Azure gpt-4.1-mini. The laptop was in use during some runs, which explains the spread.

| Median (range), seconds | `openai` package | `azure_http.py` |
|---|---|---|
| Launch to first decision | 15.2 (13.4-38.8) | 9.1 (7.3-12.1) |
| Of which waiting for the client | 8.4 (6.9-23.7) | 2.2 (1.3-3.9) |
| Later calls | about 2.4 | about 2.2 |

The small difference in later calls is within the noise.

### 2.1 All saved runs (24-25 December 2026)

The three runs below are not a success rate. `task_traces/` holds 40 live runs from these two days, before the 27 December fixes:

| Runs | Ended `done` | Hit the step limit | No recorded ending |
|---|---:|---:|---:|
| Calculator tasks (26) | 14 | 11 | 1 |
| Other tasks (14) | 7 | 6 | 1 |
| **All (40)** | **21** | **17** | **2** |

`done` means the agent's own verifier accepted it, not an independent check. Two of the calculator successes took no action, because an earlier `2 + 3 = 5` was still on screen.

Conditions for all three: Azure AI Foundry v1 Responses API, deployment `gpt-4.1-mini`, `TASK_SCREENSHOT_DETAIL=high`, `TASK_CAPTURE_WIDTH=1600`, `TASK_MAX_STEPS=20`, strict verifier enabled.

### Run 1 — `open file explorer and open downloads` (2026-12-24)

| Field | Value |
|---|---|
| Outcome | `done`, verified |
| Steps / calls | 2 steps, 2 step calls + 1 verify call |
| Wall time | 31.58 s |
| Model time | 22.59 s (71%) |
| Tokens | 12,057 total (11,788 in / 269 out): 3,561 + 4,583 step, 3,913 verify |
| Cached input tokens | 0 |
| Call latencies | 15.05 s and 4.58 s (step), 2.97 s (verify) |

Phases: setup 0.60, fresh observe 1.03, step model 19.63, stale check 0.05, action 0.07, settle 5.10, verify observe 1.91, verify model 2.97, overhead 0.23 s. Observation detail: fresh UIA 965.8 ms, capture + Set-of-Mark 60.1 ms; verify UIA 1,219.2 ms, capture + SoM 418.6 ms.

Caveat: the task started with File Explorer already one click from Downloads.

### Run 2 — `open calculator and calculate 12 + 8` (2026-12-24)

| Field | Value |
|---|---|
| Outcome | `max_steps` failure; verification never reached |
| Steps / calls | 20 steps, 20 step calls, 0 verify calls |
| Wall time | 318.74 s |
| Model time | 218.92 s (69%) |
| Tokens | 73,335 total (71,509 in / 1,826 out) |
| Cached input tokens | 0 |
| Call latencies | p50 7.25, p95 26.10, max 28.37 s (n=20) |

Phases: setup 0.87, fresh observe 7.88 (7 fresh, 13 reused), step model 218.92, stale check 10.97, action 2.03, settle 73.04, overhead 5.04 s.

Failure mode: repeated Start-menu grounding failures — invalid `E14` element IDs, clicks on the wrong pinned tiles, four stale-plan rejections that forced re-observation, one accidental Spades launch. This run is why the launch heuristic and the stale-plan tolerance exist.

### Run 3 — `open calculator and add 2 and 3` (2026-12-25, Stage 0 instrumented check)

| Field | Value |
|---|---|
| Outcome | `done`, verified |
| Steps / calls | 8 steps, 8 step calls + 1 verify call |
| Wall time | 49.14 s |
| Model time | 33.86 s (69%) |
| Tokens | 35,363 total (34,713 in / 650 out), 7,680 cached input |
| Call latencies | model p50 3.19, p95 11.44 s; whole step p50 5.44, p95 13.06 s |

Phases: setup 0.576, fresh observe 0.712, step model 33.864, stale check 0.448, action 1.100, settle 9.065, verify observe 0.724, verify model 2.503 s; accounted 48.992 s, overhead 0.148 s.

Startup: process to task accept 1.4956 s, queue 0.3 ms, TTFA 12.7723 s, first dispatch complete 12.8663 s, process to first action 14.2681 s. First call 11,444.5 ms = 4,683.0 ms cold client build off the event loop + 6,758.4 ms provider; later calls at most 1.2 ms of client wait.

This run used 8 steps against the 13-step calculator baseline, so the shorter wall time is not a speed claim about the Stage 0 changes.

## 3. Controlled probe

`experiments/latency_probe.py` builds a fixed 1600x1000 Start-menu-like screenshot, 18 UI elements and a realistic task prompt, then calls the model under different conditions. No desktop capture, no input, 3 reps per condition. Median call latency:

| Condition | `gpt-4.1-mini` | `gpt-5-nano` |
|---|---:|---:|
| baseline, high-detail 1600 px | 2.52 s (2.02-5.33) | 2.39 s (2.07-5.48) |
| fresh client, high-detail 1600 px | 2.54 s (1.89-2.61) | — |
| text-only decision, no screenshot | 1.77 s (1.44-1.83) | 2.08 s (1.58-2.41) |
| low-detail 1024 px | 2.21 s (1.58-2.56) | 1.88 s (1.81-2.35) |
| live element count, high detail | 3.20 s (3.06-3.94) | — |
| live element count and live screenshot size | 8.48 s (6.52-9.74) | — |
| long static prefix (cache probe) | 2.34 s (2.02-3.02) | — |

What it isolates: the decision call under controlled input size and detail. What it does not: real capture, UIA collection, real network conditions on a live run, or decision quality. `gpt-5-nano` was not faster than `gpt-4.1-mini` here, and the text-only decision saves roughly 0.7 s per call while removing the screenshot from the decision — neither changes the order of magnitude.

Sources: `experiments/results/ai41mini_fresh_r3.json`, `ai41mini_scale_r3.json`, `gpt5nano_fresh_r3.json`, `latency_20261224_234907.json`.

## 4. Local micro-benchmarks

`experiments/results/local_bench_20261224.json` (2880x1800 desktop, dxcam):

- Capture snapshot, median 74.77 ms (n=12; min 52.19, p90 144.67, max 211.39).
- 64x36 thumbnail from a captured frame: 33.5-45.0 ms median depending on path.
- Settle loop, by screen behaviour: idle 412.8 ms, caret blink 421.5 ms, 350 ms reaction then still 608.8 ms, permanently animated 1,578.1 ms (max budget).

`experiments/results/stage1_observer_bench_20261225.json`:

- Observer thread at 20 FPS active: 6.87% of one core, 16.0 FPS effective, 40 samples in 2.5 s.
- Idle at 5 FPS: 1.25% of one core, 5.2 FPS effective.
- Mean sample wall time 1.44 ms, 0 errors, 78 samples.
- Capture-only baseline for comparison: 214% of one core in the process.

## 5. What the numbers say

1. **Model time is the budget.** 69-71% of wall time in all three live runs, with per-step calls at p50 3.2-9.8 s and p95 up to 26.1 s.
2. **Local work is 1.9-5.0 s per step** (wall minus model), dominated by the settle loop and, on a fresh observation, the UIA snapshot.
3. **The cheapest measured decision is ~1.6 s** (text-only, synthetic). Nothing in the probe approaches 1 s, let alone the round trip plus execution.
4. **Variance is the other problem.** The same deployment produced calls from 2.0 s to 28.4 s within one day, so even a good median cannot be planned against.
5. **A failed loop is a latency problem too.** The 20-step failure cost roughly 6x the tokens and 10x the wall time of the successful two-step run.

What would change the result: a local decision path that returns an action in well under a second, and a step that does not re-observe the whole UI each turn. Neither is in this repo.

## 6. What these numbers do not show

- One sample per live task. These are baselines, not a benchmark suite with repetitions.
- Runs 1 and 2 show `cached_input_tokens=0`. Later runs did hit the cache: the median over the 369 step calls with saved metrics is about 1,280 of 4,039 input tokens.
- Large network variance on the measurement day.
- The probe uses a synthetic UI state and a fixed prompt; it measures the call, not decision quality.
- The offline simulation's 50 ms call latencies are simulated sleeps, not provider latency.

## 7. Reproduce

```powershell
# offline loop, no API key and no desktop
python agent.py --task "open notepad and type hello"

# test suite
python -m pytest tests -q

# controlled latency probe (synthetic UI, no desktop input)
python experiments/latency_probe.py --reps 3 --rounds 1 --model gpt-4.1-mini

# local capture and settle micro-benchmarks
python experiments/local_bench.py

# observer cost
python experiments/stage1_observer_bench.py

# one real task on a Windows desktop (moves the mouse and keyboard)
python agent.py --live --task "open file explorer and open downloads"
```
