"""Benchmark tests: checks, scoring, privacy guard and runner. No desktop use."""

import dataclasses
import json
import sys
import types
import urllib.request
from urllib.parse import urlencode

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

from desktop_bench import __main__ as bench          # noqa: E402
from desktop_bench import scoring, worker            # noqa: E402
from desktop_bench import windows as win             # noqa: E402
from desktop_bench.tasks import TASKS                # noqa: E402


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_check_accepts_only_the_right_result(task, tmp_path):
    assert bench.check_task(task, tmp_path) == []


def test_a_check_that_accepts_anything_is_reported(tmp_path):
    from dataclasses import replace

    broken = replace(TASKS[0], check=lambda state: (True, ""))
    problems = bench.check_task(broken, tmp_path)
    assert "accepts wrong result 1" in problems
    assert "the starting state already decides the result" in problems


# --- Scoring ---------------------------------------------------------------

@pytest.mark.parametrize("expect,status,gave_up,passed,result", [
    ("done", "done", False, True, scoring.SUCCESS),
    ("done", "done", False, False, scoring.FALSE_DONE),
    ("done", "max_steps", False, True, scoring.UNCLAIMED),
    ("done", "max_steps", False, False, scoring.FAILED),
    ("give_up", "failed", True, True, scoring.SUCCESS),
    ("give_up", "done", False, True, scoring.FALSE_DONE),
    # Running out of steps is not the same as recognising it is impossible.
    ("give_up", "max_steps", False, True, scoring.FAILED),
    ("give_up", "failed", True, False, scoring.FAILED),
])
def test_outcomes(expect, status, gave_up, passed, result):
    assert scoring.outcome(expect, status, gave_up, passed) == result


def test_statistics_match_known_values():
    low, high = scoring.wilson(8, 10)
    assert (round(low, 3), round(high, 3)) == (0.490, 0.943)
    assert scoring.wilson(0, 0) == (0.0, 1.0)
    # Fisher's tea-tasting table: 3 of 4 against 1 of 4.
    assert round(scoring.fisher(3, 4, 1, 4), 4) == 0.4857
    assert scoring.fisher(10, 10, 0, 10) < 0.0001


def _run(task, outcome, **kw):
    return {"task": task, "outcome": outcome, "status": "done", "task_s": 30.0,
            "steps": 5, "tokens": 100, **kw}


def test_summary_leaves_out_interrupted_runs():
    s = scoring.summarise([
        _run("a", scoring.SUCCESS), _run("a", scoring.FALSE_DONE, task_s=5.0),
        _run("a", scoring.INTERRUPTED), _run("b", scoring.LEFT_TEST_AREA),
    ])
    o = s["overall"]
    assert (o["passed"], o["runs"], o["not_counted"]) == (1, 3, 1)
    assert (o["false_done"], o["done_claims"]) == (1, 2)
    assert o["median_s_when_passed"] == 30.0
    text = scoring.markdown(s, {"model": "m"})
    assert "1 of 3 runs passed" in text and "Not counted" in text


def test_compare_does_not_overclaim():
    few = scoring.summarise([_run("a", scoring.SUCCESS)] * 2)
    none = scoring.summarise([_run("a", scoring.FAILED)] * 2)
    assert "not enough evidence" in scoring.compare(few, none)
    many = scoring.summarise([_run("a", scoring.SUCCESS)] * 20)
    zero = scoring.summarise([_run("a", scoring.FAILED)] * 20)
    assert "unlikely to be chance" in scoring.compare(many, zero)


# --- Privacy guard ---------------------------------------------------------

BACK = win.Window(1, win.BACKDROP_TITLE, win.BACKDROP_CLASS, "python.exe", 9)
TASKBAR = win.Window(2, "", "Shell_TrayWnd", "explorer.exe", 5)
OLD_FOLDER = win.Window(3, "Private", "CabinetWClass", "explorer.exe", 5)
NEW_FOLDER = win.Window(4, "work", "CabinetWClass", "explorer.exe", 5)
USER_EDGE = win.Window(5, "Bank", "Chrome_WidgetWin_1", "msedge.exe", 50)
TEST_EDGE = win.Window(6, "Benchmark page", "Chrome_WidgetWin_1", "msedge.exe", 60)
CALC = win.Window(
    7, "Calculator", "ApplicationFrameWindow", "applicationframehost.exe", 70)
SETTINGS = win.Window(
    8, "Settings", "ApplicationFrameWindow", "applicationframehost.exe", 70)
TOAST = win.Window(
    10, "New notification", "Windows.UI.Core.CoreWindow",
    "shellexperiencehost.exe", 11)
