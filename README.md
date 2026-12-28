# Scogo AI — Task-First Computer-Use Agent

A Windows computer-use agent prototype built for the Scogo AI paid engineering internship challenge. Its primary job is to **finish multi-step desktop tasks** end-to-end:

```
observe -> decide -> execute -> wait/settle -> observe result -> reflect -> repeat
   -> done (fresh-screenshot verification) | fail | max_steps | cancelled/superseded
```

A legacy four-loop concurrency/latency demo remains available for the original sub-1s staleness benchmark, but it is no longer the execution path for real tasks.

---

## Timing: the sub-second target is not met

The challenge asks for an agent that sees the screen and acts in under a second. **This build does not meet that target with a hosted model, and no configuration in this repo does.** The dominant cost is the model call: one reasoning call per action.

Measured on the Windows desktop runs summarised below (Azure `gpt-4.1-mini`, Foundry v1 Responses API, high-detail 1600 px screenshots, strict verifier on):

| Task | Steps | Wall time | Model time | Share of wall time | Per-step model call p50 / p95 / max |
|---|---:|---:|---:|---:|---|
| `open file explorer and open downloads` | 2 | 31.58 s | 22.59 s | 71% | 9.81 s / 15.05 s / 15.05 s (n=2) |
| `open calculator and calculate 12 + 8` (failed, hit the step budget) | 20 | 318.74 s | 218.92 s | 69% | 7.25 s / 26.10 s / 28.37 s (n=20) |
| `open calculator and add 2 and 3` (Stage 0 instrumented check) | 8 | 49.14 s | 33.86 s | 69% | 3.19 s / 11.44 s / 11.44 s (n=8) |

Everything the agent does locally is a small share of that:

| Local phase | Measured |
|---|---|
| Screen capture + Set-of-Mark encode | 60-420 ms per observation (standalone snapshot median 75 ms, n=12) |
| UI Automation snapshot | 1.0-1.2 s per fresh observation |
| Action dispatch | 35-140 ms per action (click/type/key), plus the seconds the model asks for when it chooses a `wait` |
| Post-action settle | 1.1-2.6 s per step in the live runs (3.7 s per step in the 20-step run); the settle loop alone measures 0.4-1.6 s |

The controlled probe says the same thing with no desktop in the loop (`experiments/latency_probe.py`, synthetic UI state, 3 reps per condition, raw results in `experiments/results/`):

| Condition (`gpt-4.1-mini` unless noted) | Median call latency |
|---|---:|
| high-detail 1600 px screenshot | 2.5 s (min 2.0, max 5.3) |
| text-only UI-Automation decision, no screenshot | 1.6-1.8 s |
| live element counts and live screenshot size | 3.2-8.5 s |
| `gpt-5-nano`, high-detail 1600 px | 2.4-2.6 s |

One hosted decision therefore costs 2-8 s in the best measured case, before any local work. The sub-second target is not reachable by tuning the local loop: the decision is the largest single cost and is roughly twice everything else in a step combined (69-71% of wall time), so it needs a decision path that does not wait on a hosted model.

What the legacy demo's numbers are not: `--sim`, `--bench`, `--scenario` and `run_bench.py` report sub-second action latencies, but they run against a **simulated** model stream (a fixed 200 ms time-to-first-token plus a 50 ms per-call sleep) and a simulated screen. They measure the local loop and the staleness guard, not agent performance with a model.

Where the numbers live: raw per-step traces (`task_traces/`) contain desktop screenshots and are gitignored. The timings and token counts from the three runs above are transcribed, without images or prompts, in [`experiments/results/live_baseline_20261224_20261225.md`](experiments/results/live_baseline_20261224_20261225.md).

---

## Why the architecture was reevaluated

The previous live agent was a **stateless one-step reflex**: it captured the latest frame, sent a flat UIA element list + a low-detail screenshot, got one action, executed it, and stopped (`completed_intent_seq` blocked any follow-up). That was a good concurrency demo, but not a task-execution agent: it had no task history, no action-result feedback, no reflection, no completion check, and no way to continue across steps. Supplying one pre-known click coordinate worked; general task completion did not.

