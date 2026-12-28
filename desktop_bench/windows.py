"""Windows side of the benchmark: backdrop, privacy guard, app control.

The backdrop is a plain window that covers the user's own windows, so they are
not in any screenshot. The guard then allows only the test apps in front of it
and stops a run before the next capture if anything else appears.
"""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
import threading
import time
from ctypes import wintypes as wt
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

BACKDROP_CLASS = "CuaBenchBackdrop"
BACKDROP_TITLE = "Benchmark desktop"

# Part of Windows itself: allowed whenever they show.
SHELL_PROCESSES = {
    "startmenuexperiencehost.exe", "searchhost.exe", "shellexperiencehost.exe",
    "shellhost.exe", "textinputhost.exe",
}
TASKBAR_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
# Test apps: allowed only for windows opened after the benchmark started, so
# the user's own Explorer or Paint window never counts as a test window.
APP_PROCESSES = {
    "explorer.exe", "calculatorapp.exe", "mspaint.exe", "notepad.exe",
    "openwith.exe",   # shown when a test file is opened by mistake
}
# Closed by force if they ignore a normal close; they hold only test content.
FORCE_CLOSE = {"mspaint.exe", "notepad.exe", "openwith.exe"}
# Alt+Tab, Task View and taskbar previews show thumbnails of every window.
PREVIEW_CLASSES = {
    "XamlExplorerHostIslandWindow", "MultitaskingViewFrame", "TaskSwitcherWnd",
    "TaskListThumbnailWnd",
}
NOTIFICATION = "a notification"
PREVIEW = "a window preview"


@dataclass(frozen=True)
class Window:
    hwnd: int
    title: str
    cls: str
    process: str
    pid: int


if sys.platform == "win32":
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    dwmapi = ctypes.WinDLL("dwmapi")
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
    ENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.EnumWindows.argtypes = [ENUMPROC, wt.LPARAM]
    user32.GetForegroundWindow.restype = wt.HWND
    user32.CreateWindowExW.restype = wt.HWND
    user32.CreateWindowExW.argtypes = [
        wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
    ]
    for _name in ("IsWindowVisible", "IsIconic", "IsWindow",
                  "SetForegroundWindow", "BringWindowToTop"):
        getattr(user32, _name).argtypes = [wt.HWND]
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    user32.GetWindowThreadProcessId.argtypes = [
        wt.HWND, ctypes.POINTER(wt.DWORD)
    ]
    dwmapi.DwmGetWindowAttribute.argtypes = [
        wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD
    ]
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.GetProcessTimes.argtypes = [wt.HANDLE] + [
        ctypes.POINTER(wt.FILETIME)] * 4
    kernel32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)
    ]
    kernel32.GetModuleHandleW.restype = wt.HMODULE
    kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]


def set_dpi_aware() -> None:
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        user32.SetProcessDPIAware()


def _process_name(pid: int) -> str:
    handle = kernel32.OpenProcess(0x1000, False, pid)   # limited information
    if not handle:
        return "unknown"
    try:
        size = wt.DWORD(512)
        buf = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(
            handle, 0, buf, ctypes.byref(size)
        ):
            return "unknown"
        return os.path.basename(buf.value).lower()
    finally:
        kernel32.CloseHandle(handle)


def _describe(hwnd: int) -> Window:
    title = ctypes.create_unicode_buffer(300)
    cls = ctypes.create_unicode_buffer(200)
    pid = wt.DWORD()
    user32.GetWindowTextW(hwnd, title, 300)
    user32.GetClassNameW(hwnd, cls, 200)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return Window(
        int(hwnd), title.value, cls.value, _process_name(pid.value), pid.value
    )


def visible_windows(minimised: bool = False) -> list[Window]:
    """Windows that can appear in a screenshot, front to back."""
    found: list[int] = []

    def visit(hwnd, _):
        if user32.IsWindowVisible(hwnd) and (
            minimised or not user32.IsIconic(hwnd)
        ):
            cloaked = wt.DWORD()
            dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
            rect = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            if (
                not cloaked.value
                and rect.right - rect.left > 1 and rect.bottom - rect.top > 1
            ):
                found.append(hwnd)
        return True

    user32.EnumWindows(ENUMPROC(visit), 0)
    return [_describe(h) for h in found]


