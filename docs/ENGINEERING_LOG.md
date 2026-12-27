# Engineering Log — Scogo AI Computer-Use Agent

Living record of what was built, what broke, how it was diagnosed, what we measured, and what we decided.
Update this file whenever a significant experiment, fix, or architecture decision happens.

- **Project folder:** `C:\Users\cpoth\Desktop\scogo-ai-agent` (local, not a git repo)
- **Challenge:** Scogo AI paid engineering internship — computer-use agent prototype
- **Hardware constraint:** local Windows CPU/desktop + Google Colab free tier (no local GPU); real grounding/task reasoning uses cloud inference
- **Primary execution path:** task-first closed-loop agent in `agent.py` (`--live`, `--task`)
- **Legacy path (kept only as a demo):** four-loop concurrency/staleness simulator (`--sim`, `--bench`, `--scenario`, `run_bench.py`)

---

## 1. Chronological history

### 1.1 Original prototype and why it was replaced

The first version was a **stateless one-step reflex** built as four concurrent async loops (Observe / Listen / Infer / Execute) over a shared `Bus`:

- Observe captured frames at ~30 FPS; Listen produced speech/text intents; Infer streamed one command from a cloud VLM; Execute validated command freshness against frame/intent sequence numbers and clicked.
- It demonstrated a concurrency/staleness story (`completed_intent_seq` blocked follow-up actions), and it could perform a single pre-known click.
- It could not complete a general multi-step task: no task history, no reflection on what the last action actually did, no scratchpad, no completion check, no loop continuation. The LMS/benchmark story was about first-action latency, not task completion.

**Decision:** keep the four-loop code for the legacy benchmark, but build a separate task-first loop as the real execution path.

### 1.2 Architecture research (task-first)

Read and applied ideas from GUI-agent literature and vendor guides:

| Source | Idea used |
|---|---|
| Agent S3 (arXiv 2510.02250) | Flat worker-only loop that re-observes every step, keeps trajectory history/reflection, emits explicit `done`/`fail`. |
| Agent S2 (arXiv 2504.00906) | Memory + reflection; avoid trusting stale hierarchical subgoals. |
| UI-TARS (arXiv 2501.12326) | Screenshot-centric unified action space + deliberate reflection/milestone reasoning. |
| UFO2 (arXiv 2504.14603) | Windows-native hybrid UIA + vision grounding, shared state/ReAct loop. |
| WindowsAgentArena (arXiv 2409.08264) | Windows tasks are hard; strongest agents combine UIA tree + pixel grounding + Set-of-Mark, with history/scratchpad. |
| Set-of-Mark (arXiv 2310.11441) | Draw labeled boxes on UI controls to improve visual grounding. |
| One Step, Four Clocks (arXiv 2611.31522) | Interface changes while the model is thinking cause stale/missed/invalidated/late actions; motivates localized staleness guard and later latency work. |
| Anthropic / OpenAI computer-use guidance | Tight observe → act → inspect loop, screenshot-based verification, prompt-injection warning, irreversible-action caution, bounded steps. |

### 1.3 Task-first implementation

Implemented in `agent.py`:

- **`run_task(intent, provider, sim)`** — one loop:
  1. **Observe fresh**: high-res screenshot (dxcam 60 FPS + OpenCV fast path at `TASK_CAPTURE_WIDTH=1600`; `mss` fallback), UIA snapshot of taskbar + foreground controls, Set-of-Mark green boxes + `E0..En` labels drawn on the screenshot, foreground window title.
  2. **Decide**: strict-JSON model call (non-streaming) returning `{thought, memory, action, element_id, x, y, end_x, end_y, text, amount, seconds}`. Prompt includes task, step number, foreground title, screenshot dimensions, scratchpad memory, recent history, and labeled UIA element list with exact normalized centers, focus marker, and values.
  3. **Validate/ground**: `element_id` resolves to the exact UIA center; invalid IDs/coordinates are rejected (not executed) and fed back into history. Normalized coordinates 0–1000 for unlabeled targets.
  4. **Staleness guard**: before a pointer action (click/double/right/drag), compare the target region/thumbnail from decision time with the current screen. If the target region changed, discard and re-observe instead of clicking stale coordinates. Typing/key/scroll are never dropped due to unrelated motion.
  5. **Execute**: click / double-click / right-click / drag / scroll / type / key / wait via pyautogui; clipboard-paste typing with restore (unicode/newline safe) and `pyautogui.write` fallback.
  6. **Settle + reflect**: wait for UI stabilization via thumbnail stability loop (`TASK_SETTLE_MIN`/`MAX`/`POLL`/`EPS`), capture next fresh UIA + screenshot, compare before/after using thumbnail diff, changed-pixel count (sensitive to small text edits), UIA semantic change (values/focus/non-taskbar controls), and foreground title change. Store result in history.
  7. **Repeat** until `done` / `fail` / `max_steps` / cancelled / superseded.
