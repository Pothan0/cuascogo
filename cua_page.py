"""Direct control of the web page in a visible Chromium browser window.

Fields, dropdowns, checkboxes and buttons are used through Windows (UI
Automation), without the mouse, and read back afterwards. These rules hold
whatever the model or the page says:

- only a page that is really visible on screen is read
- buttons that delete, pay, send, share, accept and so on, and checkboxes that
  share or accept, need the user's own words
- passwords are never read or filled in, and nothing is sent while one is empty
- checks that the visitor is a person are left to the user
- "the second Edit button" is only pressed if it is still in the same row
"""

from __future__ import annotations

import ctypes
import re
import time
from ctypes import wintypes as wt
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

BROWSERS = {"msedge.exe", "chrome.exe", "brave.exe", "vivaldi.exe", "opera.exe"}
WINDOW_CLASS = "Chrome_WidgetWin_1"
MAX_LINES, MAX_CHARS = 250, 9000          # what the model is shown at once
START_LINES, START_CHARS = 150, 5500      # of a longer page, plus what matches
MAX_MATCHES = 40
CONTROLS = ("field", "password", "dropdown", "date", "slider", "checkbox",
            "radio", "button", "link", "file")
PRESSABLE = ("button", "link")
NO_CHANGE_S = 4.0        # how long a press may take to show anything

HUMAN_CHECK = "the website checks that a person is there, and only you may do that"
_HUMAN = re.compile(
    r"\b(verify|confirm|prove|check\w*)\b.{0,30}\b(human|robot)\b|"
    r"\b(not|are you) an? (ro)?bot\b|\bre?-?captcha\b|\bhcaptcha\b|\bcaptcha\b|"
    r"\bhuman verification\b", re.I)

# Browsers split a date or time field into parts: "Hours Start time", ...
_PICKER = re.compile(r"^Show (?:.+ )?picker(?: (.*))?$")
_PARTS = ("Year", "Month", "Day", "Hours", "Minutes", "Seconds", "AM/PM")

# A control named with one word of a group needs a word of that group from the
# user. English only.
_RISKS = [re.compile(rf"\b({words})\b", re.I) for words in (
    r"delet\w*|remov\w*|eras\w*|discard\w*|trash|wip(?:e|es|ing)|reset\w*|destroy\w*",
    r"pay\w*|paid|buy\w*|bought|purchas\w*|orders?|ordering|check ?out|"
    r"subscrib\w*|donat\w*|bid",
    r"send\w*|sent|posts?|posting|publish\w*|shar(?:e|es|ing)|tweet\w*|repl(?:y|ies)|"
    r"forward\w*|e?mail\w*|invit\w*|message\w*",
    r"transfer\w*|withdraw\w*|wire|trade|sell\w*",
    r"cancel\w* \w+|unsubscrib\w*|deactivat\w*|terminat\w*|uninstall\w*",
    r"accept\w*|agree\w*|consent\w*|authori[sz]\w*|allow\w*|grant\w*|approv\w*|"
    r"permi\w*",
    r"download\w*|install\w*|upload\w*",
)]
_WEB_WORDS = re.compile(
    r"\b(web\w*|pages?|sites?|forms?|browser|online|url|links?|tab|edge|chrome|"
    r"brave)\b", re.I)


# Buttons that would send a form without its password.
_SENDS = re.compile(
    r"\b(sign ?(in|up|on)|log ?(in|on)|submit|continue|next|register|create|"
    r"save|confirm|finish|ok|go)\b", re.I)


class CommandError(Exception):
    """The command was not carried out; the text tells the model why."""


class NotAllowed(CommandError):
    """It could be done, but the user has not asked for it."""


class NotAsked(NotAllowed):
    """Something risky the user did not mention, so the page may have asked."""


def asks_for_a_person(text: str) -> bool:
    """A check meant to keep programs out, such as "I'm not a robot"."""
    return bool(_HUMAN.search(text))


def about_the_web(instruction: str) -> bool:
    return bool(_WEB_WORDS.search(instruction))


def require_asked(name: str, instruction: str) -> None:
    for risk in _RISKS:
        found = risk.search(name)
        if found and not risk.search(instruction):
            raise NotAsked(
                f"{name!r} was not used: the user did not ask to "
                f"{found.group().lower()} anything")


# --- What is on the page --------------------------------------------------

