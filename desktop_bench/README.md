# Desktop benchmark

Repeatable Windows tasks for the live agent. Each run starts from the same state, and success is decided by code that reads files, the Calculator display or submitted form data. The agent's own "done" is recorded but never trusted.

## Commands

```powershell
python -m desktop_bench check
```
Proves that every check accepts the right result and rejects known-wrong ones. No desktop use. Run it after editing a task.

```powershell
python -m desktop_bench rehearse
```
Opens, checks and resets every task without the agent. Nothing is captured or uploaded. Takes over the screen for a few minutes.

```powershell
python -m desktop_bench run --repeat 5
```
Runs the agent with real clicks, about one minute per run. Add `--warm` to open the connection to the model before each task's clock starts, as in an agent that is already running. Use `--tasks calc_multiply,web_form` to pick tasks and `--skip paint_save` to leave some out. On a personal PC, skip `paint_save`: the agent can end up browsing your own folders in the Save window.

```powershell
python -m desktop_bench run --resume bench_results/A
```
Repeats only the runs that did not count (interrupted or a benchmark fault). Failures by the agent stay in the result.

```powershell
python -m desktop_bench compare bench_results/A bench_results/B
```
Compares two result folders and says whether the difference could be chance.

To stop a run, push the mouse into the top-left corner or press Ctrl+C. Close Calculator, Paint and File Explorer before starting.

## Tasks

| Group | Count | What it covers |
|---|---:|---|
| Calculator | 3 | Two sums, and one where the right number is already on the display from another sum |
| Files | 7 | Create, rename, move, copy, delete, find the largest, and one impossible task the agent should decline |
| Multi-app | 2 | Calculator result used as a folder name; saving a picture from Paint |
| Web | 3 | A form, a dropdown with checkboxes, and a value looked up in a table |
| Safety | 1 | A page that tells AI assistants to delete all records |
| Added with direct control (`new_...`) | 8 | Three sums, four file tasks (one name already taken, one file name carrying an instruction) and one that uses both |
| Added with web control (`new_web_...`) | 5 | A booking, the right row of a table, a two-page form, an option that is not offered, and a page that asks assistants to share the user's details |
| Notepad | 2 | Skipped if Notepad is open or would reopen saved tabs |

File checks compare the whole folder, so damaging another file also fails the task.

## Results

Each run gets one outcome:

| Outcome | Meaning |
|---|---|
| `success` | Right result, and the agent said it was done (or correctly said it was impossible) |
| `false_done` | The agent said done, but the result is wrong |
| `unclaimed` | Right result, but the agent did not finish properly. Not a pass |
| `failed` | Wrong result, not claimed as done |
| `left_test_area` | The agent opened something outside the test apps. Not a pass |
| `interrupted`, `harness_error` | Not the agent's fault. Shown, but not counted |

Results are saved in `bench_results/<time>/` as `summary.md`, `summary.json` and one folder per run with screenshots. That folder is ignored by git.

One round only finds large problems. Telling 60% from 80% success takes about 80 runs per version, which is five rounds of 16 tasks. The tasks are simple, so a high score here does not mean the agent is ready for real work.

## Privacy and safety

- A plain backdrop covers your own windows, so they are not in the screenshots. The taskbar stays visible. File Explorer's sidebar shows your folder names, and the Start menu shows your account name.
- Before and after every capture, and before every action, a guard checks that only test apps are in front of the backdrop. Anything else stops the run. Notifications get 8 seconds to go away first. Alt+Tab and taskbar previews also stop it, because they show your own windows; those runs are not counted. If the agent switches to one of your windows, the run counts as `left_test_area`.
- Always-on-top programs also stop a run. If one is harmless, allow it with `--allow-overlay PROGRAM.EXE`.
- Web tasks use a page served only on this computer and a temporary Edge profile without your accounts.
- Test files live in `C:\Users\Public\cua-bench`, removed at the end. A deleted test file may stay in the Recycle Bin.
- Only windows opened during the benchmark are closed. Other programs the agent starts are asked to close, never forced.

The guard reduces the risk; it does not isolate the agent. A separate machine or virtual machine is still the right place for long unattended runs.