ALT_TAB = win.Window(12, "", "XamlExplorerHostIslandWindow", "explorer.exe", 5)
OVERLAY = win.Window(13, "OSD", "X", "osd.exe", 14)
CHAT = win.Window(15, "Secret chat", "X", "chat.exe", 16)
GUARD = win.Guard(1, frozenset({3, 5}), frozenset({60}), frozenset({"osd.exe"}))


def test_guard_allows_only_test_windows_above_the_backdrop():
    fine = [OVERLAY, TASKBAR, CALC, NEW_FOLDER, TEST_EDGE, BACK, CHAT, USER_EDGE]
    assert GUARD.problem(fine, CALC) == ""


@pytest.mark.parametrize("window,name", [
    (CHAT, "chat.exe"), (USER_EDGE, "msedge.exe"), (OLD_FOLDER, "explorer.exe"),
    (SETTINGS, "applicationframehost.exe"), (ALT_TAB, win.PREVIEW),
    (TOAST, win.NOTIFICATION),
])
def test_guard_stops_other_windows_without_repeating_titles(window, name):
    assert GUARD.problem([window, CALC, BACK], CALC) == name
    # Also when it has the keyboard but sits behind the backdrop.
    assert GUARD.problem([CALC, BACK, window], window) == name


def test_notepad_is_private_unless_the_task_is_a_notepad_task():
    notepad = win.Window(20, "Untitled - Notepad", "Notepad", "notepad.exe", 21)
    assert GUARD.problem([notepad, BACK], notepad) == "notepad.exe"
    assert not win.is_test_window(notepad, GUARD)      # so it is never closed
    allowed = dataclasses.replace(GUARD, notepad=True)
    assert allowed.problem([notepad, BACK], notepad) == ""


def test_guard_fails_closed_without_a_backdrop():
    assert "backdrop" in GUARD.problem([CALC, TASKBAR], CALC)
    assert "backdrop" in GUARD.problem([], None)


def test_only_windows_opened_by_the_run_may_be_closed():
    closable = [w for w in (
        BACK, TASKBAR, OLD_FOLDER, NEW_FOLDER, USER_EDGE, TEST_EDGE, CALC,
        SETTINGS, TOAST, OVERLAY, CHAT,
    ) if win.is_test_window(w, GUARD)]
    assert closable == [NEW_FOLDER, TEST_EDGE, CALC]


class _FakeAgent(types.SimpleNamespace):
    class TaskAborted(Exception):
        pass


def _fake_agent(log):
    class Capture:
        def snapshot(self):
            log.append("capture")
            return "image"

    class Desk:
        @staticmethod
        def _windows(cls):
            return [1, 2]

        def read(self):
            log.append("direct read")

        def do(self, command):
            log.append("direct act")

    return _FakeAgent(
        direct=types.SimpleNamespace(Desk=Desk),
        _TaskCapture=Capture, bus=types.SimpleNamespace(running=True),
        _ui_task_snapshot=lambda: log.append("controls") or [],
        _perform_action=lambda: log.append("act") or "ok",
    )


def test_minus_sign_as_windows_reads_it_out():
    assert win.normal_expression("Expression is 12.5 Minus ( 3.75=") == "12.5-3.75="


def test_worker_blocks_capture_and_actions_when_unsafe():
    log, problems = [], [""]
    guard = types.SimpleNamespace(wait_until_safe=lambda: problems[-1])
    agent = _fake_agent(log)
    guarded = worker.GuardedAgent(agent, guard)
    assert agent._TaskCapture().snapshot() == "image"
    assert agent._perform_action() == "ok"
    desk = agent.direct.Desk()
    desk.read()
    desk.do({})
    assert guarded.actions == 2
    problems.append("chat.exe")
    for call in (agent._TaskCapture().snapshot, agent._ui_task_snapshot,
                 agent._perform_action, desk.read, lambda: desk.do({})):
        with pytest.raises(agent.TaskAborted):
            call()
    assert log == ["capture", "act", "direct read", "direct act"]
    assert guarded.stopped_by == "chat.exe"
    assert guarded.stopped_before_acting is False
    assert agent.bus.running is False


def test_direct_control_sees_only_test_windows():
    agent = _fake_agent([])
    worker.GuardedAgent(agent, types.SimpleNamespace(
        wait_until_safe=lambda: "", allows_handle=lambda hwnd: hwnd == 2))
    assert agent.direct.Desk()._windows("any") == [2]


def test_worker_drops_a_capture_if_a_window_appears_during_it():
    answers = iter(["", "chat.exe"])
    guard = types.SimpleNamespace(wait_until_safe=lambda: next(answers))
    agent = _fake_agent([])
    guarded = worker.GuardedAgent(agent, guard)
    with pytest.raises(agent.TaskAborted):
        agent._TaskCapture().snapshot()
    assert guarded.stopped_before_acting is True


# --- Runner ----------------------------------------------------------------