@dataclass
class Control:
    kind: str                       # one of CONTROLS, or "text"
    name: str
    value: str = ""
    enabled: bool = True
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)
    element: Any = None
    number: int = 0                 # of a part of a date
    url: str = ""                   # where a link leads
    label: str = ""                 # the name, numbered if it is not unique
    context: str = ""               # the text of its row
    parts: dict[str, "Control"] = field(default_factory=dict)   # of a date

    def line(self) -> str:
        off = "" if self.enabled else " (disabled)"
        if self.kind == "text":
            return self.name
        if self.kind == "password":
            return f'password field "{self.label}" (only the user fills this in)'
        if self.kind == "file":
            return f'file upload "{self.label}" (only the user chooses files)'
        if self.kind == "date":
            return (f'date field "{self.label}" = "{self.value}" '
                    f"(write it as {date_format(self.parts)}){off}")
        if self.kind in ("field", "dropdown", "slider"):
            return f'{self.kind} "{self.label}" = "{self.value}"{off}'
        if self.kind in ("checkbox", "radio"):
            return f'{self.kind} "{self.label}": {self.value}{off}'
        state = f" ({self.value})" if self.value else ""
        return f'{self.kind} "{self.label}"{state}{off}'


def date_format(parts: Iterable[str]) -> str:
    day = "-".join(t for p, t in (
        ("Year", "YYYY"), ("Month", "MM"), ("Day", "DD")) if p in parts)
    clock = ":".join(t for p, t in (
        ("Hours", "HH"), ("Minutes", "MM"), ("Seconds", "SS")) if p in parts)
    return " ".join(t for t in (day, clock) if t)


def date_value(parts: dict[str, Control]) -> str:
    """The date in the parts, because browsers report the old one as a whole."""
    if any(c.value in ("", "0", "--") for p, c in parts.items() if p != "AM/PM"):
        return ""   # an empty part reads "0", midnight reads "00"
    text = date_format(parts)
    hours = parts.get("Hours")
    for name, mark in (("Year", "YYYY"), ("Day", "DD"), ("Seconds", "SS")):
        if name in parts:
            text = text.replace(mark, f"{parts[name].number:0{len(mark)}d}", 1)
    if "Month" in parts:
        text = text.replace("MM", f"{parts['Month'].number:02d}", 1)
    if hours is not None:
        hour = hours.number
        if "AM/PM" in parts:
            hour = hour % 12 + 12 * parts["AM/PM"].value.upper().startswith("P")
        text = text.replace("HH", f"{hour:02d}", 1)
    if "Minutes" in parts:
        text = text.replace("MM", f"{parts['Minutes'].number:02d}", 1)
    return text


def split_date(text: str, parts: Iterable[str]) -> dict[str, str]:
    """What to type into each part, for a text in the field's own format."""
    parts = list(parts)
    form = date_format(parts)
    text = " ".join(str(text).replace("T", " ").split())
    if len(text) != len(form) or any(
        a != b if b in "-: " else not a.isdigit() for a, b in zip(text, form)
    ):
        raise CommandError(f"write it as {form}")
    numbers = iter(re.findall(r"\d+", text))
    typed = {p: next(numbers) for p in _PARTS[:6] if p in parts}
    if "AM/PM" in parts:
        hour = int(typed["Hours"])
        typed["AM/PM"] = "p" if hour >= 12 else "a"
        typed["Hours"] = f"{hour % 12 or 12:02d}"
    return typed


def join_dates(items: list[Control]) -> list[Control]:
    """Turn the parts of each date or time field into one control."""
    out: list[Control] = []
    for item in items:
        picker = _PICKER.match(item.name) if item.kind == "button" else None
        if picker is None:
            out.append(item)
            continue
        label, kept, parts = picker.group(1) or "", list(out), {}
        while out and (out[-1].kind == "number" or (
            out[-1].kind == "text" and not any(map(str.isalnum, out[-1].name)))
        ):
            last = out.pop()
            name = next((p for p in _PARTS
                         if last.name == f"{p} {label}".strip()), None)
            if last.kind == "number":
                if name is None or name in parts:
                    out.append(last)
                    break
                parts[name] = last
        if not parts:
            out = kept + [item]
            continue
        if out and out[-1].kind == "field" and out[-1].name == label:
            out.pop()
        first = parts[next(reversed(parts))]
        out.append(Control(
            "date", label, date_value(parts), first.enabled, first.rect,
            parts=dict(reversed(parts.items()))))
    for item in out:
        if item.kind == "number":
            item.kind = "field"
    return out


def _inside(inner: tuple, outer: tuple) -> bool:
    x, y = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
    return outer[0] <= x <= outer[2] and outer[1] <= y <= outer[3]


def _same_line(a: tuple, b: tuple) -> bool:
    """One sentence that the browser split, for example around code words."""
    shared = min(a[3], b[3]) - max(a[1], b[1])
    return shared > 0.5 * min(a[3] - a[1], b[3] - b[1])


