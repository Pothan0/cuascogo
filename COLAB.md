# Running the Agent in Google Colab (Free Tier) and on Local Windows

## The Constraint
Colab is a **headless Linux server**: no monitor, no microphone, no desktop, and no GPU on the free tier.
- `--live` (real screen/UIA/mouse/mic + cloud VLM) **cannot run in Colab**; run it on your local Windows machine.
- Colab is for the **offline scripted task simulation** and the legacy concurrency/staleness demos. This also keeps the "Colab for free CPU/dev + cloud API + real local desktop" split from the challenge constraints honest.

## Step 1: Upload files
Upload `agent.py` (and optionally `run_bench.py`) to your Colab session. For offline task simulation / legacy sim, only `python-dotenv` and `Pillow` are needed:
```bash
pip install python-dotenv Pillow
```

## Step 2: Offline Multi-Step Task Simulation (Task-First Loop)
This runs the real task loop (observe -> decide -> execute -> settle -> verify -> done) against a **scripted simulated desktop and scripted policy** — no desktop, no API key, no cloud cost:
```bash
python agent.py --task "open notepad and type hello"
```
You should see steps for clicking Start (`E0`), typing `notepad`, pressing Enter, waiting, typing `hello`, then a `done` claim followed by the strict verifier and a `[TASK REPORT] DONE` summary.
In a notebook:
```python
import asyncio, agent
asyncio.run(agent.main(sim=True, task="open notepad and type hello"))
```

## Step 3: Legacy Concurrent Latency Demo (Optional)
```python
import asyncio, agent
asyncio.run(agent.main(sim=True))       # interrupt cell after ~20-30s
asyncio.run(agent.main(bench=True))     # sequential baseline
asyncio.run(agent.main(scenario=True))  # change-mind staleness demo
```
Or:
```bash
python run_bench.py 15
```
You will see `[OBSERVE]` 30 FPS frames, `[LISTEN]` intents, `[INFER]` commands, `[EXECUTE]` freshness validation, and `[REPORT]` with `intent_stale`/`frame_stale` drops. This legacy loop is only a concurrency/staleness demonstration; real task execution uses the task-first loop above.

## Step 4: Live Task Agent (Your Local Windows Machine)
```powershell
pip install -r requirements.txt
python agent.py --live --task "open notepad and type hello"
```
Interactive (type tasks at `>`; optional microphone):
```powershell
python agent.py --live
python agent.py --live --no-mic
```
Configure `.env` (copy `.env.example`; never commit `.env`):
- **Azure AI Foundry v1 endpoint** (auto-detected, or `--provider azure`):
  - `AZURE_OPENAI_ENDPOINT=https://<resource>.services.ai.azure.com/openai/v1/` (`.../responses` also works)
  - `AZURE_OPENAI_API_KEY=...`
  - `AZURE_OPENAI_DEPLOYMENT=gpt-4.1-mini` (recommended)
  - optional: `AZURE_REASONING_EFFORT=auto`, `TASK_SCREENSHOT_DETAIL=high`, `TASK_CAPTURE_WIDTH=1600`
- **Classic Azure OpenAI resource**: `AZURE_OPENAI_ENDPOINT=https://<resource>.openai.azure.com/`, key, deployment, `AZURE_OPENAI_API_VERSION=2025-04-01-preview`.
- **Gemini fallback**: `GEMINI_API_KEY=...`, optional `GEMINI_MODEL=gemini-3.5-flash-lite`.

Live task loop settings (optional env):
- `TASK_MAX_STEPS=20` — max model turns/actions per task
- `TASK_INFER_TIMEOUT=40` — seconds per task/verifier model call
- `TASK_MAX_OUTPUT_TOKENS=500` — JSON step budget
- `TASK_VERIFY_DONE=1` — requires fresh-screenshot verifier before accepting `done`
- `TASK_SAVE_TRACES=1`, `TASK_TRACE_DIR=task_traces` — save annotated step screenshots + `steps.jsonl` locally for debugging (gitignored; set `0` to disable)

What happens on live:
1. Captures the real screen at `TASK_CAPTURE_WIDTH` with dxcam (DXGI) + OpenCV (mss/OpenCV fallback).
2. Refreshes a Windows UI Automation snapshot (taskbar + foreground controls) on demand, labels each control `E0..En` with green Set-of-Mark boxes on the screenshot, and gives exact center coordinates in the prompt. Text fields/documents include their current values (passwords excluded) and the focused control is marked `[focused]`.
3. Sends current screenshot + element list + task + scratchpad + recent action history to the model (strict JSON: `thought`, `memory`, `action`, `element_id`, `x/y`, ...).
4. Resolves `element_id` to the exact UIA center, executes one action with `pyautogui` (clipboard-paste typing via `pyperclip`), waits for UI settle, records diff/foreground change, and loops. A planned pointer click is dropped for re-observation if its target region changed while the model was thinking; typing/key/scroll are never dropped by unrelated screen motion.
5. On `done`, takes a fresh screenshot and runs a separate strict verifier call; if rejected, feeds the reason back and continues. Supports `fail`, max steps, `Ctrl+C`, and barge-in from a newer instruction.
6. Saves a local trace under `task_traces/task_.../` (before/after/verify JPEGs + `steps.jsonl` + `metrics.json`) unless disabled. `[TASK REPORT]` and `metrics.json` show total/per-phase latency, per-call p50/p95/max, and token totals (input/output/total, split step vs verify; cached/reasoning fields when the provider reports them).

Dependencies include `python-dotenv`, `openai`, `google-genai`, `Pillow`, `mss`, `pyautogui`, `pyperclip`, `SpeechRecognition`, `pyaudio`, plus Windows fast-path packages `dxcam`, `opencv-python`, `numpy`, `comtypes`. If dxcam or UIA is unavailable, the agent logs a warning and falls back to mss and vision-only coordinates.

## Debugging a Failed Live Run
Open the printed `task_traces\task_...\steps.jsonl`:
- `kind:"invalid"` -> model used an unknown `element_id` / bad coords (rejected, not executed)
- `kind:"stale_plan"` -> screen changed while the model was thinking (action discarded, re-observed)
- `kind:"action"` -> params, thought, execution result, `diff`, `changed`, `ui_changed`, `fg_before/fg_after`
- `kind:"done_rejected"` -> verifier said what was still missing
- `_meta:"task_end"` / `metrics.json` -> wall-time phase breakdown, per-call latency, retry counts, and token usage (step vs verify)
Compare `step-XX-before.jpg` and `step-XX-after.jpg` to see whether grounding/click was wrong and adjust prompt/UIA/capture accordingly.

## What to Show Scogo AI
1. Repo with `agent.py`, `run_bench.py`, `requirements.txt`, `README.md`, `COLAB.md`.
2. `README.md` architecture reevaluation (why the one-action-per-intent pipeline was replaced by the task loop, based on Agent S3/S2, UI-TARS, UFO2, WindowsAgentArena, Set-of-Mark, Anthropic/OpenAI computer-use loops).
3. Offline `--task` simulation + a real `--live --task` run (and trace folder if debugging).
4. Legacy `--scenario`/benchmark showing the original concurrency/staleness work.
