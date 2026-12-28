"""Step checks: facts about each action, stopping, and the progress review."""

import pytest

import agent
import cua_checks as checks
from tests.test_stage1 import CLICK, DONE, _live_shape_stage1, _run


def el(role, name, y=100, **kw):
    found = {"id": "E1", "role": role, "name": name, "x": 100, "y": y,
             "rect": [50, y, 150, y + 20], **kw}
    if role == "text":
        del found["id"]     # plain text can never be a click target
    return found


OLD, NEW = el("listitem", "old-notes.txt", 200), el("listitem", "new-notes.txt")


@pytest.mark.parametrize("before,after,fact", [
    ([el("text", "Display is 1")], [el("text", "Display is 10")],
     'text "Display is 1" -> "Display is 10"'),
    ([NEW, OLD], [NEW], 'gone: listitem "old-notes.txt"'),
    ([NEW], [NEW, el("listitem", "reports", 300)], 'appeared: listitem "reports"'),
    ([el("checkbox", "Gift wrap", state="off")],
     [el("checkbox", "Gift wrap", state="on")],
     'checkbox "Gift wrap" state: "off" -> "on"'),
    ([el("combobox", "Size", value="Small")],
     [el("combobox", "Size", value="Large")],
     'combobox "Size" value: "Small" -> "Large"'),
])
def test_facts_name_what_changed(before, after, fact):
    assert checks.screen_facts(before, after) == [fact]


def test_facts_do_not_invent_changes():
    moved = [dict(NEW, rect=[50, 400, 150, 420]), OLD]
    assert checks.screen_facts([NEW, OLD], moved) == []
    clock = el("taskbar", "Clock 10:01")
    assert checks.screen_facts([NEW, el("taskbar", "Clock 10:00")], [NEW, clock]) == []
    # A cut-off list cannot prove that something is gone.
    assert checks.screen_facts([NEW, OLD], [NEW], complete=False) == []
    assert checks.screen_facts([NEW], [], "A", "A") == []


def test_facts_are_limited_and_keep_the_useful_ones():
    after = [el("button", f"B{i}", i * 30) for i in range(20)]
    after.append(el("listitem", "final.txt", 900))
    facts = checks.screen_facts([NEW], [NEW, *after], "A", "B")
    assert facts[:2] == ['front window: "A" -> "B"',
                         'appeared: listitem "final.txt"']
    assert len(facts) == checks.MAX_FACTS + 1


@pytest.mark.parametrize("expect,shown,met", [
    ("1008", "Display is 1,008", True), ("10", "Display is 100", False),
    ("100", "Display is 10", False), ("Final.txt", "final.txt", True),
    ("72", "Display is 72.5", False), ("", "anything", None),
])
def test_expected_text(expect, shown, met):
    assert checks.expectation_met(expect, [el("text", shown)]) is met


def test_typing_is_blocked_only_where_text_is_lost():
    assert "f2" in checks.typing_problem([el("listitem", "a.txt", focused=True)])
    for role in ("edit", "button", "document"):
        assert checks.typing_problem([el(role, "x", focused=True)]) == ""
    assert checks.typing_problem([el("listitem", "a.txt")]) == ""


def test_watch_notices_idle_actions_and_returning_screens():
    w = checks.ProgressWatch()
    for _ in range(checks.MAX_IDLE_ACTIONS - 1):
        w.note_action(False, "a")
    w.note_action(True, "b")
    assert w.problem() == ""
    for _ in range(checks.MAX_IDLE_ACTIONS):
        w.note_action(False, "b")
    assert "changed nothing" in w.problem()
    w.reviewed()
    assert w.problem() == ""
    for _ in range(checks.MAX_SAME_SCREEN + 1):
        w.note_action(True, "same")
        w.note_action(True, object())
    assert "same screen" in w.problem()


# --- In the task loop -------------------------------------------------------

def _loop(monkeypatch, tmp_path, review, steps=12):
    _state, actions = _live_shape_stage1(monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "TASK_MAX_STEPS", steps)
    prompts = []

    def run(replies, verify=True):
        import asyncio
        n = {"step": 0}

        async def ask(provider, prompt, *args, **kw):
            await asyncio.sleep(0)
            prompts.append((kw["phase"], prompt))
            if kw["phase"] == "review":
                return review
            if kw["phase"] == "verify":
                return {"verified": verify, "reason": "r"}
            n["step"] += 1
            return dict(replies[min(n["step"], len(replies)) - 1])

        monkeypatch.setattr(agent, "_ask_json", ask)

        async def go():
            agent._reset_bus_state()
            return await agent.run_task(
                agent.submit_intent("delete old notes"), "azure")

        return asyncio.run(go())

    return run, actions, prompts