- **Pending observation reuse**: the post-settle observation (elements + screenshot) becomes the next step's observation, avoiding a second capture cycle between steps.
- **Strict completion verification**: `done` triggers a fresh 0.25 s settle, fresh UIA snapshot + screenshot, and a separate skeptical verifier call with its own schema (`{verified, reason}`). Rejections feed the reason back into the loop (up to `TASK_MAX_DONE_CLAIMS=3`).
- **Barge-in**: new stdin/mic intent increments `intent_seq`, cancels in-flight model/waits, marks old task `superseded`, starts the newest task.
- **Local traces**: `task_traces/task_<timestamp>_<id>/` with `step-XX-before.jpg`, `after.jpg`, `verify.jpg`, `steps.jsonl`, and (added later) `metrics.json`. Gitignored because traces can contain private screen data.
- **Modes/CLI**: `--task` offline scripted simulation; `--live --task` one real task on Windows; interactive `--live [--no-mic]`; legacy `--sim`, `--bench`, `--scenario`, `run_bench.py`.

### 1.4 Bugs found during live testing and fixes

| Symptom | Root cause | Fix / method |
|---|---|---|
| First step sometimes had zero UIA elements | `_ui_task_snapshot` waited for the probe thread's first completion only briefly / raced cold COM init (~1 s). | Wait for `_ui_probe_alive` or failure before setting refresh request; extend refresh deadline. |
| Typing a key while unrelated animation moved on screen got dropped as "stale" | Staleness guard applied global thumbnail diff to every action. | Restrict guard to pointer actions and compare target region (drag checks both ends); typing/key/scroll proceed. |
| Small text edits (e.g., typing in Notepad) could read as "no change" | 256×144 thumbnail average diff misses tiny edits. | Add changed-pixel count check at lower min-diff, plus UIA value/focus comparison (`ui_changed`) and foreground change; `changed` is OR of these signals. |
| Double observation per step wasted time | Step loop always re-observed after settle. | Reuse the settled observation as `pending_obs` for the next step; fresh observe only after invalid/stale/rejected actions. |
| Mocked live loop broke after metrics change | Test fake model signature did not accept the new `call_meta` keyword. | Updated fakes in temp tests; documented `call_meta` signature change. |
| Async fake UIA probe failed in test | Test defined `async def fake_ui_snapshot` but production calls it synchronously via `asyncio.to_thread`. | Changed fake to sync function. |
| Metrics abort-check test failed | Test referenced stale `intent.seq` after intent was updated. | Used the second intent's sequence and re-ran. |
| Traces' `exec_ms` included settle wait | Timer started before execution and stopped after settle. | Measure `exec_ms` around action execution only; separate `settle` phase timer. |

### 1.5 Validation methods and what passed

Because live runs move the real mouse/keyboard and upload the desktop, validation is layered:

1. **Static check**: `python -m py_compile agent.py run_bench.py`.
2. **Offline scripted simulation** (`python agent.py --task "open notepad and type hello"`): no API/desktop; 6 scripted steps + verifier reach `DONE`; exercises the full loop, schema parsing, settle/sim state, history, trace/report, metrics phase reconciliation.
3. **Legacy checks**: `--bench`, `--scenario`, `run_bench.py 3` to ensure the old concurrency demo still runs.
4. **Mocked live-loop test** (`test_mock_live.py` in temp dir): monkeypatched model/executor; verifies invalid `E99` rejection, exact UIA center grounding, verifier rejection fed back then accepted, barge-in cancelling an in-flight slow model call (~0.17 s), trace/metrics writing. Zero real desktop input.
5. **Live-path integration smoke test** (`test_live_integration.py`): real dxcam capture at 1600 px, real UIA probe (50–90 controls), SoM labels, settle, trace writing, but fake model + fake executor so no real mouse/keyboard events. Confirms capture/UIA/capture wiring end-to-end on the actual Windows machine.
6. **Targeted unit checks**:
   - Staleness guard: target-region change rejected; unrelated global motion doesn't block typing/key/scroll; tiny text-like edit detectable; caret blink/small spinner not treated as a meaningful change.
   - UIA semantic change: field value edit, focus change, new control detected; taskbar-only change ignored.
   - Capture/UIA smoke test: dxcam snapshot 1600×1000, labeled controls, focused/value fields, probe shutdown.
   - Metrics unit tests (`test_metrics.py`): Azure Responses / chat.completions / Gemini usage shapes normalized; retries logged with failed/ok latency; usage retained when JSON parse fails after response; aborted attempts logged; `metrics.json` + `task_end` written; offline sim tokens reported as `n/a` not zero.
