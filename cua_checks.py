"""Step checks: what an action really changed, and when to stop.

Everything here compares two reads of the Windows accessibility tree. No model
is involved, so the task loop can use these results as facts.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from typing import Any, Optional

from cua_runtime import RiskClass, classify_risk

MAX_FACTS = 8
# Mean brightness change (0-255) below which the screen counts as unchanged.
# In the 27 December benchmark every wasted action measured 0.00.
NOTHING_CHANGED_DIFF = 0.02
MAX_IDLE_ACTIONS = 3      # actions in a row that changed nothing
MAX_SAME_SCREEN = 3       # times one exact screen may come back

# Most useful first when there are too many facts to list.
_ROLE_ORDER = {
    "text": 0, "listitem": 0, "edit": 0, "document": 0, "combobox": 0,
    "checkbox": 0, "radio": 0, "menuitem": 1,
}


def _own(elements: list[dict]) -> list[dict]:
    """Controls of the front window; the taskbar is not part of the task."""
    return [e for e in elements if e.get("role") != "taskbar"]


def _label(e: dict) -> str:
    return f'{e.get("role", "")} "{e.get("name", "")}"'


def _key(e: dict) -> tuple[str, str]:
    return e.get("role", ""), e.get("name", "")


def _same_place(a: dict, b: dict) -> bool:
    ra, rb = a.get("rect") or [], b.get("rect") or []
    return len(ra) == 4 and len(rb) == 4 and all(
        abs(x - y) <= 3 for x, y in zip(ra[:2], rb[:2])
    )


def screen_facts(
    before: list[dict], after: list[dict], fg_before: str = "",
    fg_after: str = "", complete: bool = True,
) -> list[str]:
    """List what changed between two reads, most useful first.

    `complete=False` means a read was cut short, so a missing control proves
    nothing and is not reported as gone.
    """
    facts: list[tuple[int, str]] = []
    if fg_after and fg_after != fg_before:
        facts.append((-1, f'front window: "{fg_before}" -> "{fg_after}"'))
    if not before or not after:
        return [text for _, text in facts]
    old, new = _own(before), _own(after)

    old_by_key: dict[tuple, list[dict]] = {}
    for e in old:
        old_by_key.setdefault(_key(e), []).append(e)
    seen_new = Counter(_key(e) for e in new)
    for e in new:
        match = old_by_key.get(_key(e), [])
        if len(match) != 1 or seen_new[_key(e)] != 1:
            continue
        was = match[0]
        for field in ("value", "state"):
            a, b = str(was.get(field) or ""), str(e.get(field) or "")
            if a != b:
                facts.append((
                    0, f'{_label(e)} {field}: "{a[:120]}" -> "{b[:120]}"'
                ))

    old_count = Counter(_key(e) for e in old)
    appeared, gone = [], []
    left = Counter(old_count)
    for e in new:
        if left[_key(e)] > 0:
            left[_key(e)] -= 1
        else:
            appeared.append(e)
    left = Counter(seen_new)
    for e in old:
        if left[_key(e)] > 0:
            left[_key(e)] -= 1
        else:
            gone.append(e)
    # One control replaced by another of the same kind in the same place is a
    # changed text: a display, a renamed file, a label.
    for e in list(appeared):
        was = next((
            g for g in gone
            if g.get("role") == e.get("role") and _same_place(g, e)
        ), None)
        if was is not None:
            gone.remove(was)
            appeared.remove(e)
            facts.append((
                _ROLE_ORDER.get(e.get("role", ""), 2),
                f'{e.get("role")} "{was.get("name")}" -> "{e.get("name")}"',
            ))
    facts += [
        (_ROLE_ORDER.get(e.get("role", ""), 2), f"appeared: {_label(e)}")
        for e in appeared
    ]
    if complete:
        facts += [
            (_ROLE_ORDER.get(e.get("role", ""), 2), f"gone: {_label(e)}")
            for e in gone
        ]

    focus_old = next((_label(e) for e in old if e.get("focused")), "")
    focus_new = next((_label(e) for e in new if e.get("focused")), "")
    if focus_new and focus_new != focus_old:
        facts.append((1, f"keyboard focus: {focus_new}"))

    facts.sort(key=lambda f: f[0])
    out = [text for _, text in facts[:MAX_FACTS]]
    if len(facts) > MAX_FACTS:
        out.append(f"and {len(facts) - MAX_FACTS} smaller changes")
    return out


def _plain(text: Any) -> str:
    """For comparing text: ignores case, spacing and digit grouping."""
    text = re.sub(r"(?<=\d),(?=\d{3})", "", str(text or "").casefold())
    return re.sub(r"[\s\u200e\u200f\u202a-\u202e\u2066-\u2069]+", "", text)


def expectation_met(
    expect: str, elements: list[dict], fg_title: str = ""
) -> Optional[bool]:
    """Is the text the model predicted on screen now? None if not predicted."""
    want = _plain(expect)
    if not want:
        return None
    pattern = re.escape(want)
    if want.replace(".", "", 1).isdigit():
        pattern = rf"(?<![\d.]){pattern}(?!\d|\.\d)"   # 10 is not 100
    seen = re.compile(pattern).search
    if seen(_plain(fg_title)):
        return True
    return any(
        seen(_plain(e.get(field)))
        for e in _own(elements) for field in ("name", "value")
    )


def typing_problem(elements: list[dict]) -> str:
    """Typing at a selected file or tree entry is lost, or triggers shortcuts."""
    focused = next((e for e in elements if e.get("focused")), None)
    if focused is None or focused.get("role") not in ("listitem", "treeitem"):
        return ""
    return (
        f"keyboard focus is on {_label(focused)}, which cannot take text. "
        "Focus a text box first; to rename a selected file press f2"
    )


def screen_key(elements: list[dict], fg_title: str) -> str:
    """Identifies a screen by its controls, ignoring focus and position."""
    rows = sorted(
        "|".join(str(e.get(k) or "") for k in ("role", "name", "value", "state"))
        for e in _own(elements)
    )
    return hashlib.sha1("\n".join([fg_title, *rows]).encode()).hexdigest()


class ProgressWatch:
    """Notices when the agent is going round in circles."""

    def __init__(self) -> None:
        self._idle = 0
        self._screens: Counter[str] = Counter()
        self.reviews = 0

    def note_start(self, key: str) -> None:
        self._screens[key] += 1

    def note_no_effect(self) -> None:
        self._idle += 1

    def note_action(self, had_effect: bool, key: str) -> None:
        if had_effect:
            self._idle = 0
            self._screens[key] += 1
        else:
            self._idle += 1

    def problem(self) -> str:
        """Why progress should be reviewed now, or empty."""
        if self._idle >= MAX_IDLE_ACTIONS:
            return f"the last {self._idle} actions changed nothing"
        most = max(self._screens.values(), default=0)
        if most > MAX_SAME_SCREEN:
            return f"the same screen has come back {most} times"
        return ""

    def reviewed(self) -> None:
        self.reviews += 1
        self._idle = 0
        self._screens.clear()


# --- Short plans ------------------------------------------------------------
# The model may add a few follow-up actions to its reply. Each one runs only if
# the action before it did what was expected; otherwise the model decides again.

PLAN_ACTIONS = ("click", "double_click", "right_click", "type", "key")
# Keys that can be undone or only move around. "delete" is left out on purpose.
PLAN_KEYS = {
    "enter", "tab", "shift+tab", "esc", "escape", "up", "down", "left",
    "right", "home", "end", "f2", "ctrl+a", "ctrl+c", "ctrl+x", "ctrl+v",
    "ctrl+l",
}


def plan_steps(
    raw: Any, limit: int, elements: Optional[list[dict]] = None
) -> list[dict]:
    """Follow-up actions from a model reply, cut at the first unusable one."""
    # E-ids change with every read, so keep the name an id stands for now.
    names = {e.get("id"): e.get("name", "") for e in elements or []}
    steps: list[dict] = []
    for item in raw if isinstance(raw, list) else []:
        if len(steps) >= limit or not isinstance(item, dict):
            break
        step = {
            k: str(item.get(k) or "").strip()
            for k in ("action", "target", "expect")
        }
        step["target"] = names.get(step["target"], step["target"])
        step["text"] = str(item.get("text") or "")
        pointer = step["action"] not in ("type", "key")
        if step["action"] not in PLAN_ACTIONS or not (
            step["target"] if pointer else step["text"].strip()
        ):
            break
        steps.append(step)
    return steps


def plan_command(step: dict, elements: list[dict]) -> tuple[Optional[dict], str]:
    """Turn a planned step into a command for the screen as it is now."""
    action, text = step["action"], step["text"]
    command = {"action": action, "text": text, "expect": step["expect"],
               "thought": "planned follow-up", "memory": ""}
    if action == "type":
        focused = next((e for e in elements if e.get("focused")), {})
        if focused.get("role") not in ("edit", "combobox", "document"):
            return None, "no text box had keyboard focus for the planned text"
    elif action == "key":
        key = "".join(text.lower().split())
        if key not in PLAN_KEYS:
            return None, f'the key "{text}" needs its own decision'
        if key == "enter" and any(e.get("role") == "document" for e in elements):
            # On a web page or in a message, enter may submit or send.
            return None, "enter on a page or document needs its own decision"
    else:
        want = _plain(step["target"])
        found = [
            e for e in _own(elements)
            if e.get("id") and _plain(e.get("name")) == want
        ]
        if len(found) != 1:
            how = "was not on screen" if not found else "matched several controls"
            return None, f'the planned target "{step["target"]}" {how}'
        command["element_id"] = found[0]["id"]
        if classify_risk(
            {"action": action}, element_name=found[0]["name"]
        ) is RiskClass.IRREVERSIBLE_OUTBOUND:
            return None, f'"{found[0]["name"]}" needs its own decision'
    return command, ""


def plan_stop_reason(
    facts: list[str], expect: str, seen: Optional[bool], window_changed: bool,
    following: dict, before: list[dict], after: list[dict],
) -> str:
    """Why the rest of a plan must not run, or empty if all went as expected."""
    if not facts:
        return "the last action changed no control or text"
    if following["action"] != "key" and not window_changed and (
        plan_command(following, before)[0] is None
        and plan_command(following, after)[0] is not None
    ):
        # The action made the next one possible, for example by opening its
        # menu or text box. That is better proof than the predicted text.
        return ""
    if seen is False:
        return f'"{expect}" did not appear'
    if window_changed and not seen:
        return "a different window came to the front"
    return ""


def contents(elements: list[dict], limit: int = 40) -> str:
    """Short list of what a screen held, for comparing start and end."""
    rows = []
    for e in _own(elements):
        if e.get("role") not in _ROLE_ORDER or e.get("role") == "menuitem":
            continue
        extra = "".join(
            f' {k}="{str(e[k])[:80]}"' for k in ("value", "state") if e.get(k)
        )
        rows.append(_label(e) + extra)
    more = f"; and {len(rows) - limit} more" if len(rows) > limit else ""
    return ("; ".join(rows[:limit]) or "(no readable controls)") + more