def foreground() -> Optional[Window]:
    hwnd = user32.GetForegroundWindow()
    return _describe(hwnd) if hwnd else None


def idle_seconds() -> float:
    class Info(ctypes.Structure):
        _fields_ = [("size", wt.UINT), ("tick", wt.DWORD)]

    info = Info(ctypes.sizeof(Info), 0)
    user32.GetLastInputInfo(ctypes.byref(info))
    return ((kernel32.GetTickCount() - info.tick) & 0xFFFFFFFF) / 1000.0


# --- Guard ----------------------------------------------------------------

@dataclass(frozen=True)
class Guard:
    """Decides whether the screen may be captured right now."""

    backdrop: int
    existing: frozenset[int]              # windows open before the benchmark
    edge_pids: frozenset[int] = frozenset()
    overlays: frozenset[str] = frozenset()   # process names the user allowed
    # Only true for a Notepad task, which runs only if Notepad has no tabs.
    # Otherwise Notepad would bring back the user's own tabs: never capture
    # it, and never close it.
    notepad: bool = False

    def allows(self, w: Window) -> bool:
        if w.hwnd == self.backdrop or w.cls in TASKBAR_CLASSES:
            return True
        if w.cls in PREVIEW_CLASSES:
            return False
        if w.process in self.overlays:
            return True
        if w.process == "shellexperiencehost.exe" and "notification" in w.title.lower():
            return False   # may show a private message
        if w.process in SHELL_PROCESSES:
            return True
        if w.hwnd in self.existing:
            return False
        if w.process == "notepad.exe" and not self.notepad:
            return False
        if w.process == "msedge.exe":
            return w.pid in self.edge_pids
        if w.process == "applicationframehost.exe":
            return w.title == "Calculator"
        return w.process in APP_PROCESSES

    def allows_handle(self, hwnd: int) -> bool:
        return self.allows(_describe(hwnd))

    def problem(
        self, windows: Iterable[Window], front: Optional[Window]
    ) -> str:
        """Empty if safe. Names only the program, never a window title."""
        if front is not None and not self.allows(front):
            return self._name(front)
        for w in windows:
            if w.hwnd == self.backdrop:
                return ""
            if not self.allows(w):
                return self._name(w)
        return "the backdrop is not showing"

    @staticmethod
    def _name(w: Window) -> str:
        if w.process == "shellexperiencehost.exe":
            return NOTIFICATION
        if w.cls in PREVIEW_CLASSES:
            return PREVIEW
        return w.process

    def wait_until_safe(self, timeout: float = 8.0) -> str:
        """Give a notification time to go away before giving up."""
        deadline = time.monotonic() + timeout
        while True:
            problem = self.problem(visible_windows(), foreground())
            if not problem or time.monotonic() >= deadline:
                return problem
            time.sleep(0.25)


# --- Backdrop -------------------------------------------------------------

def run_backdrop() -> None:
    """Show the backdrop until stdin closes. Runs in its own process."""
    set_dpi_aware()
    WM_DESTROY, WM_CLOSE, WM_MOUSEACTIVATE = 0x0002, 0x0010, 0x0021
    WM_SYSCOMMAND = 0x0112

    def proc(hwnd, msg, wparam, lparam):
        if msg == WM_MOUSEACTIVATE:
            return 4   # ignore the click: it must not cover the test apps
        if msg == WM_SYSCOMMAND:
            return 0   # Alt+F4 and friends must not uncover private windows
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    class WndClass(ctypes.Structure):
        _fields_ = [
            ("style", wt.UINT), ("proc", WNDPROC), ("cls_extra", ctypes.c_int),
            ("wnd_extra", ctypes.c_int), ("instance", wt.HINSTANCE),
            ("icon", wt.HICON), ("cursor", wt.HANDLE), ("brush", wt.HBRUSH),
            ("menu", wt.LPCWSTR), ("name", wt.LPCWSTR),
        ]

    keep = WNDPROC(proc)
    cls = WndClass()
    cls.proc = keep
    cls.instance = kernel32.GetModuleHandleW(None)
    cls.brush = 2   # COLOR_BACKGROUND + 1
    cls.name = BACKDROP_CLASS
    user32.RegisterClassW(ctypes.byref(cls))
    area = wt.RECT()
    user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0)   # work area
    hwnd = user32.CreateWindowExW(
        0x00000080,   # tool window: not in the taskbar or Alt+Tab
        BACKDROP_CLASS, BACKDROP_TITLE, 0x90000000,   # popup, visible
        area.left, area.top, area.right - area.left, area.bottom - area.top,
        None, None, cls.instance, None,
    )
    print(int(hwnd or 0), flush=True)

    def close_with_parent():
        sys.stdin.read()
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)

    threading.Thread(target=close_with_parent, daemon=True).start()
    msg = wt.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))