7. **Real Azure synthetic call**: real `gpt-4.1-mini` strict schema + verifier responses with usage metadata.
8. **Real live desktop runs** (see measurements below). Real mouse/keyboard side effects; run intentionally, one task at a time.

> Security hygiene: `.env` is never printed/committed; `.gitignore` excludes `.env`, `task_traces/`, caches. An old exposed Gemini key must be revoked at Google AI Studio; do not reuse it.

---

## 2. Instrumentation for latency and token spend

Added to `agent.py` before any optimization:

- **Per-attempt call log**: every `_ask_json` attempt (success, failure, timeout, abort, simulated) records phase (`step`/`verify`), step, attempt, ok/aborted, wall `latency_ms`, normalized `usage`, `model`, `api`, error. `_call_model_json` accepts `call_meta` and populates model/api/usage even if JSON parsing later fails.
- **Token normalization** (`_extract_token_usage`):
  - Azure Responses: `input_tokens`, `output_tokens`, `total_tokens`, `input_tokens_details.cached_tokens`, `output_tokens_details.reasoning_tokens`.
  - Azure chat.completions: `prompt_tokens`, `completion_tokens`, `total_tokens`, cached/reasoning detail fields.
  - Gemini: `usage_metadata.prompt_token_count`, `candidates_token_count`, `total_token_count`, `cached_content_token_count`, `thoughts_token_count`.
  - Missing usage → `None`; report shows `n/a` and counts reported vs unreported calls rather than assuming 0.
- **Non-overlapping phase timers**: `setup`, `fresh_observe`, `step_model`, `stale_check`, `action_exec`, `settle`, `verify_observe`, `verify_model`; `overhead = duration - accounted`. `phase_detail_ms` breaks observations into UIA, capture+SoM encode, foreground title, verify sleep.
- **Aggregates**: step vs verify vs total tokens; call counts/retries; call latency count/total/mean/p50/p95/max for step, verify, all.
- **Outputs**: `[TASK REPORT]` lines, `report["metrics"]`, `metrics.json` in trace dir, `task_end` record in `steps.jsonl`.
- **Tests**: metrics unit/abort/retry tests; fixed fake signatures. Compile + offline sim + live integration re-checked.

### 2.1 Real baseline measurements (2026-12-24, Azure `gpt-4.1-mini`, Responses API, high-detail 1600 px, verifier on)

| Task | Outcome | Steps / calls | Wall time | Tokens in/out/total | Model time | Step-call latency p50 / p95 / max |
|---|---|---|---:|---|---:|---|
| `open file explorer and open downloads` | `done` verified | 2 steps; 2 step + 1 verify | 31.58 s | 11,788 / 269 / 12,057 | 22.59 s (71%) | 9.81 s / 15.05 s / 15.05 s (n=2) |
| `open calculator and calculate 12 + 8` | `max_steps` failure loop | 20 steps; 20 step + 0 verify | 318.74 s | 71,509 / 1,826 / 73,335 | 218.92 s (69%) | 7.25 s / 26.10 s / 28.37 s (n=20) |

Task 1 trace `task_traces/task_20261224_220403_43010`:
- Phases: setup 0.60 s, fresh observe 1.03 s, step model 19.63 s, stale check 0.05 s, action 0.07 s, settle 5.10 s, verify observe 1.91 s, verify model 2.97 s, overhead 0.23 s.
- Tokens: step calls 3,561 + 4,583 = 8,144; verify 3,913. Average ~4,019 tokens/call. No cached tokens reported (`cached_input_tokens=0`).
- Observation detail: fresh UIA 965.8 ms, capture+SoM 60.1 ms, fg 1.0 ms; verify sleep 269.2 ms, UIA 1,219.2 ms, capture+SoM 418.6 ms, fg 0.9 ms.
- Call latencies: 15.05 s, 4.58 s (step); 2.97 s (verify).