def arrange(items: list[Control], rows: list[tuple]) -> list[list[Control]]:
    """Group a table row into one line, then number repeated names."""
    lines: list[list[Control]] = []
    current: Optional[tuple] = None
    previous: Optional[Control] = None
    for i, item in enumerate(items):
        after = items[i + 1] if i + 1 < len(items) else None
        if item.kind == "text" and after is not None and \
                after.kind != "text" and after.name == item.name:
            continue   # a label that the control repeats
        row = next((r for r in rows if _inside(item.rect, r)), None)
        if row is not None and row == current:
            if any(o.kind == "text" and item.kind == "text" and item.name in o.name
                   for o in lines[-1]):
                continue   # text inside a cell that is already there
            lines[-1].append(item)
        elif row is None and current is None and previous is not None and \
                previous.kind == item.kind == "text" and \
                _same_line(previous.rect, item.rect) and \
                len(lines[-1][-1].name) < 600:
            lines[-1][-1].name += " " + item.name
        else:
            lines.append([item])
        current, previous = row, item
    totals: dict[str, int] = {}
    controls = [c for line in lines for c in line if c.kind != "text"]
    for c in controls:
        c.name = c.name or f"unnamed {c.kind}"
        totals[c.name.lower()] = totals.get(c.name.lower(), 0) + 1
    seen: dict[str, int] = {}
    for line in lines:
        text = " | ".join(o.name for o in line if o.kind == "text")
        for c in line:
            c.context = text
            if c.kind == "text":
                continue
            key = c.name.lower()
            seen[key] = seen.get(key, 0) + 1
            c.label = f"{c.name} #{seen[key]}" if totals[key] > 1 else c.name
    return lines


def all_lines(lines: list[list[Control]], with_text: bool = True) -> list[str]:
    if not with_text:
        lines = [[c for c in line if c.kind != "text"] for line in lines]
    return [" | ".join(c.line() for c in line) for line in lines if line]


def is_long(out: list[str]) -> bool:
    return len(out) > MAX_LINES or sum(map(len, out)) + len(out) > MAX_CHARS


# Words that say what to do, not what to look for.
_COMMON = set("""the and for with from that this then into onto page pages open web
site website browser please find search show press click choose select enter fill
set put submit save send which what when where who how does have has are was were
its his her their about user name named button link field box form""".split())


def words_of(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", text.lower())
            if len(w) > 2 and w not in _COMMON or w.isdigit()}


def matching(out: list[str], wanted: str) -> list[int]:
    """Numbers of the lines that fit best, in the order of the page."""
    words = words_of(wanted) or set(re.findall(r"\w+", wanted.lower()))
    held = [words & set(re.findall(r"\w+", line.lower())) for line in out]
    # A word on many lines says little about any of them.
    weight = {w: 1.0 / max(1, sum(w in h for h in held)) ** 0.5 for w in words}
    phrase = " ".join(wanted.lower().split())
    scores = [sum(weight[w] for w in sorted(h)) + 2.0 * (phrase in line.lower())
              for h, line in zip(held, out)]
    enough = 0.5 * max(scores, default=0)
    best = sorted((i for i, s in enumerate(scores) if s > 0 and s >= enough),
                  key=lambda i: (-scores[i], i))
    return sorted(best[:MAX_MATCHES])


