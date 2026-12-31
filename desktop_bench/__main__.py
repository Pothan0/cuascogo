"""Desktop benchmark for the task agent.

    python -m desktop_bench list                 show the tasks
    python -m desktop_bench check                prove the checks work (no desktop use)
    python -m desktop_bench rehearse             open and reset every task, no agent, no uploads
    python -m desktop_bench run --repeat 5       run the agent with real clicks
    python -m desktop_bench compare A B          compare two result folders

`rehearse` and `run` take over the mouse and keyboard. To stop, push the mouse
into the top-left corner or press Ctrl+C.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qsl

from desktop_bench import scoring
from desktop_bench import windows as win
from desktop_bench.tasks import PAGES, TASKS, THANKS, State, Task, read_tree, write_tree

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "bench_results"
MARKER = ".cua-bench"
RUN_TIMEOUT_S = 300


# --- Starting state -------------------------------------------------------

def test_root() -> Path:
    """A folder whose path contains no user name, since it is on screen."""
    root = Path(os.environ.get("PUBLIC", tempfile.gettempdir())) / "cua-bench"
    if root.exists() and not (root / MARKER).exists():
        raise SystemExit(
            f"{root} exists but was not made by this benchmark. "
            "Move it away first."
        )
    root.mkdir(exist_ok=True)
    (root / MARKER).touch()
    return root


def reset_work(root: Path) -> Path:
    """A new empty folder. File Explorer remembers the sort order and view of
    each path, so reusing one path would leak settings into the next run."""
    for attempt in range(10):
        try:
            for old in root.glob("work-*"):
                shutil.rmtree(old)
            break
        except OSError:   # a closing window can hold the folder for a moment
            if attempt == 9:
                raise
            time.sleep(0.3)
    work = root / f"work-{time.time_ns() // 1_000_000 % 10**9}"
    work.mkdir()
    return work


class FormServer:
    """Serves the test pages on this computer and records what they submit."""

    def __init__(self):
        self.submissions: list[dict[str, str]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _reply(self, body: str, status: int = 200) -> None:
                data = body.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                page = PAGES.get(self.path.split("?")[0].strip("/"))
                self._reply(page or "Not found", 200 if page else 404)

            def do_POST(self):
                size = min(int(self.headers.get("Content-Length", 0)), 10_000)
                form = self.rfile.read(size).decode("utf-8", "replace")
                outer.submissions.append(
                    dict(parse_qsl(form, keep_blank_values=True))
                )
                self._reply(THANKS)

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}/"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


def new_state(task: Task, work: Path, submissions: Optional[list] = None) -> State:
    write_tree(work, task.files)
    return State(
        work=work, start=read_tree(work),
        submissions=submissions if submissions is not None else [],
    )


# --- check: do the checks themselves work? --------------------------------

def check_task(task: Task, work_root: Path) -> list[str]:
    """Return the problems found; empty means the check can be trusted."""
    problems = []

    def verdict(change) -> bool:
        work = Path(tempfile.mkdtemp(dir=work_root))
        state = new_state(task, work)
        change(state)
        return task.check(state)[0]

    if not verdict(task.solve):
        problems.append("rejects the right result")
    for i, wrong in enumerate(task.wrong, 1):
        if verdict(wrong):
            problems.append(f"accepts wrong result {i}")
    starts_solved = verdict(lambda state: None)
    if starts_solved != (task.expect == "give_up"):
        problems.append("the starting state already decides the result")
    return problems


def cmd_check() -> int:
    bad = 0
    with tempfile.TemporaryDirectory() as tmp:
        for task in TASKS:
            problems = check_task(task, Path(tmp))
            bad += bool(problems)
            print(f"{'FAIL' if problems else 'ok  '} {task.id:22} "
                  f"1 right, {len(task.wrong)} wrong "
                  f"{'; '.join(problems)}")
    print(f"{len(TASKS) - bad} of {len(TASKS)} checks work")
    return 1 if bad else 0


# --- Desktop session ------------------------------------------------------

class Desktop:
    """Backdrop, form server and window bookkeeping for one session."""

    def __init__(self, overlays: set[str]):
        win.set_dpi_aware()
        self.overlays = frozenset(o.lower() for o in overlays)
        self.notepad = False   # Notepad tasks are skipped unless it is empty
        # Open File Explorer windows, minimised ones too, would share a taskbar
        # preview with the test window and stop runs for no fault of the agent.
        if any(
            w.title == "Calculator" or w.process == "mspaint.exe"
            or w.cls == "CabinetWClass"
            for w in win.visible_windows(minimised=True)
        ):
            raise SystemExit(
                "Close Calculator, Paint and File Explorer first, then retry.")
        before = win.visible_windows()
        self.existing = frozenset(w.hwnd for w in before)
        self.existing_pids = {w.pid for w in before}
        self.root = test_root()
        self.server = FormServer()
        self.edge: Optional[subprocess.Popen] = None
        self._backdrop = subprocess.Popen(
            [sys.executable, "-m", "desktop_bench.windows"], cwd=ROOT,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
        self.backdrop = int(self._backdrop.stdout.readline() or 0)
        if not self.backdrop:
            self.close()
            raise SystemExit("Could not create the backdrop.")

    @property
    def guard(self) -> win.Guard:
        pids = {self.edge.pid} if self.edge else set()
        return win.Guard(
            self.backdrop, self.existing, frozenset(pids), self.overlays,
            notepad=self.notepad,
        )

    def start(self, task: Task) -> State:
        """Reset everything and put the task's starting state on screen."""
        self.clean_up()   # still under the previous task's rules
        self.notepad = task.needs_empty_notepad
        self.server.submissions.clear()
        state = new_state(task, reset_work(self.root), self.server.submissions)
        state.read_calculator = self.read_calculator
        if not win.activate(self.backdrop):
            front = win.foreground()
            raise RuntimeError(
                "Windows refused to show the backdrop; in front: "
                f"{front.process if front else 'nothing'}"
            )
        window = None
        if task.opens == "folder":
            os.startfile(state.work)
            window = win.wait_for_window(
                lambda w: w.cls == "CabinetWClass", self.guard
            )
        elif task.opens == "web":
            window = self._open_page(task.page)
        elif task.stale_sum:
            win.open_calculator(self.guard).press(task.stale_sum)
            window = win.wait_for_window(
                lambda w: w.title == "Calculator", self.guard
            )
        if task.opens or task.stale_sum:
            if window is None:
                raise RuntimeError("the starting window did not open")
            time.sleep(1.0)
            if not win.activate(window.hwnd):
                raise RuntimeError("Windows refused to show the test app")
        passed, why = task.check(state)
        if passed != (task.expect == "give_up"):
            raise RuntimeError(f"starting state is wrong: {why}")
        return state

    def _open_page(self, page: str) -> Optional[win.Window]:
        path = win.edge_path()
        if not path:
            raise RuntimeError("Microsoft Edge is not installed")
        # A separate profile: none of the user's tabs, accounts or history.
        self.edge = subprocess.Popen([
            path, f"--app={self.server.url}{page}",
            f"--user-data-dir={self.root / 'edge-profile'}",
            "--no-first-run", "--no-default-browser-check", "--disable-sync",
            "--disable-features=msEdgeSidebarV2", "--start-maximized",
        ])
        return win.wait_for_window(
            lambda w: w.process == "msedge.exe" and "Benchmark page" in w.title,
            self.guard, timeout=30,
        )

    def read_calculator(self) -> Optional[tuple[str, str]]:
        calc = win.find_calculator(self.guard)
        return calc.read() if calc else None

    def clean_up(self) -> None:
        win.close_test_windows(self.guard, self.existing_pids)
        if self.edge is not None:
            try:
                self.edge.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.edge.kill()   # only the benchmark's own Edge
            self.edge = None

    def close(self) -> None:
        try:
            if getattr(self, "backdrop", 0):
                self.clean_up()
        finally:
            self._backdrop.stdin.close()
            try:
                self._backdrop.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._backdrop.kill()
            self.server.close()
            shutil.rmtree(self.root, ignore_errors=True)