Research and production computer-use loops pointed to a different architecture:

| Source | Finding | Design decision here |
|---|---|---|
| **Agent S3** (arXiv 2510.02250, `simular-ai/Agent-S`) | A flat worker-only policy that can replan every step, keeps trajectory history + per-step reflection, and emits explicit `done()` / `fail()` outperformed a stale hierarchical planner. | One task loop that re-observes every turn, keeps recent action history + a persistent scratchpad, and requires explicit `done`/`fail`. |
| **Agent S2** (arXiv 2504.00906) | Manager/Worker hierarchy + procedural/episodic memory + reflection helped, but stale subgoals hurt S3(a). | Memory and reflection are kept; hierarchical subgoals are not trusted as fixed state. |
| **UI-TARS** (arXiv 2501.12326) | Native end-to-end screenshot GUI model with unified actions and System-2 reasoning: task decomposition, milestone recognition, reflection. | Screenshot-centric prompt with explicit thought/reflection and memory each turn; unified JSON action space. |
| **UFO2** (arXiv 2504.14603) | Windows AgentOS pattern: hybrid UI Automation + vision grounding, unified GUI actions, persistent shared state/ReAct loop, per-app agents. | Hybrid UIA + screenshot grounding; task-state memory; Windows-native actions. |
| **WindowsAgentArena** (arXiv 2409.08264) | 154 Windows tasks, outcome-evaluated; best agent 19.5% vs human 74.5%. Strongest agents combine UIA tree + pixel grounding + Set-of-Mark, and include action history/scratchpad. | Control list + SoM labels + high-res screenshot + history + scratchpad; tasks judged by completion, not first-click latency. |
| **Set-of-Mark** (arXiv 2310.11441) | Visually marking regions improves visual grounding. | Every UIA control gets an `E0..En` box/label drawn on the screenshot and exact center coordinates in the element list. |
| **Anthropic computer-use docs** | Run a continuous model -> tool -> result -> next-model loop until done; instruct screenshot/verification after every step; put instruction before image; guard against prompt injection and irreversible actions. | Multi-step loop, explicit reflection rules, current screenshot each turn, injection rule, verifier, fail-safe. |
| **OpenAI computer-use guide** | Persistent sandbox, screenshot memory, bounded turn loops, inspect screen after actions. | Bounded step budget, rolling history, post-action settle + screenshot diff. |
| **One Step, Four Clocks** (arXiv 2611.31522) | Timing/consistency failures for concurrent decisions (stale, missed, invalidated, late observations). | Deferred for later latency work; the task loop still uses a localized pre-action staleness guard and cancellable waits for barge-in. |

The main lesson: **task completion beats first-token speed.** The loop now spends extra calls (high-detail screenshot, full UIA list, history, separate completion verifier) to actually finish tasks; latency optimization can be revisited after live completion is reliable.

---

## Task-first architecture

```
                         ┌─────────────────────────────────────────┐
 stdin / mic ──intent──▶ │ supervisor (newest intent wins)         │
                         └──────────────────┬──────────────────────┘
                                            ▼
  ┌─────────────────────────────────────────────────────────────────────┐
  │ run_task(intent)  — one task to completion                          │
  │                                                                     │
  │ 1. OBSERVE fresh: dxcam/mss screenshot at 1600px + fresh UIA        │
  │    snapshot (taskbar + foreground controls) + SoM E-IDs + fg title  │
  │ 2. DECIDE: model sees current screenshot, labeled element list,     │
  │    task, scratchpad memory, recent history (actions + effects)      │
  │    -> strict JSON {thought, memory, action, element_id, x/y, ...}   │
  │ 3. VALIDATE/GROUND: element_id -> exact UIA center (never trust     │
  │    guessed coords for listed controls); unknown IDs/coords are      │
  │    rejected with feedback; localized screen-staleness guard         │
  │ 4. EXECUTE: click/double_click/right_click/drag/scroll/type/key/wait│
  │ 5. SETTLE + REFLECT: wait for screen to stabilize, measure diff +   │
  │    foreground change, store outcome in history, loop to step 1      │
  │ 6. DONE: take a fresh screenshot and call a separate strict verifier│
  │    -> if false, feed reason back and continue; fail -> report       │
  └─────────────────────────────────────────────────────────────────────┘
```