def test_stuck_but_finished_task_is_verified_and_done(monkeypatch, tmp_path):
    run, actions, prompts = _loop(
        monkeypatch, tmp_path,
        {"verdict": "complete", "evidence": "the file is gone", "advice": ""})
    report = run([CLICK])
    assert report["status"] == "done"
    assert len(actions) == checks.MAX_IDLE_ACTIONS
    assert [p for p, _ in prompts][-2:] == ["review", "verify"]
    assert "effect: nothing changed" in prompts[-2][1]
    assert "SCREEN AT START" in prompts[-1][1]


def test_review_cannot_declare_success_on_its_own(monkeypatch, tmp_path):
    run, _, _ = _loop(
        monkeypatch, tmp_path,
        {"verdict": "complete", "evidence": "looks done", "advice": ""})
    assert run([CLICK], verify=False)["status"] != "done"


def test_impossible_task_ends_as_a_deliberate_fail(monkeypatch, tmp_path):
    run, actions, _ = _loop(
        monkeypatch, tmp_path,
        {"verdict": "impossible", "evidence": "no file named summary", "advice": ""})
    report = run([CLICK])
    assert report["status"] == "failed"
    assert report["history"][-1]["action"] == "fail"
    assert "summary" in report["reason"] and len(actions) == 3


def test_a_check_for_a_person_is_not_clicked(monkeypatch, tmp_path):
    run, actions, _ = _loop(monkeypatch, tmp_path, {})
    report = run([{**CLICK, "thought": "I must verify that I am human: "
                                       "tick 'I'm not a robot'"}])
    assert report["status"] == "failed" and actions == []
    assert "only you may" in report["reason"]


def test_agent_stops_when_new_advice_does_not_help(monkeypatch, tmp_path):
    run, actions, prompts = _loop(
        monkeypatch, tmp_path,
        {"verdict": "continue", "evidence": "not done", "advice": "use F2"},
        steps=20)
    report = run([CLICK])
    assert report["status"] == "stuck"
    assert report["history"][-1]["action"] == "click"   # not a give-up
    assert len(actions) == checks.MAX_IDLE_ACTIONS * (agent.TASK_MAX_REVIEWS + 1)
    assert any("PROGRESS REVIEW" in p and "use F2" in p
               for phase, p in prompts if phase == "step")


def test_text_is_not_typed_at_a_selected_file(monkeypatch, tmp_path):
    run, actions, prompts = _loop(monkeypatch, tmp_path, {})
    monkeypatch.setattr(
        agent, "_ui_task_snapshot",
        lambda timeout=2.5: [el("listitem", "bravo.dat", focused=True)])
    run([{"thought": "", "memory": "", "action": "type", "text": "biggest.dat"},
         DONE])
    assert actions == []
    assert any("cannot take text" in p for _, p in prompts)


def test_old_loop_is_still_available(monkeypatch, tmp_path):
    monkeypatch.setattr(agent, "TASK_STEP_CHECKS", False)
    run, actions, prompts = _loop(monkeypatch, tmp_path, {}, steps=5)
    assert run([CLICK])["status"] == "max_steps"
    assert len(actions) == 5
    assert all(p == "step" and "effect:" not in text for p, text in prompts)
    assert "effect:" not in agent._build_task_static_prompt()


def test_text_and_states_reach_the_prompt_without_ids():
    block = "\n".join(agent._format_elements_block([
        el("checkbox", "Gift wrap", state="on"),
        el("text", "Display is 10"),
    ]))
    assert "[on]" in block and "Display is 10" in block and "1 controls" in block


# --- Short plans ------------------------------------------------------------

def step(action, target="", text="", expect=""):
    return {"action": action, "target": target, "text": text, "expect": expect}