Task 2 trace `task_traces/task_20261224_220514_14481`:
- Phases: setup 0.87 s, fresh observe 7.88 s (7 fresh; 13 reused), step model 218.92 s, stale check 10.97 s, action 2.03 s, settle 73.04 s, overhead 5.04 s.
- Tokens/call: min 2,822, mean 3,667, max 5,444; 20/20 calls reported usage; no cache hits.
- Failure mode: repeated Start-menu grounding failures — invalid `E14` IDs, clicks on wrong pinned tiles, stale-plan rejections (4 re-observes), accidental Spades launch. Never reached Calculator or verifier.

### 2.2 Findings from the baseline

1. **Model inference dominates wall time (~70%)** with extremely high variance (2.97 s to 28.4 s on the same deployment).
2. **Input tokens are ~97.5% of spend**; output tokens are tiny (50–150 per step). Token cost scales with repeated large prompt + high-detail screenshot; failure loops cost ~6× tokens and ~10× wall time vs the successful run.
3. **Observations are the second-largest controllable local cost**: UIA refresh ~1.0–1.2 s per fresh snapshot; settle averaged ~3.65 s/step in the 20-step run (max settle budget 2.5 s + UIA + capture), likely because the stability loop burns until max wait on tiny animations/clock/caret changes; verify observation 1.91 s.
4. **No prompt caching hits** were reported despite large repeated static instructions.
5. **First-call network setup is expensive on this machine**: DNS ~186 ms, TCP ~126 ms, TLS ~1.24 s; connection reuse matters.
6. **A failed loop is a latency problem too**: a model that mis-grounds tiles can burn the full step budget. Better grounding/policy and loop-break heuristics matter as much as raw per-call speed.
7. Caveats: one sample per task; successful task started with File Explorer already one click from Downloads; network variance was large that day; single deployment tested.

---

## 3. Methods / engineering playbook used so far

- **Measure before optimizing**: added non-overlapping phase timers + per-attempt call logs + token normalization before touching latency paths.
- **Persist raw evidence**: traces (`steps.jsonl`, screenshots, `metrics.json`) so failures are diagnosed from the actual screen/prompt/action, not guessed.
- **Separate "safe" validation layers**: offline scripted sim → mocked live loop → real capture/UIA with fake executor → real API synthetic call → intentional real desktop runs. Only the last one moves the mouse/keyboard.
- **Controlled A/B probes**: hold UI state/prompt constant across conditions; rotate condition order across rounds to spread network variance; log provider-reported usage alongside wall latency.
- **Deployment discovery instead of assumption**: probe likely deployment names on the same endpoint (404 is fast/cheap) rather than assuming only `gpt-4.1-mini` exists.
- **Fix root causes using traces**: e.g., stale typing came from global diff; cold-start UIA came from a thread race; settle cost visible in phase data.
- **Keep fallback paths neutral**: scripted sim and legacy bench must keep working while the live task path changes.

---

## 4. Latency investigation (in progress)

Question from user: per-step latency (~10–20 s) is too high; explore deep latency reductions, including whether to shift from a VLM to a text/decision model.

`experiments/latency_probe.py` is the reproducible synthetic probe; its raw results are in `experiments/results/` and the summary is in §11.

### 4.1 Deployment inventory (same Foundry endpoint)

Probed with tiny requests:

| Deployment name | Available? | Note |
|---|---|---|
| `gpt-4.1-mini` | Yes | Current default; 25-token trivial call took 12.0 s during probe (high variance) |
| `gpt-5-nano` | Yes | Responded in 1.28 s for tiny request (output truncated by 20-token cap; needs proper test) |
| `gpt-4.1-nano`, `gpt-4o-mini`, `gpt-4.1`, `gpt-5-mini`, `o4-mini` | No | `DeploymentNotFound` 404 |

Implication: we can test a reasoning-capable smaller model (`gpt-5-nano`) without changing infrastructure; no other deployment names are available unless added in Azure.

### 4.2 Network path measurements

- DNS resolution ~186 ms; TCP connect ~126 ms; TLS handshake ~1.24 s in one sample; endpoint IP `20.74.197.139`.
- Client connection reuse is important (first call pays handshake; subsequent calls reuse AsyncOpenAI/httpx connection). Preconnect at task setup is a candidate optimization.

