---
title: "Scogo AI Internship Challenge — Challenges and Solutions"
author: "Chevireddy Pothan Sai Reddy, IIIT Dharwad"
date: "26 December 2026"
---

## What was built

A Windows computer-use agent that runs a spoken or typed instruction to completion: it captures the screen and the Windows UI Automation tree, marks every control on the screenshot, asks a hosted vision model for one action, executes it, waits for the screen to settle, compares before and after, and repeats until a separate verifier accepts the end state on a fresh screenshot. Code: `github.com/Pothan0/cuascogo`.

The brief asked for an agent that acts in under a second. **This build does not meet that target with a hosted model.** Model reasoning is 69–71% of wall time in every live run and a single hosted decision costs 2–8 s. That finding, and how it was measured, is the substance of this document; `BENCHMARKS.md` has the numbers and `ARCHITECTURE.md` has the design.

## How the work was validated

Six layers, cheapest and safest first, because the last one moves a real mouse and keyboard:

1. `python -m py_compile` on every module.
2. Offline scripted simulation (`python agent.py --task ...`): no API, no desktop, exercises the loop, schema parsing, settle logic, verification and telemetry.
3. Mocked live loop: fake model, fake executor, real control flow — invalid element IDs, verifier rejection and barge-in cancellation.
4. Real capture and real UI Automation with a fake model and a fake executor: proves the perception path on the actual machine without any input.
5. Real API call with a strict schema: proves the provider path and usage parsing.
6. Real desktop runs, one task at a time, with traces on disk.

## Challenges and solutions

### 1. The first architecture could not finish a task

**Symptom.** The original build was a stateless one-step reflex: capture, ask the model for one action, execute, stop. It could perform a single pre-known click and nothing else.

**Diagnosis.** No task history, no feedback from the last action, no reflection, no completion check, no loop. It was a concurrency demonstration, not an agent.

**Fix.** Replaced it with a task-first closed loop that re-observes every turn, keeps action history and a scratchpad, and requires an explicit `done` or `fail`. The old four-loop demo is kept only as a latency demonstration.

### 2. First step sometimes had zero UI elements

**Symptom.** The first observation of a run occasionally returned an empty element list.

**Diagnosis.** The UIA probe thread's first completion was only briefly awaited, and it raced cold COM initialisation, which takes about a second.

**Fix.** Wait for the probe to be alive or failed before requesting a refresh, and extend the refresh deadline.

### 3. Typing was discarded as "stale" whenever anything moved

**Symptom.** Typing or a key press was dropped because an unrelated animation was on screen.

**Diagnosis.** The staleness guard applied a global thumbnail difference to every action, not just to pointer targets.

**Fix.** Restrict the guard to pointer actions and compare the target region (both ends for a drag). Typing, keys and scrolling now proceed regardless of unrelated motion.

### 4. Small text edits read as "no change"

**Symptom.** Typing into Notepad could be recorded as a no-effect step, so the model repeated it.

**Diagnosis.** A 256×144 thumbnail average diff cannot see a few characters at 15 px.

**Fix.** Added a changed-pixel count at a lower threshold, plus a UIA semantic comparison (field values, keyboard focus, non-taskbar controls added or removed) and a foreground-title check. `changed` is now the OR of four independent signals.

### 5. Every step paid for two observations

**Symptom.** Step time included a full observe after every settle.

**Diagnosis.** The loop always re-observed at the top of a step, even though the settle had just produced a fresh screenshot and UIA snapshot.

**Fix.** Reuse the post-settle observation as the next step's observation; re-observe only after an invalid, stale or rejected action. This removed roughly one capture cycle per step.

### 6. Start-menu grounding burned an entire step budget

**Symptom.** The 20-step calculator task never reached Calculator: invalid element IDs, clicks on the wrong pinned tiles, four stale-plan rejections, one accidental Spades launch. 318.74 s and 73,335 tokens for a failure.

**Diagnosis.** Pinned Start tiles are a hard visual target for a model, and the loop had no way out of repeating the same failing click.