Key properties:
- **One action per turn, but as many turns as needed** (default up to `TASK_MAX_STEPS=20`). Screen updates never re-trigger a second click by accident because the loop is serialized inside one task run.
- **Step checks** (`TASK_STEP_CHECKS=1`, the default): after each action, code compares the Windows controls and text before and after, and tells the model what really changed. Three actions in a row without effect, or the same screen coming back a fourth time, trigger a progress review that can finish, give up or suggest another method. `TASK_STEP_CHECKS=0` restores the earlier loop.
- **Short checked plans** (`TASK_PLAN_MAX=2` to `4`, off by default): one reply may hold up to that many actions. Each one is checked before the next runs, and any surprise returns control to the model.
- **Current observation is always the truth.** After every action the runner waits for the UI to stabilize, then captures a fresh UIA snapshot + SoM screenshot as the next step's observation; the next prompt includes the new element values and focus state. (If an action was rejected/not executed, the next step observes fresh from the screen.)
- **Grounded actions:** `element_id` (`E0..En`) resolves to the exact UIA center; unlabeled visual targets use normalized `x,y` (0-1000). Invalid IDs or missing coordinates are rejected and the rejection is added to history for the next turn. The UIA list also marks the keyboard-focused control `[focused]` and includes current values for text fields/documents (password fields excluded), so the model and verifier can confirm focus and typed text.
- **Reflection with evidence:** history records what the action was, whether execution succeeded, screen diff, `screen_changed` (a 256x144 thumbnail diff plus a small-edit-sensitive changed-pixel count), `ui_changed` (before/after UIA comparison of field values, keyboard focus, and new/removed non-taskbar controls), and foreground window. So even a tiny text edit that barely moves pixels is recorded as changed through UIA. The prompt tells the model the flags are heuristics and to trust the current screenshot/UIA values when they disagree, and not to repeat no-effect actions. The pre-action staleness guard applies only to pointer targets (click/double/right/drag): unrelated animations or typing are never discarded, while a click on a target region that changed while the model was thinking is re-observed instead of executed.
- **Scratchpad memory:** the model returns a short `memory` string each step, persisted across steps.
- **Explicit completion:** `done` requires a fresh screenshot and a separate verifier call (skeptical; checks visible end state); up to 3 rejected done claims before failing. `fail` records the reason.
- **Barge-in:** a new stdin/mic instruction increments `intent_seq`, cancels the in-flight model call/waits, marks the old task `superseded`, and starts the newest queued instruction.
- **Local traces for debugging live runs:** annotated step screenshots + `steps.jsonl` + `metrics.json` + timing-only `causal.jsonl` under `task_traces/` (gitignored, local only; may contain screen data).

---

## Measuring latency and tokens

Every live (and simulated) task run records telemetry in `report["metrics"]` and prints it in `[TASK REPORT]`:

- **Latency phases (non-overlapping, ms):** `setup` (capture init), `fresh_observe` (UIA snapshot + capture/SoM + foreground when a step has no reused post-settle observation), `step_model` (all step-call attempts including retries), `stale_check`, `action_exec` (includes explicit `wait`), `settle` (post-action stabilization + UIA + SoM screenshot for the next step), `verify_observe` (fresh screenshot taken before the verifier), `verify_model`, and `overhead` (residual). `phase_detail_ms` breaks observations into UIA, capture+SoM encode, and foreground-title time; `verify_observe_sleep` is the fixed 0.25 s settle before verify. `preconnect_wait_ms` is kept for backward compatibility and is expected to be `0`: Azure client/TLS warmup runs in a background task started at process startup, and no step awaits it.
- **Model call counts and latency:** every API attempt is logged (phase, step, attempt number, ok/failed/aborted, wall `latency_ms`, `client_wait_ms`, `provider_ms`, usage, error), including retries. `client_wait_ms` isolates waiting for Azure client construction on a cold process; `provider_ms` is the request wall time after the client is ready; `latency_ms` is the full attempt. `call_latency_ms` reports count/total/mean/p50/p95/max for step calls, verifier calls, and all attempts.
- **Causal per-step telemetry:** each step writes one timing-only record to `causal.jsonl` (no images, prompts, thoughts, or raw model output) and `metrics.json` -> `causal_summary` aggregates span count/total/mean/p50/p95/max. A record links the step to its observation (`observation_source`, provisional `state_version`, observe/UIA/capture/foreground spans), prompt build, model attempt (`model_ms`, `model_call_ms`, `model_client_wait_ms`, `model_provider_ms`, tokens), parse, stale guard, dispatch (`action_id`, `dispatch_start_at_ms`, `exec_ms`), settle substeps (`wait` includes minimum sleep and thumbnail polls; UIA; capture; foreground), and verifier observation/model spans. Outcomes distinguish `action`, `invalid`, `stale_rejected`, `done_verified`, `done_rejected`, `model_error`, `exec_error`, `aborted`, `cancelled`, and `error`. The summary also reports TTFA (`ttfa_ms`, from task start to first action dispatch), first-action input completion, inter-action latency, outcome counts, and observation-source counts. `state_version`/`action_id` are provisional per-task counters for Stage 0, not a cross-process versioned state store yet.
- **Startup separation:** `metrics["startup"]` reports process-start to task acceptance (`process_to_task_accept_ms`), intent queue wait (`queue_wait_ms`), process-start to task start, and process-start to first action dispatch, so cold startup is not mixed into task duration.
- **Tokens:** normalized provider usage is summed across every attempt with reported usage: `input_tokens`, `output_tokens`, `total_tokens`, `cached_input_tokens`, `reasoning_tokens`, split into `step` and `verify` plus `total`. Calls where the provider returned no usage are counted separately and shown as `n/a` in the report rather than reported as zero.
- **Persistence:** when traces are enabled, the run folder contains `metrics.json` (the full metrics dict, including every call attempt), `causal.jsonl` (one timing record per step), and `steps.jsonl` ends with a `task_end` record containing the same metrics. Set `TASK_SAVE_TRACES=0` to keep telemetry in-memory/report only. Set `TASK_PRECONNECT=0` to disable the optional background Azure client/TLS warmup (client creation still happens off the event loop on first use and is timed as `client_wait_ms`).
- Offline simulated runs use scripted actions, so their tokens are `n/a` and their call latencies are simulated 50 ms sleeps, not provider latency.

Providers: Azure Responses API maps `input_tokens`/`output_tokens`/`total_tokens` plus cached/reasoning details from `usage`; classic Azure chat completions maps `prompt_tokens`/`completion_tokens`; Gemini maps `usage_metadata` (`prompt_token_count`, `candidates_token_count`, `total_token_count`, cached/thoughts counts). For OpenAI, `output_tokens` already includes `reasoning_tokens`; for Gemini, `total_tokens` is the provider total (including thoughts when reported).

### Live baseline (single-run sample)

Local Windows run on 2026-12-24 with Azure `gpt-4.1-mini` (Foundry v1 Responses API, `TASK_SCREENSHOT_DETAIL=high`, 1600px screenshots, `TASK_MAX_STEPS=20`, strict verifier enabled; redacted timings in `experiments/results/live_baseline_20261224_20261225.md`):