def render(lines: list[list[Control]], with_text: bool = True,
           wanted: str = "") -> str:
    """The page, or the start of a long one with the lines that fit `wanted`."""
    out = all_lines(lines, with_text)
    if not is_long(out):
        return "\n".join(out)
    start, used = 0, 0
    while start < min(len(out), START_LINES) and used < START_CHARS:
        used += len(out[start]) + 1
        start += 1
    # Each match with its neighbours; more of them if there are few matches,
    # because an answer often follows the heading that matches.
    found = [i for i in matching(out, wanted) if i >= start]
    after = max(1, min(15, 80 // max(1, len(found))))
    near = sorted({j for i in found for j in range(i - 1, i + after + 1)
                   if start <= j < len(out)})
    parts, last = out[:start], start - 1
    for j in near:
        used += len(out[j]) + 1
        if used > MAX_CHARS:
            break
        if j != last + 1:
            parts.append("(...)")
        parts.append(out[j])
        last = j
    parts.append(f"(long page: {len(out)} lines, only the start and lines that fit "
                 "the task or search are shown; find_on_page shows others)")
    return "\n".join(parts)


_LINE = re.compile(r'(?:password |date )?(?:field|dropdown|slider|checkbox|radio|'
                   r'button|link) "(.+)"$')


def find(lines: list[list[Control]], label: str, kinds: Iterable[str]) -> Control:
    wanted = str(label or "").strip().lower()
    whole_line = _LINE.match(wanted)   # link "Help" instead of Help
    if whole_line:
        wanted = whole_line.group(1)
    fitting = [c for line in lines for c in line if c.kind in kinds]
    exact = [c for c in fitting if c.label.lower() == wanted]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:   # cannot happen with numbered labels
        raise CommandError(f"{label!r} is on the page more than once")
    named = [c for c in fitting if c.name.lower() == wanted]
    if named and named[0].url and len({(c.kind, c.url) for c in named}) == 1:
        return named[0]   # the same link several times
    same = [c.label for c in named]
    if same:
        raise CommandError(f"there are several {label!r}; use one of: "
                           f"{', '.join(same[:20])}")
    raise CommandError(
        f"there is no {' or '.join(kinds)} named {label!r}. There are: "
        f"{', '.join(c.label for c in fitting[:30]) or '(none)'}")


def is_substitute(asked: str, option: str) -> bool:
    """Whether this is another option, not the same one written differently."""
    a, b = (set(re.findall(r"\w+", t.lower())) for t in (asked, option))
    return not (a and b and (a <= b or b <= a))


def leads_within(url: str, page: str) -> bool:
    """A link to another part of the same page, not a button or an app's route."""
    target, _, part = url.partition("#")
    return bool(part) and part[0] not in "/!" and target == page.partition("#")[0]


def same_text(shown: str, wanted: str) -> bool:
    """Equal, or only formatted by the page, like (555) 0199 for 5550199."""
    def plain(text: str) -> str:
        return "".join(ch for ch in text.lower() if ch.isalnum())

    shown, wanted = (" ".join(t.split()) for t in (shown, wanted))
    return shown == wanted or bool(plain(wanted)) and plain(shown) == plain(wanted)


# --- The browser window ---------------------------------------------------

def is_shown(hwnd: int) -> bool:
    """Neither minimised, hidden nor on another virtual desktop."""
    user32 = ctypes.windll.user32
    if user32.IsIconic(wt.HWND(hwnd)) or not user32.IsWindowVisible(wt.HWND(hwnd)):
        return False
    cloaked = wt.DWORD()
    ctypes.windll.dwmapi.DwmGetWindowAttribute(
        wt.HWND(hwnd), 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    return not cloaked.value


def is_on_screen(hwnd: int) -> bool:
    """The user can see most of it, so it is not behind other windows."""
    if not is_shown(hwnd):
        return False
    user32 = ctypes.windll.user32
    user32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
    user32.MonitorFromPoint.restype = wt.HMONITOR
    user32.WindowFromPoint.argtypes = [wt.POINT]
    user32.WindowFromPoint.restype = wt.HWND
    user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
    user32.GetAncestor.restype = wt.HWND
    r = wt.RECT()
    user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    seen = 0
    for fx, fy in ((.5, .5), (.25, .3), (.75, .3), (.25, .7), (.75, .7)):
        point = wt.POINT(int(r.left + w * fx), int(r.top + h * fy))
        # Windows also answers for places that are on no monitor.
        seen += bool(user32.MonitorFromPoint(point, 0)) and \
            user32.GetAncestor(user32.WindowFromPoint(point), 2) == hwnd
    return seen >= 3


def process_of(hwnd: int) -> str:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    pid = wt.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)
    if not handle:
        return ""
    try:
        size = wt.DWORD(1024)
        name = ctypes.create_unicode_buffer(size.value)
        kernel32.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size))
        return name.value.rpartition("\\")[2].lower()
    finally:
        kernel32.CloseHandle(handle)


def find_window(windows: list[int]) -> Optional[int]:
    """The front-most browser window, only if the user can see it."""
    for hwnd in windows:
        if process_of(hwnd) in BROWSERS and is_shown(hwnd):
            return hwnd if is_on_screen(hwnd) else None
    return None