### 4.3 Controlled probe (synthetic UI state, no real desktop capture/input)

`experiments/latency_probe.py` builds a fixed 1600×1000 Start-menu-like screenshot + 18 UIA elements + a realistic task prompt, then calls the model under variants: high-detail 1600/1024/800 px, low-detail 1600/1024, text-only UIA decision, compact low-detail prompt, streaming Responses, chat.completions, and long-prefix caching. Results are in `experiments/results/` (raw JSON, 3 reps per condition) and summarised in §11. On `gpt-4.1-mini` a high-detail 1600 px decision had a median of 2.5 s, the text-only decision 1.6-1.8 s, and live element counts with live screenshot size 3.2-8.5 s; `gpt-5-nano` was not faster (2.4-2.6 s median). No variant reached the sub-second budget.

---

## 5. Decisions log

| Decision | Status | Rationale |
|---|---|---|
| Replace one-step reflex with task-first loop as real path | Accepted / done | Completion requires history, reflection, verification, multi-step continuation. |
| Keep legacy 4-loop demo only for original benchmark story | Accepted / done | Preserves earlier work without confusing execution path. |
| Ground on UIA element centers + SoM, vision coordinates fallback | Accepted / done | UIA is more reliable than raw pixel guessing; list also gives values/focus for verification. |
| Strict verifier on fresh screenshot before `done` | Accepted / done | Prevents false completion claims; one extra call only on done. |
| Localized stale guard for pointer actions only | Accepted / done | Avoids dropping typing on unrelated motion; prevents stale clicks. |
| Instrument latency/tokens before optimizing | Accepted / done | Baseline shows model dominance, observation cost, loop-cost risk. |
| Switch model to `gpt-5-nano` / text-first decision / low detail | Measured, not adopted | `gpt-5-nano` was not faster (2.4-2.6 s median vs 2.5 s for `gpt-4.1-mini`), and the text-only decision saves ~0.7 s per call while dropping the screenshot from the decision. Neither changes the order of magnitude; see §11. |

## 6. Open questions

1. How much of per-call latency is image prefill (high detail), prompt size, server queueing, output decoding, or network? (controlled probe)
2. Is `gpt-5-nano` faster/sufficiently capable on the same tasks, and what reasoning effort/token budget is needed?
3. Can a text-only UIA decision call replace most screenshots, with VLM fallback only when UIA is missing/ambiguous? Does decision quality hold?
4. Can prompt caching be enabled/verified by separating a static instruction prefix? Size of savings?
5. How much local time can be removed from UIA refresh, settle waiting, verify observation, and connection setup without hurting reliability?
6. Is a small specialized model (UI-TARS / OS-Atlas / Qwen-VL / OmniParser + small LLM) worth hosting on Colab free T4 or is cloud small-model routing better? (research + constraints)
7. How to break failure loops earlier (e.g., repeated no-effect action detection, invalid-ID escalation, typed Start search policy, per-step latency budget)?

---

## 7. Reproduce / inspect

```powershell
# safe offline loop
python agent.py --task "open notepad and type hello"

# compile
python -m py_compile agent.py run_bench.py

# controlled latency probe (synthetic; no desktop input)
python experiments/latency_probe.py --reps 3 --rounds 1 --model gpt-4.1-mini
python experiments/latency_probe.py --reps 3 --rounds 1 --model gpt-5-nano

# real live task (moves mouse/keyboard!)
python agent.py --live --task "open file explorer and open downloads"
```

Trace folders contain `steps.jsonl`, `metrics.json`, and step JPEGs under `task_traces/` (local only, gitignored).

---

## 8. Stage 0 implementation — preconnect isolation and causal telemetry (2026-12-25)

### Changes in `agent.py`