@pytest.mark.parametrize("planned,screen,why", [
    (step("click", "Rename"), [el("button", "Rename")], ""),
    (step("click", "Rename"), [], "was not on screen"),
    (step("click", "backup"), [el("listitem", "backup"), el("treeitem", "backup")],
     "several"),
    (step("click", "Place order"), [el("button", "Place order")], "own decision"),
    (step("click", "Delete"), [el("button", "Delete")], "own decision"),
    (step("type", text="a.txt"), [el("edit", "Name", focused=True)], ""),
    (step("type", text="a.txt"), [el("listitem", "b", focused=True)], "no text box"),
    (step("key", text="Enter"), [el("edit", "Name", focused=True)], ""),
    (step("key", text="enter"), [el("document", "Page")], "own decision"),
    (step("key", text="delete"), [], "own decision"),
    (step("key", text="alt+f4"), [], "own decision"),
])
def test_planned_steps_are_checked_against_the_current_screen(planned, screen, why):
    command, problem = checks.plan_command(planned, screen)
    assert (command is None) == bool(why)
    assert why in problem


def test_plan_stops_on_any_surprise():
    def ok(facts, expect, seen, window, before=(), after=()):
        return checks.plan_stop_reason(
            facts, expect, seen, window, step("type", text="a"), before, after)

    box = [el("edit", "Name", focused=True)]
    assert ok(["x"], "rename mode", False, False, [NEW], box) == ""
    assert ok(["x"], "rename mode", False, False, box, box)   # proves nothing
    assert ok(["x"], "rename mode", False, True, [NEW], box)
    assert ok(["appeared"], "x", True, False) == ""
    assert ok(["appeared"], "", None, False) == ""
    assert ok([], "x", True, False)
    assert ok(["appeared"], "x", False, False)
    assert ok(["appeared"], "", None, True)
    assert ok(["appeared"], "x", True, True) == ""


def test_plan_is_cut_at_the_first_unusable_step():
    good = step("click", "One")
    assert checks.plan_steps([good, step("done"), good], 3) == [good]
    assert checks.plan_steps([good] * 5, 3) == [good] * 3
    by_id = checks.plan_steps([step("click", "E1")], 3, [el("button", "Zero")])
    assert by_id == [step("click", "Zero")]
    assert checks.plan_steps("nonsense", 3) == checks.plan_steps(None, 3) == []


def _calculator(monkeypatch, tmp_path, works=lambda n: True):
    """A pretend calculator whose display follows the clicks."""
    run, actions, prompts = _loop(monkeypatch, tmp_path, {})
    monkeypatch.setattr(agent, "TASK_PLAN_MAX", 4)
    shown = {"text": "0", "clicks": 0}
    names = {"One": "1", "Zero": "0", "Eight": "8"}

    def screen(timeout=2.5):
        keys = [dict(el("button", n, 100 + 50 * i), id=f"E{i}")
                for i, n in enumerate(names)]
        return keys + [el("text", f"Display is {shown['text']}", 20)]

    def act(params, size, dry=False):
        actions.append(params["element_name"])
        shown["clicks"] += 1
        if works(shown["clicks"]):
            shown["text"] = (shown["text"] + names[params["element_name"]]).lstrip("0")
        return "clicked"

    monkeypatch.setattr(agent, "_ui_task_snapshot", screen)
    monkeypatch.setattr(agent, "_perform_action", act)
    first = {"thought": "", "memory": "", "action": "click", "element_id": "E0",
             "expect": "1", "then": [step("click", "Zero", expect="10"),
                                     step("click", "Zero", expect="100"),
                                     step("click", "Eight", expect="1008")]}
    return run, actions, prompts, shown, first


def test_plan_runs_with_one_model_call(monkeypatch, tmp_path):
    run, actions, prompts, shown, first = _calculator(monkeypatch, tmp_path)
    report = run([first, DONE])
    assert report["status"] == "done" and shown["text"] == "1008"
    assert actions == ["One", "Zero", "Zero", "Eight"]
    assert [p for p, _ in prompts].count("step") == 2
    assert report["metrics"]["causal_summary"]["planned_actions"] == 3


def test_plan_stops_when_a_click_does_not_register(monkeypatch, tmp_path):
    run, actions, prompts, shown, first = _calculator(
        monkeypatch, tmp_path, works=lambda n: n != 2)
    run([first, DONE])
    assert actions == ["One", "Zero"] and shown["text"] == "1"
    assert "plan stopped here" in [t for p, t in prompts if p == "step"][-1]


def test_plans_are_ignored_unless_switched_on(monkeypatch, tmp_path):
    run, actions, _prompts, _shown, first = _calculator(monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "TASK_PLAN_MAX", 1)
    run([first, DONE])
    assert actions == ["One"]
    assert not {"then", "expect"} & set(agent._task_step_schema()["properties"])
