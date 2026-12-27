# Local measurements (27 December 2026)

First-party measurements on this project. Synthetic tests use the real task loop, guard and Azure gpt-4.1-mini against a drawn Calculator ("add 2 and 3"), never the real desktop. Samples are small; treat them as directional.

## Saved live runs (24-25 December, old code)
- 40 runs: 21 ended "done", 17 hit the step limit, 2 have no recorded ending. Calculator 14/26, other tasks 7/14. "done" is the agent's own claim accepted by its own verifier, not independently checked. Two calculator successes took no action because an old result was on screen.
- 28 runs with metrics: 76% of time was the step model call, 12% settle, 6% fresh observation, 2% verify model, 1% action.
- 369 step calls: latency p50 3.5 s, p95 12.7 s; input tokens p50 4,039 (about 1,280 cached), output p50 78.
- Of 97 rejected clicks checked, 76 targets looked unchanged at the next observation. 42% of instrumented step time went to discarded steps.
- "Screen changed" was reported for 178 of 179 clicks, so it carries no information. Not fixed yet.
- One run opened Notepad on the user's open `.env`, pressed Ctrl+A and typed over it (not saved to disk).

## Before and after the bug fixes (synthetic Calculator)
| Condition | Old code | New code |
|---|---|---|
| Quiet screen | 3/3, ~20 s | 2/2, 21-23 s |
| Unrelated corner changes every 1.5 s | 0/4 (every plan rejected) | 3/3, 18.5-22 s (final code) |
| Buttons shift while the model is thinking | 0/1 (every plan rejected) | 3/3, 26-31 s, only correct buttons pressed (final code) |

An intermediate version that only relaxed the version check pressed two wrong buttons in the shifting test. Re-confirming the control by role, name and position fixed it. 47 automated tests pass.

## Latency experiments
- One action per call: p50 about 2.6 s. One call returning all four correct clicks: p50 about 3.4 s (n=6), versus about 10 s for four calls.
- Low-detail image or shorter JSON: no clear gain (n=3 each).
- Trivial warm text call: 1.1-1.5 s.
- Gemini 3.5 Flash-Lite: 2.1 s p50 in an isolated probe (n=8), but 1.8-4.6 s per call inside the loop, plus one 503 outage that cost 27.7 s. It returned only one action when asked for several.
- Cold start, process start to first decision, two processes running at once: old 15.3-16.0 s, new 14.9-15.8 s (no real gain). Event loop freeze fell from 2.1-2.4 s to 0.2 s. Running alone, new code: see below. Calling the same endpoint with raw httpx instead of the OpenAI SDK 2.31.0, running alone: 6.8-7.0 s (n=3).
- UI Automation: 77 controls took 203 ms with per-property reads and 115 ms with one cached request. On a busy real desktop a read took 0.2-1.6 s.

## Still open after the fixes
No approval step for irreversible actions; whole-desktop screenshots go to the hosted model; the verifier is the same model; one action per call; positional element IDs; no independent success checks; no CI; the fixes have not been run on the real desktop with real clicks.
- New code alone: 13.1 s process start->first decision | first model step 10.8 s | event loop frozen 0.2 s
- New code alone: 12.8 s process start->first decision | first model step 10.3 s | event loop frozen 0.2 s

Corrections: the SDK cold-start script includes a fixed 1 s pause that the raw httpx script does not, so the real difference is about 5 s. The test count is now 48 after adding a reasoning-setting test.