- **Preconnect isolation:** added `_azure_warmup_timed`, `_start_azure_warmup`, and `_reap_azure_warmup`; `main()` starts the optional background warmup after provider configuration (with `TASK_PRECONNECT=1`) and cancels/awaits it on shutdown. `run_task` no longer creates or awaits a preconnect task, and `preconnect_wait_ms` is retained in `phase_detail_ms` as `0.0` for compatibility.
- **Non-blocking client readiness:** `_call_model_json` obtains the Azure client via `await asyncio.to_thread(_get_azure_client)` and records `client_wait_ms`; `provider_ms` measures only the provider request (`wait_for(call())`), and `latency_ms` remains the full attempt. Initialization is never performed on the event loop.
- **Per-step causal telemetry:** `_TaskTrace` writes timing-only `causal.jsonl` (no images/prompts/thoughts/raw output); `_build_task_metrics` adds `causal_summary` and `startup`. Each step record links observation source + provisional `state_version`, observe/UIA/capture/foreground spans, prompt build, model call/client-wait/provider/token usage, parse, stale check, dispatch (`action_id`, `dispatch_start_at_ms`, `exec_ms`), settle substeps, and verifier observation/model spans. Outcomes: `action`, `invalid`, `stale_rejected`, `done_verified`, `done_rejected`, `model_error`, `exec_error`, `fail`, `aborted`, `cancelled`, `error`. Summary includes TTFA, first-action completion, inter-action latency, outcome counts, and observation-source counts.
- **Startup separation:** metrics report `process_to_task_accept_ms`, `queue_wait_ms`, `process_to_task_start_ms`, and `process_to_first_action_ms` using a module-load monotonic anchor; report prints `[TASK REPORT] causal` and `[TASK REPORT] startup` lines.
- **Stage 0 boundary:** `state_version` and `action_id` are provisional per-task counters, not yet the versioned state store/CAS of Stage 1.

### Verification (no live desktop input unless noted)

- `python -m py_compile agent.py run_bench.py` — passed.
- `python -m pytest tests/test_stage0.py -q` — `6 passed`: event loop stays responsive during slow client construction and times `client_wait_ms`/`provider_ms`; warmup starts/reuses/reaps cleanly and respects `TASK_PRECONNECT=0`; live-shaped task writes `causal.jsonl`/`metrics.json` with `preconnect_wait_ms=0` and never invokes preconnect; invalid + stale rejections emit causal records without dispatch metadata; cancellation still finalizes report/causal outcome; causal summary computes TTFA/inter-action/outcome counts.
- `python agent.py --task "open notepad and type hello"` — offline scripted 6-step task `DONE`, `7` calls, `3.66 s`, `causal_summary` outcomes `5 action + 1 done_verified`, `ttfa=288 ms`, no tokens (simulated), phase totals reconcile.

### Intentional real live verification (one task, real Azure + desktop input)

- Command: `python agent.py --live --task "open calculator and add 2 and 3"`.
- Result: verified `done` in `49.14 s`, `8` steps, `9` calls, `35,363` tokens (`34,713` input / `650` output; `7,680` cached), trace `task_traces/task_20261225_124738_58708`.
- Reconciliation: setup `576 ms` + fresh_observe `712 ms` + step_model `33,864 ms` + stale_check `448 ms` + action_exec `1,100 ms` + settle `9,065 ms` + verify_observe `724 ms` + verify_model `2,503 ms` = accounted `48,992 ms`; overhead `148 ms`; total `49,140 ms`.
- First call `latency_ms=11,444.5`: `client_wait_ms=4,683.0` (cold client import/build off-loop) + `provider_ms=6,758.4`; subsequent `client_wait_ms <= 1.2 ms`. `preconnect_wait_ms=0`.
- Startup/TTFA: process→accept `1,495.6 ms`, queue `0.3 ms`, process→task `1,495.8 ms`, TTFA `12,772.3 ms`, first dispatch complete `12,866.3 ms`, process→first action `14,268.1 ms`.
- Causal records: `8` (`7 action`, `1 done_verified`), `1 fresh_observe` + `7 settle_reuse`, no image/raw/thought/prompt keys in `causal.jsonl`; step p50/p95 `5,444/13,061 ms`, model `3,186/11,445 ms`, settle `1,235/2,184 ms`, inter-action p50 `3,247 ms` (`n=6`).
- Not a speed claim: run had 8 steps vs the 13-step baseline, so total-time delta is not attributed to Stage 0. It confirms clean live telemetry and removal of the task-critical preconnect wait; cold client cost is now explicit in `client_wait_ms`.

---

## 9. Stage 1 — versioned state, readiness certificates, single-writer executor (2026-12-25)

`cua_runtime.py` (new module) adds the local half of the loop. No cloud calls, and no images stored in state or transition records.