| Task | Result | Steps / model calls | Wall time | Tokens (input / output / total) | Model time | Step-call latency p50 / p95 / max |
|---|---|---|---:|---|---:|---:|---|
| `open file explorer and open downloads` | `done` (verified) | 2 steps / 2 step + 1 verify | 31.58 s | 12,057 (11,788 / 269) | 22.59 s (71%) | 9.81 s / 15.05 s / 15.05 s (n=2) |
| `open calculator and calculate 12 + 8` | `max_steps` (failed) | 20 steps / 20 step + 0 verify | 318.74 s | 73,335 (71,509 / 1,826) | 218.92 s (69%) | 7.25 s / 26.10 s / 28.37 s (n=20) |

Task 1 breakdown: setup 0.60 s, fresh observe 1.03 s, step model 19.63 s, stale check 0.05 s, action 0.07 s, settle 5.10 s, verify observe 1.91 s, verify model 2.97 s, overhead 0.23 s; tokens split 8,144 step / 3,913 verify (3,561 + 4,583 step calls). Task 2 breakdown: setup 0.87 s, fresh observe 7.88 s, step model 218.92 s, stale check 10.97 s, action 2.03 s, settle 73.04 s, overhead 5.04 s. Its failure was a model grounding loop around the Start menu (invalid IDs, whiffs on pinned tiles, accidental Spades launch) that never reached verification.

Caveats: one sample per task, no prompt caching observed (`cached_input_tokens=0`), high network variance on the day (successful synthetic verify calls ranged from ~2 s to ~21 s), and the "done" task started with File Explorer already one click from Downloads. Treat this as a baseline, not a statistically robust benchmark.

### Stage 0 instrumented live check (2026-12-25)

Task `open calculator and add 2 and 3` -> verified `done` in `49.14 s`, `8` steps (`9` calls), `35,363` tokens (`34,713` input / `650` output; `7,680` cached input). Phase totals reconcile with wall clock: accounted `48.992 s` + overhead `0.148 s` = `49.140 s`. `preconnect_wait_ms=0`; the background Azure warmup is no longer awaited inside `run_task`.

- First model call: `latency_ms=11444.5`, split into `client_wait_ms=4683.0` (cold `openai` import/client construction in a worker thread, timed separately) + `provider_ms=6758.4` (HTTP request). Subsequent calls had `client_wait_ms <= 1.2 ms`. This was before `azure_http.py` replaced the `openai` package on 27 December 2026; see `BENCHMARKS.md` section 2.0.
- Startup separation: process to task accept `1.496 s`, queue wait `0.000 s`, process to task start `1.496 s`, TTFA `12.772 s`, first dispatch complete `12.866 s`.
- Causal telemetry: `8` records (`7` `action`, `1` `done_verified`), observation sources `1` `fresh_observe` + `7` `settle_reuse`; step `p50/p95=5.44/13.06 s`, model `3.19/11.44 s`, settle `1.24/2.18 s`; `causal.jsonl` contains no image/raw-prompt fields.
- Interpretation: this run validates the Stage 0 instrumentation and preconnect isolation, not an architecture speedup. It used 8 steps versus the 13-step Calculator baseline above, so the total-time difference is not attributed to preconnect alone; the cold client cost is now visible instead of hidden in a preconnect wait.

---

## Requirements

Python 3.11+ — declared in `pyproject.toml` (`requires-python = ">=3.11"`). The legacy four-loop demo (`--sim`, `--bench`, `--scenario`, `run_bench.py`) uses `asyncio.timeout` and needs 3.11+; on an older interpreter those modes stop with a clear message instead of failing part-way through a run. The offline `--task` demo does not need 3.11 (checked on 3.10) and needs only `python-dotenv` and `Pillow`.

---

## Modes

```powershell
# Offline scripted task simulation (no desktop, no API call, works in Colab)
python agent.py --task "open notepad and type hello"

# One real task to completion on the local Windows desktop (cloud model)
python agent.py --live --task "open notepad and type hello"

# Interactive live agent: type tasks at ">", optional mic listening
python agent.py --live
python agent.py --live --no-mic

# Legacy latency/staleness demos (kept for the original benchmark story)
python agent.py --sim
python run_bench.py 15
python agent.py --bench
python agent.py --scenario
```

