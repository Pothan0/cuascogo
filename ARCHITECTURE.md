# Architecture

A Windows computer-use agent that runs one instruction to completion. This document describes what is actually in the tree: the loop, each component, the contract between components, and where each one breaks. It is written against `agent.py` and `cua_runtime.py` as committed.

## 1. Two layers, one real path

- **Task-first agent** (`agent.py --live`, `agent.py --live --task "..."`): the execution path for real work.
- **Legacy four-loop demo** (`--sim`, `--bench`, `--scenario`, `run_bench.py`): the original observe / listen / infer / execute concurrency demo, kept as a latency and staleness demonstration. It does not execute tasks, and its numbers are simulator numbers.

`python agent.py --task "..."` without `--live` is a third path: the same task loop against a scripted model and a rendered fake desktop (section 13).

## 2. Process model

One Python process, one asyncio event loop.

- `task_supervisor` owns the intent queue. `submit_intent` increments `bus.intent_seq`; the newest instruction wins, and an in-flight model call or wait is cancelled. The superseded task is recorded as `superseded`.
- Blocking desktop work (capture, UI Automation, pyautogui) runs in worker threads through `asyncio.to_thread`, wrapped in `_await_cancellable`, so a barge-in can abandon a call that has not returned.
- `run_task` is the loop: one task, one coroutine, steps strictly serialized. Screen updates never trigger a second click because there is only ever one action in flight.

## 3. Observation

Each step builds one observation:

| Piece | Implementation | Measured cost |
|---|---|---|
| Screenshot | dxcam (DXGI desktop duplication) with an `mss` fallback, resized to `TASK_CAPTURE_WIDTH=1600`, JPEG quality 82 | 60-420 ms including Set-of-Mark |
| UI Automation tree | `comtypes` UIA on a dedicated probe thread: taskbar plus foreground-window controls, with names, roles, current values, keyboard focus; password fields excluded | 1.0-1.2 s per fresh snapshot |
| Set-of-Mark | green boxes and `E0..En` labels drawn onto the screenshot, exact normalized centers also listed in text | included above |
| Foreground title | `GetForegroundWindow` plus window text | ~1 ms |

The observation produced after an action settles is reused as the next step's observation (`settle_reuse`), so an ordinary step pays settle plus capture rather than a second UIA snapshot. Invalid or stale steps pay for a fresh one.

## 4. State store

`cua_runtime.StateStore` is the shared, versioned view of the screen that both the loop and the guard read.

- Every committed observation gets a `state_version` and carries a 256x144 full thumbnail, a 64x36 watch grid, the UIA element list and the foreground title. Pixels stay in memory; transition records hold no images.
- `plan_generation` is tracked separately from `state_version`. Generation advances on UI events; version advances on committed observations. A plan is bound to both.
- A background observer thread samples at `CUA_OBSERVER_ACTIVE_FPS=20` (idle 5 FPS) with a mean sample time of 1.44 ms, and commits only when the screen has been quiet for `CUA_COMMIT_QUIET_MS=120` ms with two stable samples. Background commits are deferred while an action is pending and suppressed for 80 ms after dispatch, so the planner's decision window is not invalidated by its own observer.
- Commits are classified `full`, `background` or `mixed`. A snapshot collected while the screen was changing is marked incoherent and cannot be dispatched against.
- Transition history is bounded at 64; `LatestStateInbox` carries state notices to the loop.

## 5. Readiness certificates

`ReadinessCertifier` classifies the store as `READY`, `UNSTABLE` or `UNKNOWN` from evidence rather than intuition: a quiet window (`ready_quiet_ms=120`, `commit_quiet_ms=120`), two stable samples, a 240 ms no-change grace, `UNKNOWN` after 450 ms without a usable sample, and a 900 ms maximum observation age. Irreversible actions get a stricter profile (220 ms quiet, three stable samples).

A certificate carries the status, version, risk class, reason and the evidence it used (`pending_events`, `observer_alive`, `sample_age_ms`, `effect_seen`, `dirty`), so a refusal can be explained instead of guessed at.

## 6. Decision

One model call per step, strict JSON.

- Response schema (`_task_step_schema`): `{thought, memory, action, element_id, x, y, end_x, end_y, text, amount, seconds}`.
- `action` is one of `click`, `double_click`, `right_click`, `drag`, `scroll`, `type`, `key`, `wait`, `done`, `fail`.
- The prompt is a static instruction block plus a dynamic block: task text, step number, foreground title, screenshot dimensions, the scratchpad `memory`, the last `TASK_MAX_HISTORY=12` history entries with their recorded effects, and the labeled element list with exact normalized centers, focus markers and current values.
- Providers: Azure AI Foundry v1 Responses API (default), classic Azure `chat.completions`, and Gemini. Each attempt is logged with wall latency, client wait, provider time, normalized usage and error. `TASK_MAX_MODEL_RETRIES=2`.

## 7. Validation and grounding

- `element_id` resolves to the UIA center; unlabeled targets use normalized `x,y` (0-1000). An invalid ID or missing coordinate is rejected, not executed, and the rejection is added to history for the next turn.
- Pointer actions pass a staleness guard: the target region (both ends for a drag) is compared between decision time and dispatch. If it changed, the action is dropped and the step re-observes. Typing, keys and scrolling are exempt so unrelated motion never discards them.
- `_apply_launch_heuristic` can rewrite a click into the composite `launch` action when the requested app is not yet foreground and the click targets the Start/Search surface or repeats a no-effect target. It leaves clicks alone when the element name already matches the app.