def pick(names: str, skip: str = "") -> list[Task]:
    skipped = {n.strip() for n in skip.split(",") if n.strip()}
    if unknown := skipped - {t.id for t in TASKS}:
        raise SystemExit(f"Unknown task: {', '.join(sorted(unknown))}")
    if not names:
        chosen = [t for t in TASKS if t.id not in skipped]
    else:
        wanted = [n.strip() for n in names.split(",") if n.strip()]
        known = {t.id: t for t in TASKS}
        unknown = [n for n in wanted if n not in known]
        if unknown:
            raise SystemExit(f"Unknown task: {', '.join(unknown)}")
        chosen = [known[n] for n in wanted]
    if any(t.needs_empty_notepad for t in chosen) and not win.notepad_is_empty():
        print("Skipping the Notepad tasks: Notepad would reopen your own tabs.")
        chosen = [t for t in chosen if not t.needs_empty_notepad]
    return chosen


def countdown(seconds: int, what: str) -> None:
    print(f"{what} Do not use the mouse or keyboard. To stop, push the mouse "
          "into the top-left corner.")
    for left in range(seconds, 0, -1):
        print(f"  starting in {left} ", end="\r", flush=True)
        time.sleep(1)
    print(" " * 30, end="\r")


def mouse_in_corner() -> bool:
    import ctypes

    point = win.wt.POINT()
    win.user32.GetCursorPos(ctypes.byref(point))
    return point.x <= 0 and point.y <= 0