class Page:
    """The page in one browser window. Use from the thread that made it."""

    def __init__(self, uia, UIA, hwnd: int, instruction: str):
        self._uia, self._UIA, self._hwnd = uia, UIA, hwnd
        self._begin(instruction)
        self._kinds = {
            UIA.UIA_EditControlTypeId: "field",
            UIA.UIA_ComboBoxControlTypeId: "dropdown",
            UIA.UIA_CheckBoxControlTypeId: "checkbox",
            UIA.UIA_RadioButtonControlTypeId: "radio",
            UIA.UIA_ButtonControlTypeId: "button",
            UIA.UIA_SplitButtonControlTypeId: "button",
            UIA.UIA_MenuItemControlTypeId: "button",
            UIA.UIA_TabItemControlTypeId: "button",
            UIA.UIA_HyperlinkControlTypeId: "link",
            UIA.UIA_SpinnerControlTypeId: "number",
            UIA.UIA_SliderControlTypeId: "slider",
            UIA.UIA_TextControlTypeId: "text",
            UIA.UIA_DataItemControlTypeId: "cell",
        }
        self._wanted = None
        for kind in self._kinds:
            one = uia.CreatePropertyCondition(UIA.UIA_ControlTypePropertyId, kind)
            self._wanted = (
                uia.CreateOrCondition(self._wanted, one) if self._wanted else one)
        self._cache = uia.CreateCacheRequest()
        # The whole tree at once: about four times faster than item by item.
        self._cache.TreeScope = UIA.TreeScope_Subtree
        self._cache.TreeFilter = uia.ControlViewCondition
        for prop in (
            UIA.UIA_NamePropertyId, UIA.UIA_ControlTypePropertyId,
            UIA.UIA_BoundingRectanglePropertyId, UIA.UIA_IsPasswordPropertyId,
            UIA.UIA_IsEnabledPropertyId, UIA.UIA_AriaRolePropertyId,
            UIA.UIA_ValueValuePropertyId, UIA.UIA_ToggleToggleStatePropertyId,
            UIA.UIA_SelectionItemIsSelectedPropertyId,
            UIA.UIA_RangeValueValuePropertyId,
        ):
            self._cache.AddProperty(prop)

    def _begin(self, instruction: str) -> None:
        self._instruction = instruction
        self._shown: dict[str, str] = {}   # label -> row, as the model saw it
        self._idle_press: Optional[tuple] = None   # it changed nothing
        self._not_offered: dict[str, str] = {}   # dropdown -> what was wanted
        self._wanted_words = instruction   # which lines of a long page to show
        self._lines: list[list[Control]] = []      # the last reading
        self._url = ""                     # of the page
        self._read_at = float("-inf")      # when it was read for the model
        self._settled = 0.0                # when it was seen to stand still
        self._read_text: list[str] = []    # the whole page as the model got it
        self.long = False                  # not everything was shown
        self.human_check = False           # the page only asks for a person
        self.with_text = True              # off if the text was found hostile

    # Reading --------------------------------------------------------------

    def _scan(self) -> list[list[Control]]:
        UIA = self._UIA
        root = self._uia.ElementFromHandle(self._hwnd)
        document = root.FindFirst(
            UIA.TreeScope_Descendants, self._uia.CreatePropertyCondition(
                UIA.UIA_AutomationIdPropertyId, "RootWebArea"))
        if not document:
            return []
        items, rows = [], []
        for el in self._elements(document):
            kind = self._kinds.get(el.CachedControlType)
            if kind is None:
                continue
            r = el.CachedBoundingRectangle
            rect = (r.left, r.top, r.right, r.bottom)
            if rect[2] <= rect[0] or rect[3] <= rect[1]:
                continue   # not displayed
            if kind == "cell":
                if el.GetCachedPropertyValue(UIA.UIA_AriaRolePropertyId) == "row":
                    rows.append(rect)
                    continue
                kind = "text"
            item = Control(kind, " ".join((el.CachedName or "").split())[
                               :600 if kind == "text" else 200],
                           enabled=bool(el.CachedIsEnabled), rect=rect, element=el)
            if kind == "text":
                if not item.name:
                    continue
            elif kind == "field" and el.GetCachedPropertyValue(
                UIA.UIA_IsPasswordPropertyId
            ):
                item.kind = "password"
                # Only whether there is one; browsers give dots, not the text.
                item.value = "filled in" if el.GetCachedPropertyValue(
                    UIA.UIA_ValueValuePropertyId) else ""
            elif kind == "link":
                item.url = str(el.GetCachedPropertyValue(
                    UIA.UIA_ValueValuePropertyId) or "")
            elif kind == "button":
                chosen = str(el.GetCachedPropertyValue(
                    UIA.UIA_ValueValuePropertyId) or "")
                if el.GetCachedPropertyValue(UIA.UIA_AriaRolePropertyId) == "switch":
                    item.kind = "checkbox"
                    item.value = "on" if el.GetCachedPropertyValue(
                        UIA.UIA_ToggleToggleStatePropertyId) == 1 else "off"
                elif chosen == "No file chosen":
                    item.kind = "file"
                elif el.CachedControlType == UIA.UIA_TabItemControlTypeId and \
                        el.GetCachedPropertyValue(
                            UIA.UIA_SelectionItemIsSelectedPropertyId):
                    item.value = "selected"
            elif kind in ("field", "dropdown", "number", "slider"):
                if kind == "number":
                    item.number = int(el.GetCachedPropertyValue(
                        UIA.UIA_RangeValueValuePropertyId) or 0)
                item.value = str(el.GetCachedPropertyValue(
                    UIA.UIA_ValueValuePropertyId) or "")[:300]
            elif kind == "checkbox":
                item.value = {0: "off", 1: "on"}.get(el.GetCachedPropertyValue(
                    UIA.UIA_ToggleToggleStatePropertyId), "partly on")
            elif kind == "radio":
                item.value = "selected" if el.GetCachedPropertyValue(
                    UIA.UIA_SelectionItemIsSelectedPropertyId) else "not selected"
            items.append(item)
        items = join_dates(items)
        # A cell that only holds a button has the button's name.
        places: dict[str, list[tuple]] = {}
        for c in items:
            if c.kind != "text":
                places.setdefault(c.name, []).append(c.rect)
        items = [c for c in items if c.kind != "text" or not any(
            _inside(r, c.rect) for r in places.get(c.name, ()))]
        return arrange(items, rows)

    def _elements(self, document) -> Iterable[Any]:
        """Everything on the page, in its order."""
        waiting = [document.BuildUpdatedCache(self._cache)]
        self._url = str(waiting[0].GetCachedPropertyValue(
            self._UIA.UIA_ValueValuePropertyId) or "")
        while waiting:
            el = waiting.pop()
            yield el
            children = el.GetCachedChildren()
            if children:
                waiting.extend(children.GetElement(i)
                               for i in reversed(range(children.Length)))

    def _try_scan(self) -> list[list[Control]]:
        try:
            return self._scan()
        except Exception:
            return []   # the page is just being replaced

    def changes(self, timeout: float = 4.0) -> bool:
        """Whether the page still becomes different from what was read."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            lines = self._try_scan()
            if lines and all_lines(lines) != self._read_text:
                return True
            time.sleep(0.2)
        return False

    def read(self, timeout: float = 10.0) -> str:
        """The page as text. The browser prepares it on the first request."""
        deadline = time.monotonic() + timeout
        if self._lines and time.monotonic() - self._settled < 0.5:
            return self._as_read(self._lines)   # a press has just waited for it
        lines, earlier = self._try_scan(), self._read_text or None
        first = True
        # Twice the same, because the browser fills it in bit by bit. Some pages
        # never stop changing, so not for long.
        while (not lines or all_lines(lines) != earlier) and \
                time.monotonic() < deadline:
            if lines and first:
                first = False
                deadline = min(deadline, time.monotonic() + 1.2)
            earlier = all_lines(lines) if lines else None
            time.sleep(0.05)
            lines = self._try_scan() or lines
        return self._as_read(lines)

    def _as_read(self, lines: list[list[Control]]) -> str:
        self._lines, self._read_at = lines, time.monotonic()
        self._read_text = all_lines(lines)
        self.long = is_long(all_lines(lines, self.with_text))
        # A long page may just mention it; a short one is the check itself.
        self.human_check = len(lines) < 30 and any(
            asks_for_a_person(c.name) for line in lines for c in line)
        self._shown = {c.label: c.context for line in lines for c in line
                       if c.kind != "text"}
        return render(lines, self.with_text, self._wanted_words)

    def find_on_page(self, text: str) -> str:
        """The next reading shows these lines."""
        # A search changes nothing, so the last reading will do for a while.
        if time.monotonic() - self._read_at > 20.0:
            self._lines = self._scan()
            self._read_at = time.monotonic()
        lines = self._lines
        found = len(matching(all_lines(lines, self.with_text), str(text)))
        if not found:
            raise CommandError(f"nothing on the page fits {text!r}")
        self._wanted_words = str(text)
        self._settled = time.monotonic()
        more = " or more" if found == MAX_MATCHES else ""
        return f"{found}{more} lines fit; they are in the page shown below"

    def _get(self, label: str, *kinds: str) -> Control:
        # Just after a change the browser can leave controls out for a moment.
        deadline = time.monotonic() + 1.0
        while True:
            try:
                self._lines = self._scan()
                self._settled, self._read_at = 0.0, float("-inf")
                control = find(self._lines, label, kinds)
                break
            except CommandError:
                if asks_for_a_person(str(label)):
                    raise NotAllowed(HUMAN_CHECK)
                known = str(label).strip().lower() in map(str.lower, self._shown)
                if not known or time.monotonic() > deadline:
                    raise
                time.sleep(0.05)
        if self._shown.get(control.label, control.context) != control.context:
            raise CommandError("the page has changed since it was read")
        if asks_for_a_person(control.name):
            raise NotAllowed(HUMAN_CHECK)
        if not control.enabled:
            raise CommandError(f"{control.label!r} is disabled")
        return control

    def _pattern(self, control: Control, name: str):
        found = control.element.GetCurrentPattern(
            getattr(self._UIA, f"UIA_{name}PatternId"))
        if not found:
            raise CommandError(f"{control.label!r} cannot be used directly")
        return found.QueryInterface(getattr(self._UIA, f"IUIAutomation{name}Pattern"))

    @staticmethod
    def _until(check, timeout: float = 1.5) -> bool:
        deadline = time.monotonic() + timeout
        while not check():
            if time.monotonic() > deadline:
                return False
            time.sleep(0.03)
        return True

    # Commands -------------------------------------------------------------

    def fill(self, field: str, text: str) -> str:
        control = self._get(
            field, "field", "password", "dropdown", "date", "slider")
        if control.kind == "password":
            raise NotAllowed("only the user may fill in a password")
        text = str(text)
        if control.kind == "date":
            return self._fill_date(control, text)
        if control.kind == "slider":
            return self._slide(control, text)
        pattern = self._pattern(control, "Value")
        if pattern.CurrentIsReadOnly:
            raise CommandError(f"{control.label!r} is read-only"
                               + ("; use choose" if control.kind == "dropdown" else ""))
        pattern.SetValue(text)
        if not self._until(lambda: same_text(pattern.CurrentValue or "", text)
                           if text else not pattern.CurrentValue):
            raise CommandError(
                f"{control.label!r} shows {(pattern.CurrentValue or '')[:200]!r} "
                f"instead" + ("; use choose" if control.kind == "dropdown" else ""))
        return f"{control.label!r} now contains {pattern.CurrentValue[:200]!r}"

    def _show(self, control: Control) -> None:
        """Scroll to it, because lists and keys do not work out of view."""
        element = control.element or next(iter(control.parts.values())).element
        if not element.CurrentIsOffscreen:
            return
        scroll = element.GetCurrentPattern(self._UIA.UIA_ScrollItemPatternId)
        if scroll:
            scroll.QueryInterface(
                self._UIA.IUIAutomationScrollItemPattern).ScrollIntoView()
            self._until(lambda: not element.CurrentIsOffscreen)

    def _slide(self, control: Control, text: str) -> str:
        pattern = self._pattern(control, "RangeValue")
        low, high = pattern.CurrentMinimum, pattern.CurrentMaximum
        try:
            wanted = float(text)
        except ValueError:
            raise CommandError("write a number")
        if not low <= wanted <= high:
            raise CommandError(f"{control.label!r} goes from {low:g} to {high:g}")
        pattern.SetValue(wanted)
        if not self._until(lambda: abs(pattern.CurrentValue - wanted) < 1e-6):
            raise CommandError(f"{control.label!r} is at {pattern.CurrentValue:g}")
        return f"{control.label!r} is now at {wanted:g}"

    def _fill_date(self, control: Control, text: str) -> str:
        """Browsers accept a date only from the keyboard, part by part."""
        typed = split_date(text, control.parts)
        self._show(control)
        for name, keys in typed.items():
            self._type_into(control.parts[name].element, keys)
        wanted = " ".join(text.replace("T", " ").split())

        def shown() -> str:
            now = [c for line in self._try_scan() for c in line
                   if c.kind == "date" and c.label == control.label]
            return now[0].value if now else ""

        if not self._until(lambda: shown() == wanted):
            raise CommandError(f"{control.label!r} shows {shown()!r}")
        return f"{control.label!r} now contains {wanted!r}"

    def _type_into(self, element, keys: str) -> None:
        import pyautogui

        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = wt.HWND
        element.SetFocus()
        if not self._until(lambda: bool(element.CurrentHasKeyboardFocus) and
                           user32.GetForegroundWindow() == self._hwnd, 1.0):
            # Otherwise the keys would go somewhere else.
            raise CommandError("the browser does not have the keyboard")
        pyautogui.write(keys, interval=0.01)
        time.sleep(0.03)

    def _activate(self, control: Control) -> None:
        """Press it the way it can be pressed: menus open, tabs are selected."""
        try:
            self._pattern(control, "Invoke").Invoke()
            return
        except CommandError:
            pass
        try:
            menu = self._pattern(control, "ExpandCollapse")
        except CommandError:
            self._pattern(control, "SelectionItem").Select()
            return
        menu.Collapse() if menu.CurrentExpandCollapseState == 1 else menu.Expand()

    def choose(self, dropdown: str, option: str) -> str:
        control = self._get(dropdown, "dropdown")
        missing = self._not_offered.get(control.label)
        if missing and is_substitute(missing, str(option)):
            raise CommandError(
                f"{missing!r} was wanted and is not offered; the user has not "
                "agreed to another option")
        UIA = self._UIA
        self._show(control)
        value = self._pattern(control, "Value")
        menu = self._pattern(control, "ExpandCollapse")
        root = self._uia.ElementFromHandle(self._hwnd)
        kind = self._uia.CreatePropertyCondition(
            UIA.UIA_ControlTypePropertyId, UIA.UIA_ListItemControlTypeId)

        def options() -> dict[str, Any]:
            # Its own, or else those that appear when it opens: lists elsewhere
            # on the page use the same kind of item.
            found = control.element.FindAll(UIA.TreeScope_Descendants, kind)
            own = bool(found.Length)
            if not own:
                found = root.FindAll(UIA.TreeScope_Descendants, kind)
            items = [found.GetElement(i) for i in range(found.Length)]
            return {(i.CurrentName or "").strip(): i for i in items
                    if own or self._id(i) not in before}

        before: set = set()
        before = {self._id(i) for i in options().values()}
        menu.Expand()
        try:
            offered: dict[str, Any] = {}

            def opened() -> bool:
                nonlocal offered
                offered = options() if menu.CurrentExpandCollapseState else {}
                return bool(offered)

            if not self._until(opened, 2.0):
                raise CommandError(f"{control.label!r} did not open")
            match = [k for k in offered if k.lower() == str(option).strip().lower()]
            if len(match) != 1:
                if offered:
                    self._not_offered[control.label] = str(option)
                raise CommandError(
                    f"{control.label!r} does not offer {option!r}. It offers: "
                    f"{', '.join(list(offered)[:60]) or '(nothing readable)'}")
            offered[match[0]].GetCurrentPattern(
                UIA.UIA_SelectionItemPatternId
            ).QueryInterface(UIA.IUIAutomationSelectionItemPattern).Select()
            self._until(lambda: value.CurrentValue == match[0])
        finally:
            try:
                if menu.CurrentExpandCollapseState != 0:
                    menu.Collapse()
            except Exception:
                pass
        if not self._until(lambda: value.CurrentValue == match[0]):
            raise CommandError(f"{control.label!r} shows {value.CurrentValue!r}")
        return f"{control.label!r} is now {match[0]!r}"

    @staticmethod
    def _id(element) -> tuple:
        return tuple(element.GetRuntimeId())

    def tick(self, box: str, on: bool) -> str:
        control = self._get(box, "checkbox", "radio")
        if on:
            require_asked(control.name, self._instruction)
        if control.kind == "radio":
            if not on:
                raise CommandError("select another radio button instead")
            pattern = self._pattern(control, "SelectionItem")
            if not pattern.CurrentIsSelected:
                pattern.Select()
            done = self._until(lambda: bool(pattern.CurrentIsSelected))
            state = "selected"
        else:
            pattern = self._pattern(control, "Toggle")
            if pattern.CurrentToggleState != int(bool(on)):
                pattern.Toggle()
            done = self._until(lambda: pattern.CurrentToggleState == int(bool(on)))
            state = "on" if on else "off"
        if not done:
            raise CommandError(f"{control.label!r} did not become {state}")
        return f"{control.label!r} is now {state}"

    def press_on_page(self, button: str) -> str:
        control = self._get(button, *PRESSABLE)
        require_asked(control.name, self._instruction)
        lines = self._lines   # read a moment ago, to find the button
        if _SENDS.search(control.name) and any(
            c.kind == "password" and not c.value for line in lines for c in line
        ):
            raise NotAllowed(
                f"{control.label!r} was not pressed: the password is empty and "
                "only the user may fill it in")
        before = all_lines(lines)
        if self._idle_press == (control.label, before):
            raise CommandError(
                f"{control.label!r} was already pressed and changed nothing")
        within = control.kind == "link" and leads_within(control.url, self._url)
        patience = 0.6 if within else NO_CHANGE_S
        self._activate(control)
        started = time.monotonic()
        last, still_since, changed_at = before, started, 0.0
        while time.monotonic() - started < 10.0:
            time.sleep(0.08)
            seen_at = time.monotonic()
            lines = self._try_scan()
            now = all_lines(lines)
            if not now or now != last:
                still_since = seen_at
            last = now
            steady = bool(now) and seen_at - still_since >= 0.16
            waited = time.monotonic() - started
            if now and now != before:
                changed_at = changed_at or waited
                # Some pages never stand still.
                if steady or waited - changed_at > 2.0:
                    self._lines = lines
                    self._settled = time.monotonic() if steady else 0.0
                    break
            elif steady and waited > patience:
                break
        if within and last == before:
            self._wanted_words = control.name
            self._lines, self._settled = lines, time.monotonic()
            return (f"{control.label!r} leads to another part of this page, which "
                    "is shown below")
        self._idle_press = None if last != before else (control.label, before)
        if last == before:
            return f"pressed {control.label!r}, but the page looks the same"
        self._wanted_words = self._instruction   # a search was for the old page
        return f"pressed {control.label!r}; the page changed, see its new content"


_TEXT = {"type": "string"}


def _named(kind: str) -> dict[str, Any]:
    return {**_TEXT, "description": f"exact name of the {kind}, with #number if shown"}


COMMANDS: dict[str, tuple[str, dict[str, Any]]] = {
    "fill": ("Replaces the text in a field, or sets a date field or slider.",
             {"field": _named("field"), "text": _TEXT}),
    "choose": ("Chooses an option of a dropdown on the web page.",
               {"dropdown": _named("dropdown"),
                "option": {**_TEXT, "description": "the option's text"}}),
    "tick": ("Turns a checkbox on or off, or selects a radio button.",
             {"box": _named("checkbox or radio button"), "on": {"type": "boolean"}}),
    "press_on_page": (
        "Presses a button or link on the web page. Always the last command of a "
        "reply, because the page may change.", {"button": _named("button or link")}),
    "find_on_page": (
        "Shows the parts of a long web page that fit some words. Changes nothing.",
        {"text": {**_TEXT, "description": "a few words that would be there"}}),
}