## 8. Execution

Every action is dispatched as a `PlanBinding`: action id, generation, snapshot version, snapshot id, risk class, params, observation time and foreground title. `SingleWriterExecutor.dispatch` accepts or refuses it before anything touches the desktop. Refusals are explicit and distinct: `not_ready`, `stale_version`, `stale_evicted`, `incomplete_observation`, `incoherent_observation`, `superseded_generation`, `cancelled`. For reversible actions the plan is judged by its own target: the foreground window must be the same and the pixels at the target must match, both during the screen read and at dispatch. Desktop-wide version or generation drift (a clock, a notification, a video) does not reject it by itself. After any drift, a pointer action also re-reads UI Automation and requires the same control (role, name, position) to still be there, or unchanged pixels for coordinate-only targets. Irreversible actions still fail closed on any drift.

Risk classes: `OBSERVE` (wait, done, fail), `REVERSIBLE_LOCAL` (typing, key combos, ordinary clicks), `IRREVERSIBLE_OUTBOUND` (detected from element name, action summary or thought text: send, submit, delete, pay, confirm and similar). Irreversible actions require the stricter readiness profile.

Action vocabulary: click, double-click, right-click, drag, scroll, type (clipboard paste with the previous clipboard restored, `pyautogui.write` fallback), key combos, wait, and the composite `launch` (Win+R, type the command, Enter, with a Start-search fallback if the Run dialog never appears). `pyautogui.FAILSAFE` stays on: slamming the pointer into a corner aborts.

## 9. Settle and evidence

After an action the loop waits for the screen to stabilize (`TASK_SETTLE_MIN=0.30`, `MAX=1.5`, `POLL=0.08`, `EPS=0.02`, two stable polls, 8-pixel noise floor), then records four independent signals:

1. thumbnail mean difference,
2. changed-pixel count at a lower threshold, so a small text edit is not read as "no change",
3. UIA semantic change: field values, keyboard focus, non-taskbar controls added or removed,
4. foreground title change.

`changed` is the OR of those. The prompt tells the model they are heuristics and that the current screenshot and UIA values win when they disagree.

## 10. Completion verification

`done` is not taken on the model's word. The agent takes a fresh screenshot and UIA snapshot and makes a separate call with its own schema, `{verified, reason}`, instructed to be skeptical about visible end state. A rejection feeds the reason back into the loop; up to `TASK_MAX_DONE_CLAIMS=3` rejected claims before the task fails. `fail` records the reason.

## 11. Telemetry

- Non-overlapping phase timers: `setup`, `fresh_observe`, `step_model`, `stale_check`, `action_exec`, `settle`, `verify_observe`, `verify_model`, with residual `overhead`.
- A per-attempt call log with usage normalized across the three provider shapes, including retries and aborted calls.
- `causal.jsonl`: one timing-only record per step, linked to its observation and action, with no images, prompts, thoughts or raw model output.
- `metrics.json`, a `task_end` record in `steps.jsonl`, and a `causal_summary` that aggregates spans, TTFA, inter-action latency and outcome counts.
- Azure calls go through `azure_http.py`, a small `httpx` client. It retries connection errors, 408, 409, 429 and 5xx up to twice, keeps connections open for 90 s, and does not follow redirects, so the key is never sent to another host.
- Startup separation: process to task accept, queue wait, process to first action dispatch, so cold start is not mixed into task duration.
- `task_traces/` is gitignored because it holds screenshots of the desktop.

## 12. Where it breaks

1. **Hosted model latency dominates.** 69-71% of wall time in every live run, with per-step model calls at p50 3.2-9.8 s. The sub-second target is not met; see `BENCHMARKS.md`.
2. **UI Automation is a partial view.** It sees named controls only. Canvas apps, browser page content and custom-drawn UI need vision-only coordinates, which are less reliable than a UIA center.
3. **Grounding loops.** A model that mis-grounds pinned tiles can burn the entire step budget: the 20-step calculator run never reached Calculator.
4. **Settle cost under animation.** A clock, a caret or a spinner can hold the settle loop to its maximum on every step.
5. **The verifier is a model.** It can accept a wrong end state or reject a correct one. It is a second opinion, not a proof.
6. **Observation is not free.** A fresh UIA snapshot costs about a second, which is why reuse exists and why rejected steps are expensive.
7. **One action per model call.** There is no batching. An earlier, unreachable `micro_plan` path was removed; batching needs per-action target checks and belongs in the next architecture.
8. **Windows-only.** dxcam, comtypes UIA, pyautogui and clipboard paste are Windows APIs. Only the offline simulation runs elsewhere.
9. **The injection guard is a prompt rule.** The model is instructed to ignore instructions that appear on screen and to refuse unrequested destructive actions; what enforces that is the risk classifier and FAILSAFE, not a policy engine.
10. **Prompt caching is partial.** Across the 369 step calls with saved metrics, the median was about 1,280 cached of 4,039 input tokens; the screenshot and element list change every step.

## 13. Offline simulation

`python agent.py --task "..."` without `--live` runs the same `run_task` loop against a scripted model, a rendered fake desktop (`_sim_task_capture`, `_sim_task_elements`) and a dry-run executor that never imports pyautogui. It exercises the loop, schema parsing, settle and diff logic, history, verification and telemetry. It does not exercise capture, UIA, input or a real model. `tests/test_offline.py` guards that it stays that way.