def activate(hwnd: int, timeout: float = 3.0) -> bool:
    """Bring a window to the front. Returns False if Windows refused."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if user32.GetForegroundWindow() == hwnd:
            return True
        # Windows only lets a background program change the front window
        # after input, so tap a key that does nothing (F24).
        user32.keybd_event(0x87, 0, 0, 0)
        user32.keybd_event(0x87, 0, 2, 0)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.1)
    return user32.GetForegroundWindow() == hwnd


# --- Test apps ------------------------------------------------------------

def is_test_window(w: Window, guard: Guard) -> bool:
    """A window the benchmark or the agent opened, safe to close."""
    if w.hwnd in guard.existing or w.hwnd == guard.backdrop:
        return False
    if w.cls in TASKBAR_CLASSES or w.process in SHELL_PROCESSES:
        return False
    return guard.allows(w) and w.process not in guard.overlays


def _open_windows() -> list[Window]:
    """Visible windows plus the front one.

    "Open with" can hold the keyboard while not being listed as visible.
    """
    found = visible_windows()
    front = foreground()
    if front is not None and all(w.hwnd != front.hwnd for w in found):
        found.append(front)
    return found


def close_test_windows(guard: Guard, existing_pids: set[int]) -> None:
    """Close what the run opened; never touches windows from before it."""
    front = foreground()
    if front is not None and front.cls in PREVIEW_CLASSES:
        # An open preview keeps the focus and blocks every other window.
        user32.keybd_event(0x1B, 0, 0, 0)   # Escape
        user32.keybd_event(0x1B, 0, 2, 0)
        time.sleep(0.3)
    for _ in range(3):
        opened = [w for w in _open_windows() if is_test_window(w, guard)]
        if not opened:
            return
        for w in opened:
            user32.PostMessageW(w.hwnd, 0x0010, 0, 0)   # WM_CLOSE
        time.sleep(0.6)
    # Paint and Notepad may be asking to save test content nobody needs.
    for w in _open_windows():
        if (
            is_test_window(w, guard)
            and w.process in FORCE_CLOSE
            and w.pid not in existing_pids
        ):
            handle = kernel32.OpenProcess(0x0001, False, w.pid)
            if handle:
                kernel32.TerminateProcess(handle, 1)
                kernel32.CloseHandle(handle)
    time.sleep(0.5)


def started_after(pid: int, moment: float) -> bool:
    """True if the process began after `moment` (a time.time() value)."""
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    try:
        times = [wt.FILETIME() for _ in range(4)]
        if not kernel32.GetProcessTimes(handle, *map(ctypes.byref, times)):
            return False
        ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        return ticks / 1e7 - 11644473600 > moment
    finally:
        kernel32.CloseHandle(handle)


def close_strays(guard: Guard, moment: float) -> list[str]:
    """Ask programs the agent started outside the test apps to close.

    Only programs that began after `moment`, so nothing of the user's that was
    already running is touched, and only a normal close, never by force.
    """
    closed = []
    for w in _open_windows():
        if (
            not guard.allows(w) and w.hwnd not in guard.existing
            and w.process not in SHELL_PROCESSES
            and w.cls not in PREVIEW_CLASSES and started_after(w.pid, moment)
        ):
            user32.PostMessageW(w.hwnd, 0x0010, 0, 0)
            closed.append(w.process)
    return closed


def wait_for_window(
    match: Callable[[Window], bool], guard: Guard, timeout: float = 15.0
) -> Optional[Window]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for w in visible_windows():
            if is_test_window(w, guard) and match(w):
                return w
        time.sleep(0.2)
    return None


def normal_expression(name: str) -> str:
    """'Expression is 47 × 6=' -> '47*6='."""
    text = re.sub(r"^Expression is", "", name or "")
    text = re.sub(r"Minus \(", "-", text)   # how Windows reads out a minus sign
    text = text.translate(str.maketrans({"×": "*", "÷": "/", "−": "-"}))
    return re.sub(r"[\s,\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", text)


def normal_result(name: str) -> str:
    text = re.sub(r"^Display is", "", name or "")
    return re.sub(r"[\s,\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", text)


class Calculator:
    """Reads and presses the Calculator through UI Automation."""

    def __init__(self, hwnd: int):
        import comtypes
        import comtypes.client

        comtypes.CoInitialize()
        comtypes.client.GetModule("UIAutomationCore.dll")
        import comtypes.gen.UIAutomationClient as UIA

        self._uia_types = UIA
        self._uia = comtypes.client.CreateObject(
            UIA.CUIAutomation, interface=UIA.IUIAutomation
        )
        self._root = self._uia.ElementFromHandle(hwnd)

    def _find(self, prop: int, value: str):
        condition = self._uia.CreatePropertyCondition(prop, value)
        found = self._root.FindFirst(
            self._uia_types.TreeScope_Descendants, condition
        )
        return found if found else None

    def read(self) -> Optional[tuple[str, str]]:
        by_id = self._uia_types.UIA_AutomationIdPropertyId
        result = self._find(by_id, "CalculatorResults")
        if result is None:
            return None
        expression = self._find(by_id, "CalculatorExpression")
        return (
            normal_expression(expression.CurrentName if expression else ""),
            normal_result(result.CurrentName),
        )

    def press(self, names: Iterable[str]) -> None:
        for name in names:
            button = self._find(self._uia_types.UIA_NamePropertyId, name)
            if button is None:
                raise RuntimeError(f"Calculator has no button {name!r}")
            pattern = button.GetCurrentPattern(
                self._uia_types.UIA_InvokePatternId
            ).QueryInterface(self._uia_types.IUIAutomationInvokePattern)
            pattern.Invoke()
            time.sleep(0.05)


def open_calculator(guard: Guard) -> Calculator:
    subprocess.Popen("calc.exe")
    w = wait_for_window(lambda w: w.title == "Calculator", guard)
    if w is None:
        raise RuntimeError("Calculator did not open")
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:   # the window appears before its buttons
        calc = Calculator(w.hwnd)
        if calc.read() is not None:
            return calc
        time.sleep(0.3)
    raise RuntimeError("Calculator opened but shows no display")


def find_calculator(guard: Guard) -> Optional[Calculator]:
    for w in visible_windows():
        if w.title == "Calculator" and is_test_window(w, guard):
            return Calculator(w.hwnd)
    return None


def edge_path() -> Optional[str]:
    import winreg

    key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            path = winreg.QueryValue(root, key)
        except OSError:
            continue
        if path and os.path.exists(path):
            return path
    return None


def notepad_is_empty() -> bool:
    """False if Notepad could bring back the user's own tabs.

    Only counts files; it never opens them.
    """
    if any(w.process == "notepad.exe" for w in visible_windows()):
        return False
    base = os.path.expandvars(
        r"%LOCALAPPDATA%\Packages\Microsoft.WindowsNotepad_8wekyb3d8bbwe"
        r"\LocalState\TabState"
    )
    try:
        return not os.listdir(base)
    except FileNotFoundError:
        return True
    except OSError:
        return False


if __name__ == "__main__":
    run_backdrop()