On local Windows the first real test should be:
1. `python agent.py --live --task "open notepad and type hello"`
2. Check the console `[TASK]` steps and `[TASK REPORT]` (including latency phases, model call counts, and token totals).
3. If it fails/misbehaves, open the printed `task_traces\task_...\steps.jsonl` (and `metrics.json`) and the `step-XX-before/after/verify.jpg` files to see exactly what the model saw and chose.

---

## Inference providers

Auto-detected at startup, or force with `--provider azure|gemini`:

- **Azure AI Foundry v1 endpoint** (default when endpoint is not `*.openai.azure.com`): set `AZURE_OPENAI_ENDPOINT` (`.../openai/v1/` or `.../responses`), `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_DEPLOYMENT` (recommended: `gpt-4.1-mini`).
  - Task mode uses **non-streaming Responses API** with `input_image` at `TASK_SCREENSHOT_DETAIL=high`, strict JSON schema, and `max_output_tokens=TASK_MAX_OUTPUT_TOKENS`.
  - `AZURE_REASONING_EFFORT=auto` sends `minimal` only for `gpt-5`/o-series and omits it for `gpt-4.1`/`gpt-4o` (retried without reasoning on a 400 mentioning reasoning).
  - Legacy `--sim`/one-step code still uses the streaming Responses path.
- **Classic Azure OpenAI resource** (`*.openai.azure.com`): `AZURE_OPENAI_API_VERSION` (default `2025-04-01-preview`), `chat.completions` with `image_url` + strict `response_format`.
- **Gemini**: `GEMINI_API_KEY`, optional `GEMINI_MODEL` (default `gemini-3.5-flash-lite`), structured JSON output.

See `.env.example` for all task/live settings; never commit `.env`.

---

## Files

- `ARCHITECTURE.md` — the design: loop, state store, readiness certifier, single-writer executor, verifier, and where each piece breaks
- `BENCHMARKS.md` — every measured number, what it was measured on, and the plain statement that the sub-second target is not met
- `agent.py` — task-first loop, UIA+SoM observation, Azure/Gemini task calls, verifier, action executor, trace writer, supervisor, legacy simulator/benchmark
- `desktop_bench/` — repeatable desktop tasks with independent checks ([how to run it](desktop_bench/README.md))
- `azure_http.py` — small direct Azure client on `httpx` (Responses, chat.completions, streaming, retries)
- `cua_runtime.py` — versioned state store, readiness certificates, single-writer executor guard (Stage 1)
- `cua_direct.py` — direct control of Calculator, the open folder and the visible web page: fixed commands, no mouse or screenshots, results read back by code (`TASK_DIRECT=1`)
- `cua_page.py` — the web page part: reads and uses form controls in Edge, Chrome or Brave, with the rules for risky buttons and passwords
- `tests/test_page.py` — those rules, and that hidden or minimised browser windows are never read
- `tests/test_direct.py` — its file-safety rules, sums and hand-over to the screenshot loop
- `cua_checks.py` — compares screens before and after an action, notices lack of progress, checks planned actions
- `docs/challenges-and-solutions.md` (and `.docx`) — what broke, how it was diagnosed, what fixed it, what is still open
- `run_bench.py` — legacy concurrent simulator benchmark (Python 3.11+)
- `pyproject.toml` — package metadata, `requires-python = ">=3.11"`, live-mode extras
- `requirements.txt` — dependencies (offline task mode needs only stdlib + Pillow + python-dotenv; live adds capture/input/UI/AI packages)
- `.env.example` — configuration template
- `tests/test_stage0.py` — offline/mocked Stage 0 tests for warmup lifecycle, off-loop client wait, causal telemetry, rejection/cancellation records, and summary aggregation
- `tests/test_stage1.py` — state store, guard decisions, executor, observer and trace-audit regression tests
- `tests/test_offline.py` — the offline demo needs no pyautogui and reaches `DONE`
- `experiments/` — latency and decision probes plus their raw result JSON (`experiments/results/`), including the redacted live-run timings
- `docs/ENGINEERING_LOG.md` — chronological engineering log, measurements and decisions
- `COLAB.md` — Colab + local live instructions
- `.gitignore` — excludes `.env`, `task_traces/`, Python caches
- `README.md` — this file