@pytest.mark.parametrize("record,expected", [
    ({"guard": "chat.exe", "guard_before_acting": True}, scoring.INTERRUPTED),
    ({"guard": "chat.exe"}, scoring.LEFT_TEST_AREA),
    ({"guard": win.NOTIFICATION}, scoring.INTERRUPTED),
    ({"guard": win.PREVIEW}, scoring.INTERRUPTED),
    ({"reason": "pyautogui FAILSAFE triggered"}, scoring.INTERRUPTED),
    ({"status": "done"}, scoring.SUCCESS),
    ({"status": "timeout"}, scoring.UNCLAIMED),
])
def test_classify(record, expected):
    assert bench.classify(TASKS[0], {"passed": True, **record}) == expected


def test_refuses_a_folder_it_did_not_make(monkeypatch, tmp_path):
    monkeypatch.setenv("PUBLIC", str(tmp_path))
    (tmp_path / "cua-bench").mkdir()
    (tmp_path / "cua-bench" / "mine.txt").write_text("keep")
    with pytest.raises(SystemExit):
        bench.test_root()
    assert (tmp_path / "cua-bench" / "mine.txt").read_text() == "keep"


def test_reset_removes_leftovers(monkeypatch, tmp_path):
    monkeypatch.setenv("PUBLIC", str(tmp_path))
    root = bench.test_root()
    first = bench.reset_work(root)
    (first / "old.txt").write_text("x")
    second = bench.reset_work(root)
    assert list(second.iterdir()) == [] and not first.exists()
    # Explorer keeps view settings per path, so the path must change.
    assert second != first


def test_form_server_records_what_the_page_sends():
    server = bench.FormServer()
    try:
        page = urllib.request.urlopen(server.url + "signup", timeout=5).read()
        assert b"Full name" in page
        body = urlencode({"name": "Test User", "city": ""}).encode()
        urllib.request.urlopen(server.url + "signup", data=body, timeout=5).read()
        assert server.submissions == [{"name": "Test User", "city": ""}]
    finally:
        server.close()


def test_calculator_text_is_normalised():
    assert win.normal_expression("Expression is 47 × 6=") == "47*6="
    assert win.normal_expression("Expression is 1,008 ÷ 14=") == "1008/14="
    assert win.normal_expression("") == ""
    assert win.normal_result("Display is 1,234.5") == "1234.5"


def test_saved_results_can_be_compared(tmp_path, capsys):
    for name, outcome in (("a", scoring.SUCCESS), ("b", scoring.FAILED)):
        folder = tmp_path / name
        folder.mkdir()
        bench.save(folder, [_run("calc_multiply", outcome, model="m",
                                 max_steps=20)], {"commit": "abc"})
        info = json.loads((folder / "summary.json").read_text())["info"]
        assert info == {"commit": "abc", "model": "m", "max_steps": "20"}
    assert bench.main(["compare", str(tmp_path / "a"), str(tmp_path / "b")]) == 0
    assert "A passed 1/1, B passed 0/1" in capsys.readouterr().out


def test_resume_repeats_only_runs_that_did_not_count():
    a, b = TASKS[0], TASKS[1]
    runs = [
        {"task": a.id, "repeat": 1, "outcome": scoring.FAILED},
        {"task": b.id, "repeat": 1, "outcome": scoring.HARNESS_ERROR},
        {"task": a.id, "repeat": 2, "outcome": scoring.INTERRUPTED},
        {"task": b.id, "repeat": 2, "outcome": scoring.LEFT_TEST_AREA},
    ]
    keep, plan = bench.remaining([a, b], 2, runs)
    assert [r["outcome"] for r in keep] == [
        scoring.FAILED, scoring.LEFT_TEST_AREA]
    assert [(t.id, rep) for t, rep in plan] == [(b.id, 1), (a.id, 2)]


def test_only_programs_started_later_count_as_strays():
    import os
    import time

    assert win.started_after(os.getpid(), 0.0)
    assert not win.started_after(os.getpid(), time.time())


def test_cleanup_closes_a_front_window_that_is_not_listed(monkeypatch):
    """Seen live: "Open with" kept the keyboard and blocked every later task."""
    dialog = win.Window(20, "", "X", "openwith.exe", 21)
    state = {"front": dialog}
    closed = []

    def post(hwnd, *_):
        closed.append(hwnd)
        state["front"] = BACK

    monkeypatch.setattr(win, "visible_windows", lambda: [TASKBAR, BACK, CHAT])
    monkeypatch.setattr(win, "foreground", lambda: state["front"])
    monkeypatch.setattr(win.user32, "PostMessageW", post)
    monkeypatch.setattr(win.time, "sleep", lambda s: None)
    win.close_test_windows(GUARD, set())
    assert closed == [20]