- **`StateStore`**: versioned snapshots (256x144 full thumbnail, 64x36 watch grid, UIA elements), with `plan_generation` tracked separately from `state_version`; background observer commits; mixed/incoherent-commit accounting; bounded transition history.
- **`PlanBinding` + `SingleWriterExecutor`**: every action is bound to the snapshot version and generation it was planned against and passes a single-writer guard before dispatch. Rejections are explicit: `stale_version`, `stale_evicted`, `incomplete_observation`, `incoherent_observation`, `superseded_generation`, `cancelled`.
- **Readiness certificates**: an observation is dispatchable only when the screen was stable for the required window.
- **Observer thread**: 20 FPS active / 5 FPS idle, mean sample 1.44 ms, hooks installed.
- **`agent.py`** drives the live task loop through the store and executor and records every guard decision in the causal trace.

Bench (`experiments/results/stage1_observer_bench_20261225.json`, 2026-12-25): observer thread 6.87% of one core at 20 FPS active (16 FPS effective), 1.25% at 5 FPS idle, 78 samples, 0 errors; capture-only baseline used 214% of one core in the process.

Tests: `tests/test_stage1.py`.

## 10. Stage 2 — guarded micro-plans and the launch heuristic (2026-12-25)

Single commit `31915d9`.

- **Micro-plans**: the parser accepts up to 4 sub-actions in one model reply, and the task loop runs them in order, re-reading the runtime snapshot and generation before each sub-step so one sub-step cannot invalidate the next.
- **Postcondition validators** (`_micro_step_postcondition`): element present and enabled, expected token in the foreground title, target-region pixel diff, UIA value/focus change.
- **Composite `launch` action**: Win+R, type the app command, Enter, with a Start-search fallback if the Run dialog never appears. `_apply_launch_heuristic` rewrites a click to `launch` only while the requested app is not yet foreground and the click targets the Start/Search surface or repeats a no-effect target; it leaves clicks alone when the element name already matches the app.
- **Executor tolerance**: a version advance no longer rejects a plan when a fresh target-region fingerprint still matches.
- **80 ms post-dispatch window** in which observer background commits cannot bump `plan_generation` (the Stage 1 "defer background commits while an action is pending" work finished).

Tests: `tests/test_stage1.py` grew to 27 passing, 1 skipped.

Known inert parts, kept rather than redesigned: `micro_plan` is accepted by the parser and the executor, but the prompt and schema never ask for one, so no current model reply produces it; `_micro_step_postcondition` is defined but not yet called. Both need a prompt change and a measurement before they do anything.

## 11. Timing against the sub-second target (2026-12-26)

Plain statement for the record: **the sub-second action target is not met with a hosted model.** The dominant cost is model reasoning time, not the local loop.

| Run | Steps | Wall | Model time | Share | Per-step model call p50 / p95 / max |
|---|---:|---:|---:|---:|---|
| `open file explorer and open downloads` | 2 | 31.58 s | 22.59 s | 71% | 9.81 / 15.05 / 15.05 s (n=2) |
| `open calculator and calculate 12 + 8` (failed, step budget) | 20 | 318.74 s | 218.92 s | 69% | 7.25 / 26.10 / 28.37 s (n=20) |
| `open calculator and add 2 and 3` (Stage 0 check) | 8 | 49.14 s | 33.86 s | 69% | 3.19 / 11.44 / 11.44 s (n=8) |

Local phases from the same runs: capture + Set-of-Mark 60-420 ms per observation; UIA snapshot 1.0-1.2 s per fresh observation; action dispatch 35-140 ms per action plus any requested wait; settle 1.1-2.6 s per step (3.7 s per step in the 20-step run), with the settle loop alone at 0.4-1.6 s.

Controlled probe (`experiments/latency_probe.py`, synthetic UI, 3 reps, results in `experiments/results/`): `gpt-4.1-mini` high-detail 1600 px median 2.5 s; text-only decision 1.6-1.8 s; live element counts and screenshot size 3.2-8.5 s; `gpt-5-nano` 2.4-2.6 s.

Correction to earlier internal write-ups: the ~431 ms per-action figure and the "5 ms local model" in an earlier draft of this work came from an assumed model time and a MobileNetV2 UI classifier, not a measured vision-language model call. Nothing in this repo reproduces a sub-second action with a hosted model. The numbers above are measured, and both the probe scripts and their raw JSON are in the tree.