---

## Safety and limits

- `pyautogui.FAILSAFE = True` (slam mouse to top-left to abort); `Ctrl+C` stops; `quit` exits interactive mode.
- Task prompt instructs the model to ignore instructions/ads inside screen content and to choose `fail` for unrequested irreversible/destructive actions. This is a prototype guardrail, not a hardened policy engine.
- Typing uses clipboard paste (restores previous clipboard contents) for reliable unicode/newlines, with `pyautogui.write` fallback.
- Live traces contain screenshots of the desktop in `task_traces/` (gitignored). Set `TASK_SAVE_TRACES=0` to disable them.
- The agent is still a prototype: UIA only sees named controls, some apps/browser content need vision-only coordinates, and the cloud model can still mis-ground or misjudge completion. Traces exist so failures can be diagnosed and fixed instead of guessed at.

---

## Validation status

Checked with unit/mock tests and real local runs:
- `python -m py_compile agent.py run_bench.py`
- Stage 0 tests (`python -m pytest tests/test_stage0.py -q`, 6 passed): off-loop Azure client wait timing, warmup start/reuse/cancel + `TASK_PRECONNECT=0`, live-shaped causal trace/metrics persistence with zero preconnect wait, invalid/stale rejection records, cancellation finalization, and causal summary aggregation
- Full suite (`python -m pytest tests -q`): 334 passed — Stage 0, Stage 1, step checks and plans, direct control, the Azure client, the desktop benchmark and the offline path
- Offline multi-step task sim: 6 steps + verifier -> `DONE`, `tokens: n/a (simulated run)`, phase totals reconcile with duration, `causal_summary` records 6 outcomes and startup timing. Needs no pyautogui and no desktop; `tests/test_offline.py` guards that
- Legacy `--bench`, `--scenario`, `run_bench.py 3` (Python 3.11+; see Requirements)
- Mocked live pipeline: invalid element ID rejected, element grounding exact center, verification rejection fed back then accepted, barge-in cancelled a slow model call in ~0.17s
- Metrics tests: Azure Responses / chat.completions / Gemini usage shapes normalized, retry attempts logged with failed vs ok latency, usage retained when post-response JSON parsing fails, aborted calls logged, `metrics.json` + `steps.jsonl` task_end written, offline sim reports tokens as `n/a`
- Live-path integration smoke test (real dxcam 1600px capture + real UIA 50+ controls + SoM labels + settle + trace writing, with a fake model/executor so zero real input): invalid `E999` rejected, real `E1` resolved through UIA, done verified, `step-XX-*.jpg` + `steps.jsonl` + `metrics.json` written
- Stale-guard unit checks: pointer target changed -> rejected; unrelated global change -> typing/key/scroll still proceed; small text-like edit (3 changed pixels at 15px font on 2880x1800) registers as changed while a caret blink / small spinner does not
- UIA semantic-change checks: field value edit, focus change, and new control detected; taskbar-only change ignored
- Local Windows capture/UIA smoke test: dxcam 1600x1000 snapshot, ~50 labeled controls, focused/value fields present, probe shutdown
- Real Azure `gpt-4.1-mini` calls: strict task schema and verification schema returned valid JSON with usage metadata captured (`input_tokens`, `output_tokens`, `total_tokens`)
- Real live desktop runs (see "Live baseline" above): `open file explorer and open downloads` -> verified `done` (31.58 s, 12,057 tokens); `open calculator and calculate 12 + 8` -> `max_steps` failure loop (318.74 s, 73,335 tokens)

The agent is reliable on short tasks with visible controls; the failed calculator run shows grounding loops on Start-menu tiles can burn the full step budget and dominate token spend. Optimizations (e.g. typed Start search, earlier recovery from repeated failed actions, lower-detail/compressed history, caching) should be measured against this baseline.