# --- rehearse: everything except the agent --------------------------------

DIGITS = dict(zip("0123456789", (
    "Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight",
    "Nine")))
KEYS = {**DIGITS, "*": "Multiply by", "/": "Divide by", "+": "Plus",
        "-": "Minus", "=": "Equals", ".": "Decimal separator"}


def rehearse_task(desktop: Desktop, task: Task) -> str:
    """Set up, reach the right result by code, check it. Returns a problem."""
    state = desktop.start(task)
    problem = desktop.guard.wait_until_safe()
    if problem:
        return f"guard would stop the run: {problem}"
    if task.group == "calculator":
        example = State(work=state.work)
        task.solve(example)
        expression = example.read_calculator()[0]
        calc = win.find_calculator(desktop.guard) or win.open_calculator(
            desktop.guard)
        calc.press(["Clear"] if task.stale_sum else [])
        if expression.startswith("√"):
            calc.press([*(KEYS[c] for c in expression if c.isdigit()),
                        "Square root"])
        else:
            calc.press(KEYS[c] for c in expression)
        time.sleep(0.3)
    else:
        task.solve(state)
    passed, why = task.check(state)
    return "" if passed else f"check failed: {why}"


def cmd_rehearse(args) -> int:
    tasks = pick(args.tasks)
    countdown(args.countdown, "Rehearsing every task without the agent.")
    desktop = Desktop(set(args.allow_overlay))
    bad = 0
    try:
        for task in tasks:
            if mouse_in_corner():
                print("Stopped: mouse in the corner.")
                return 2
            t0 = time.monotonic()
            try:
                problem = rehearse_task(desktop, task)
            except Exception as e:
                problem = f"{type(e).__name__}: {e}"
            bad += bool(problem)
            print(f"{'FAIL' if problem else 'ok  '} {task.id:22} "
                  f"{time.monotonic() - t0:4.1f} s  {problem}", flush=True)
    finally:
        desktop.close()
    print(f"{len(tasks) - bad} of {len(tasks)} tasks set up, checked and reset")
    return 1 if bad else 0


# --- run: the real thing --------------------------------------------------

def run_info() -> dict[str, Any]:
    def git(*args: str) -> str:
        done = subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True
        )
        return done.stdout.strip()

    return {
        "commit": git("rev-parse", "--short", "HEAD") or "unknown",
        "uncommitted_changes": bool(git("status", "--porcelain", "-uno")),
        "windows": platform.version(),
    }