**Fix.** A deterministic composite `launch` action (Win+R, type the app command, Enter, with a Start-search fallback) and a heuristic that rewrites a click into it only when the requested app is not yet foreground and the click targets the Start/Search surface or repeats a no-effect target. The heuristic also leaves alone any click whose element name already matches the app, so a taskbar icon still works normally.

### 7. Valid plans were rejected after a benign repaint

**Symptom.** Plans were refused with `stale_version` when the screen had only repainted.

**Diagnosis.** Dispatch compared the plan's snapshot version to the current version and refused on any difference, with no check of whether the target itself had moved.

**Fix.** Compare a fresh fingerprint of the target region; if it still matches, allow dispatch. Background observer commits are also deferred while an action is pending and suppressed for 80 ms after dispatch, so the observer cannot invalidate the planner's own decision window.

### 8. The advertised offline demo died on a clean machine

**Symptom.** `python agent.py --task "open notepad and type hello"` ran twenty steps, every one failing with `No module named 'pyautogui'`.

**Diagnosis.** `_perform_action` imported pyautogui before checking its `dry_run` flag, so the simulated path needed the live input stack installed.

**Fix.** The import now sits behind the dry-run short-circuit. `tests/test_offline.py` blocks the pyautogui import, covers every action shape, and runs the whole demo end to end, which now reaches `DONE (verified)` in six steps.

### 9. `run_bench.py` silently did nothing on Python 3.10

**Symptom.** `python run_bench.py 3` printed one `module 'asyncio' has no attribute 'timeout'` line and then reported that no actions were executed.

**Diagnosis.** The legacy infer loop uses `asyncio.timeout`, which arrived in Python 3.11, and the repository declared no Python version anywhere.

**Fix.** Added `pyproject.toml` with `requires-python = ">=3.11"`, a version check in `run_bench.py` before it imports the agent, and a readable stop in the legacy modes. The task-first paths do not use `asyncio.timeout` and still run on 3.10.

### 10. The timing claim had to be corrected, not tuned

**Symptom.** An earlier version of this work reported per-action times around 431 ms, and a "5 ms local model".

**Diagnosis.** The 431 ms figure rested on an assumed model time rather than a measured one, and the "local model" was a MobileNetV2 UI classifier, not a vision-language model. Neither reproduces against a real hosted call.

**Fix.** Measured it properly, with phase timers, per-attempt call logs and token accounting, then wrote the result down as it is: model reasoning is 69–71% of wall time, per-step model calls run p50 3.2–9.8 s and p95 up to 26.1 s, and the sub-second target is not met. Every number in `BENCHMARKS.md` comes from a run recorded in the repository or from the probe JSON in `experiments/results/`.

## What is still open

- **The sub-second target.** Not met. It needs a local decision path; there is not one here.
- **UI Automation is a partial view.** Canvas apps and browser content need vision-only coordinates, which are less reliable.
- **The verifier is a model.** It can accept a wrong end state or reject a correct one.
- **Grounding on hostile UI.** The launch heuristic handles Start tiles; other dense, custom-drawn screens are still a risk.
- **Settle cost under animation.** A clock or spinner can hold the settle loop to its maximum on every step.
- **Inert groundwork.** The guarded micro-plan executor is parsed and executed but no prompt asks for a plan, and its postcondition validator is never called. They are scaffolding, not working features.
- **Windows-only, single machine.** No distributed or multi-desktop execution.
- **No prompt caching observed**, so the static prompt is paid for on every call.

## What I would do next

1. Put a small local policy in front of the hosted call so ordinary steps do not wait on a network round trip, and keep the hosted model for the steps the local policy refuses.
2. Measure decision quality, not just latency: the probe times the call, it does not score the action.
3. Make the verifier independent of the acting model (a different model, or a UI-state assertion where the app exposes one).
4. Break failure loops earlier: repeated no-effect action detection, invalid-ID escalation, typed Start search by default.