What would close the gap: a decision path that does not wait on a hosted model, and a step that does not re-observe the whole UI every turn. The decision is the largest single cost: 69-71% of wall time, roughly twice the 1.9-5.0 s that everything else in a step costs (wall time minus model time across the three runs above). A local policy is the necessary first move; this repo does not have one, and that is the honest state of it.

Caveats: one sample per live task; no prompt caching observed; the same deployment produced calls from 2.0 s to 28.4 s within one day; the two-step success started with File Explorer already one click from Downloads. Raw traces are gitignored because they contain desktop screenshots; the timings are transcribed in `experiments/results/live_baseline_20261224_20261225.md`.

---

## Trace audit and bug fixes (2026-12-27)

An audit of all 40 saved live runs found that most rejected clicks were still valid. Of 97 rejected clicks that could be checked, 76 had a visually unchanged target at the next observation, and discarded steps used 42% of instrumented step time.

| Fault | Fix |
|---|---|
| Any desktop change (version or generation drift) rejected a plan | Reversible actions are judged by foreground window and target pixels; irreversible ones still fail closed |
| The pixel fingerprint cannot tell similar buttons apart (relaxing the version check alone let wrong clicks through in a moving-button test) | After any drift, the control is re-confirmed by role, name and position (`_target_confirmed`) |
| Reads on a busy window were repeated, and verification was refused without asking the model | One read for decisions; verification only requires that the same window stayed in front |
| Events from every window counted as the agent's screen changing | Only foreground-window events, global transitions and new top-level windows count |
| Background commits could evict the planned observation | Incomplete observations are evicted first |
| Retrying a rejected click was rewritten into an app launch | Only an action that really ran counts as a repeat |
| Rejected plans used the step budget | Separate `TASK_MAX_REPLANS` allowance |
| Long loads cost one model call per 5 s wait | Consecutive waits double up to `TASK_WAIT_MAX` and end early on a clear change |
| The lazy `client.responses` import (3-4 s) froze the event loop | Imported during client construction, in a worker thread. This does not shorten the first decision; the SDK import itself is still slow |
| Gemini rejected every request (400) | `additionalProperties` is removed from its schema |
| Shortcuts such as `ctrl+a` were typed as text | Converted to a key press unless the task contains that text |
| Azure Responses requests did not opt out of storage | `store=False` |
| `AZURE_REASONING_EFFORT=none` was dropped, so newer models would run at their slower default | Sent as `none`, except to gpt-4.x, which rejects it |
| `openai` was unpinned and 3.x is a breaking release | Pinned below 3 |
| After an app launch the next screenshot still showed the old window, so the next plan was wrong and rejected (seen on both real launches) | `_wait_for_new_window` waits until the new window is drawn and still; the settle limit now counts from the end of the action |
| Launch text was lost when the Run box was not ready | Check that the dialog closed, retype once if not |

### Real desktop runs after the fixes (2026-12-27, gpt-4.1-mini, 12-step limit)

Results were read independently from the Calculator display or from disk.

| Task | Before the two launch fixes | After the drawing-wait fix |
|---|---|---|
| 47 x 6 | correct, 39 s (cold app) and 52 s | correct, 44 s (cold app) and 35 s (app already open) |
| 125 + 75 | failed at the step limit: the model skipped the digit 5 | correct, 40 s |
| Create a folder | correct, 47 s | not repeated |

Seven runs are too few for a success rate. The first model step waits 6-18 s for the OpenAI client to load. The first digit error was the model's own, so a repeat can still fail.

Removed: the unreachable `micro_plan` path and its tests, `_micro_step_postcondition`, `click_attempts`, `test_inject`, and two unused runtime helpers. Three copies of the observe-with-retry code are now `_read_screen`.

---

## Direct Azure client (2026-12-27)

The first model call waited 6-18 s for the `openai` package to import. `azure_http.py` replaces it with about 200 lines on `httpx`, keeping the same call shape, so the agent loop did not change. It also skips the `httpx` command-line tool (`rich`, `click`, `pygments`), which was over half of that library's own import time.

Median launch to first decision fell from 15.2 s to 9.1 s (six alternating runs each, `BENCHMARKS.md` section 2.0).

Checked against real Azure: normal calls, streaming, connection reuse, and a 404 error that does not contain the key. Not checked against a real classic (`*.openai.azure.com`) resource; that path has only been tested with a fake server.

Cost of the change: the project now owns the retry and streaming code that the package used to provide. `tests/test_azure_http.py` covers it.