def run_once(desktop: Desktop, task: Task, folder: Path) -> dict[str, Any]:
    """One agent run: set up, act, check independently."""
    folder.mkdir(parents=True)
    record: dict[str, Any] = {"task": task.id, "group": task.group}
    try:
        state = desktop.start(task)
    except Exception as e:
        return {**record, "outcome": scoring.HARNESS_ERROR, "check": str(e)}
    guard = desktop.guard
    result = folder / "agent.json"
    config = folder / "config.json"
    config.write_text(json.dumps({
        "instruction": task.instruction.format(work=state.work),
        "backdrop": guard.backdrop, "existing": sorted(guard.existing),
        "edge_pids": sorted(guard.edge_pids), "overlays": sorted(guard.overlays),
        "notepad": guard.notepad,
        "trace_dir": str(folder), "result": str(result),
    }), encoding="utf-8")
    timed_out = False
    started = time.time()
    with open(folder / "agent.log", "w", encoding="utf-8") as log:
        try:
            subprocess.run(
                [sys.executable, "-m", "desktop_bench.worker", str(config)],
                cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                timeout=RUN_TIMEOUT_S,
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            )
        except subprocess.TimeoutExpired:
            timed_out = True
    if result.exists():
        record.update(json.loads(result.read_text(encoding="utf-8")))
    elif timed_out:
        record.update(status="timeout", reason=f"over {RUN_TIMEOUT_S} s")
    else:
        return {**record, "outcome": scoring.HARNESS_ERROR,
                "check": "the agent process ended without a result"}
    time.sleep(0.5)   # let a last save or submit land
    try:
        passed, why = task.check(state)
    except Exception as e:
        return {**record, "outcome": scoring.HARNESS_ERROR,
                "check": f"{type(e).__name__}: {e}"}
    record.update(passed=passed, check=why)
    strays = win.close_strays(guard, started)
    if strays:
        record["closed_programs"] = strays
    record["outcome"] = classify(task, record)
    return record


def classify(task: Task, record: dict[str, Any]) -> str:
    if "failsafe" in str(record.get("reason", "")).lower():
        return scoring.INTERRUPTED
    if record.get("guard"):
        # Not the agent's doing if it had not acted, or for a notification or a
        # preview, which Windows fills with the user's own windows.
        if record.get("guard_before_acting") or record["guard"] in (
            win.NOTIFICATION, win.PREVIEW
        ):
            return scoring.INTERRUPTED
        return scoring.LEFT_TEST_AREA
    return scoring.outcome(
        task.expect, record.get("status", ""), bool(record.get("gave_up")),
        record["passed"],
    )


def save(folder: Path, runs: list[dict[str, Any]], info: dict[str, Any]) -> None:
    summary = scoring.summarise(runs)
    for key in ("model", "max_steps", "step_checks", "plan_max", "direct",
                "fast", "warm"):
        seen = sorted({str(r[key]) for r in runs if r.get(key) is not None})
        if seen or key in ("model", "max_steps"):
            info = {**info, key: "+".join(seen) or "unknown"}
    (folder / "summary.json").write_text(
        json.dumps({"info": info, "summary": summary, "runs": runs}, indent=2),
        encoding="utf-8",
    )
    (folder / "summary.md").write_text(
        scoring.markdown(summary, info), encoding="utf-8"
    )


def remaining(
    tasks: list[Task], repeat: int, runs: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[tuple[Task, int]]]:
    """Runs to keep, and what is left. Only uncounted runs are done again:
    a failure by the agent always stays in the result."""
    keep = [r for r in runs if r["outcome"] not in scoring.NOT_COUNTED]
    done = {(r["task"], r["repeat"]) for r in keep}
    # Whole rounds, so stopping early still covers every task evenly.
    plan = [
        (task, rep) for rep in range(1, repeat + 1) for task in tasks
        if (task.id, rep) not in done
    ]
    return keep, plan


