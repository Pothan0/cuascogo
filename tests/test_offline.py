"""Offline-path tests: the scripted demo must run without live-only packages.

`python agent.py --task ...` without `--live` is the demo advertised for machines
with no desktop (Colab, CI). It must not need pyautogui, mss or any UI stack.
"""

import subprocess
import sys
from pathlib import Path

import pytest

import agent

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def no_pyautogui(monkeypatch):
    """Make `import pyautogui` fail, the way it does with no GUI stack installed."""
    monkeypatch.setitem(sys.modules, "pyautogui", None)


@pytest.mark.parametrize(
    "params,expected",
    [
        ({"action": "click", "x": 100, "y": 200}, "click at (160,200)"),
        ({"action": "double_click", "x": 0, "y": 0}, "double_click at (0,0)"),
        ({"action": "drag", "x": 100, "y": 100, "end_x": 500, "end_y": 500},
         "drag (160,100) -> (800,500)"),
        ({"action": "scroll", "amount": -3, "x": 500, "y": 500},
         "scroll -3 at (800,500)"),
        ({"action": "type", "text": "hello"}, "type 'hello'"),
        ({"action": "key", "text": "ctrl+l"}, "key ctrl+l"),
        ({"action": "launch", "text": "calc"}, "launch calc"),
        ({"action": "wait", "seconds": 0.01}, "waited 0.01s"),
    ],
)
def test_dry_run_actions_need_no_pyautogui(no_pyautogui, params, expected):
    assert agent._perform_action(params, (1600, 1000), dry_run=True) == expected


def test_live_action_still_requires_pyautogui(no_pyautogui):
    with pytest.raises(ImportError):
        agent._perform_action(
            {"action": "click", "x": 10, "y": 10}, (1600, 1000), dry_run=False
        )


def test_offline_task_demo_reaches_done():
    """The advertised offline demo: 6 scripted steps plus a verifier -> DONE."""
    proc = subprocess.run(
        [sys.executable, "agent.py", "--task", "open notepad and type hello"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, out[-2000:]
    assert "DONE (verified)" in out, out[-2000:]