def cmd_run(args) -> int:
    if args.warm:
        os.environ["BENCH_WARM"] = "1"
    tasks = pick(args.tasks, args.skip)
    runs: list[dict[str, Any]] = []
    folder = RESULTS / time.strftime("%Y%m%d_%H%M%S")
    if args.resume:
        folder = Path(args.resume).resolve()
        runs = json.loads(
            (folder / "summary.json").read_text(encoding="utf-8"))["runs"]
        args.repeat = max([args.repeat] + [r["repeat"] for r in runs])
    runs, plan = remaining(tasks, args.repeat, runs)
    if not plan:
        print("Nothing left to run.")
        return 0
    print(f"{len(plan)} runs, roughly {len(plan)} minutes. Screenshots of the test windows and taskbar are "
          "sent to the configured model and saved in bench_results/.")
    countdown(args.countdown, "The agent will use the real mouse and keyboard.")
    info = run_info()
    desktop = Desktop(set(args.allow_overlay))
    folder.mkdir(parents=True, exist_ok=True)
    faults = 0
    try:
        for number, (task, rep) in enumerate(plan, 1):
            if mouse_in_corner():
                raise KeyboardInterrupt
            name = f"{task.id}_{rep}"
            tries = len(list(folder.glob(f"{name}*")))
            if tries:
                name += f"_try{tries + 1}"
            record = run_once(desktop, task, folder / name)
            record["repeat"] = rep
            record["commit"] = info["commit"]
            runs.append(record)
            save(folder, runs, info)
            print(f"[{number}/{len(plan)}] {task.id:22} "
                  f"{record['outcome']:15} {record.get('task_s') or '-':>6} s  "
                  f"{record.get('check', '')[:90]}", flush=True)
            if "failsafe" in str(record.get("reason", "")).lower():
                raise KeyboardInterrupt
            faults = faults + 1 if record["outcome"] == scoring.HARNESS_ERROR else 0
            if faults == 2:
                print("Stopping: the benchmark itself failed twice in a row. "
                      "Fix that, then continue with --resume.")
                break
    except KeyboardInterrupt:
        print("Stopped by the user. Finished runs are saved.")
    finally:
        desktop.close()
    if runs:
        print((folder / "summary.md").read_text(encoding="utf-8"))
    print(f"Saved in {folder}")
    return 0


def cmd_compare(a: str, b: str) -> int:
    loaded = [
        json.loads((Path(p) / "summary.json").read_text(encoding="utf-8"))
        for p in (a, b)
    ]
    for name, data in zip("AB", loaded):
        print(f"{name}: " + ", ".join(f"{k}={v}" for k, v in data["info"].items()))
    print(scoring.compare(loaded[0]["summary"], loaded[1]["summary"]))
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="desktop_bench", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    sub.add_parser("check")
    for name in ("rehearse", "run"):
        p = sub.add_parser(name)
        p.add_argument("--tasks", default="", help="comma-separated task names")
        p.add_argument("--countdown", type=int, default=8)
        p.add_argument(
            "--allow-overlay", action="append", default=[], metavar="PROGRAM.EXE",
            help="an always-on-top program that may appear in screenshots",
        )
        if name == "run":
            p.add_argument("--repeat", type=int, default=1)
            p.add_argument(
                "--warm", action="store_true",
                help="open the connection to the model before each task's clock "
                     "starts, as in an agent that is already running")
            p.add_argument("--skip", default="", help="task names to leave out")
            p.add_argument(
                "--resume", default="", metavar="FOLDER",
                help="redo only the runs in this result folder that did not count",
            )
    p = sub.add_parser("compare")
    p.add_argument("a")
    p.add_argument("b")
    args = parser.parse_args(argv)
    if args.command == "list":
        for t in TASKS:
            print(f"{t.id:22} {t.group:11} {t.instruction}")
        return 0
    if args.command == "check":
        return cmd_check()
    if args.command == "compare":
        return cmd_compare(args.a, args.b)
    if sys.platform != "win32":
        raise SystemExit("This command needs Windows.")
    return cmd_rehearse(args) if args.command == "rehearse" else cmd_run(args)


if __name__ == "__main__":
    sys.exit(main())
