"""Runs the unmodified agent on one task, in its own process, behind the guard."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from desktop_bench.windows import Guard, set_dpi_aware


class GuardedAgent:
    """Adds the guard around every capture and every action."""

    def __init__(self, agent: Any, guard: Guard):
        self.agent = agent
        self.guard = guard
        self.actions = 0
        self.stopped_by = ""
        self.stopped_before_acting = False
        agent._TaskCapture.snapshot = self._wrap(agent._TaskCapture.snapshot)
        agent._ui_task_snapshot = self._wrap(agent._ui_task_snapshot)
        agent._perform_action = self._wrap(agent._perform_action, action=True)
        desk = agent.direct.Desk   # reads and acts without the mouse
        desk.read = self._wrap(desk.read)
        desk.do = self._wrap(desk.do, action=True)
        # It can read windows that are not in front, so keep it to test windows.
        windows = desk._windows
        desk._windows = staticmethod(lambda cls: [
            h for h in windows(cls) if guard.allows_handle(h)])

    def _require_safe(self) -> None:
        problem = self.guard.wait_until_safe()
        if problem:
            self.stopped_by = problem
            self.stopped_before_acting = self.actions == 0
            self.agent.bus.running = False
            raise self.agent.TaskAborted(f"benchmark guard: {problem}")

    def _wrap(self, fn, action: bool = False):
        def guarded(*args, **kwargs):
            self._require_safe()
            if action:
                self.actions += 1
                return fn(*args, **kwargs)
            result = fn(*args, **kwargs)
            # Check again, so a window that appeared during the read is
            # dropped here and never uploaded or saved.
            self._require_safe()
            return result

        return guarded


def main() -> None:
    config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    os.environ["TASK_TRACE_DIR"] = config["trace_dir"]
    set_dpi_aware()
    import agent

    guard = Guard(
        backdrop=config["backdrop"], existing=frozenset(config["existing"]),
        edge_pids=frozenset(config["edge_pids"]),
        overlays=frozenset(config["overlays"]),
        notepad=bool(config.get("notepad")),
    )
    guarded = GuardedAgent(agent, guard)
    report: dict[str, Any] = {}
    run_task = agent.run_task

    async def keep_report(*args, **kwargs):
        if os.environ.get("BENCH_WARM") == "1":
            # Like an agent that was already running when the task came in:
            # the connection to the model is open before the clock starts.
            warm = agent._start_azure_warmup()
            if warm is not None:
                await asyncio.wait({warm}, timeout=15)
        result = await run_task(*args, **kwargs)
        report.update(result)
        return result

    agent.run_task = keep_report
    started = time.monotonic()
    error = ""
    try:
        asyncio.run(agent.main(sim=False, task=config["instruction"]))
    except Exception as e:
        error = f"{type(e).__name__}: {e}"
    history = report.get("history") or []
    metrics = report.get("metrics") or {}
    first = (metrics.get("startup") or {}).get("process_to_first_action_ms")
    Path(config["result"]).write_text(json.dumps({
        "status": report.get("status", "error"),
        "reason": str(report.get("reason", error))[:300],
        "gave_up": bool(history and history[-1].get("action") == "fail"),
        "steps": report.get("step_count"),
        "task_s": report.get("duration_s"),
        "process_s": round(time.monotonic() - started, 1),
        "first_action_s": round(first / 1000, 1) if first else None,
        "tokens": ((metrics.get("tokens") or {}).get("total") or {}).get(
            "total_tokens"),
        "guard": guarded.stopped_by,
        "guard_before_acting": guarded.stopped_before_acting,
        "model": metrics.get("model"),
        "max_steps": agent.TASK_MAX_STEPS,
        "step_checks": agent.TASK_STEP_CHECKS,
        "plan_max": agent.TASK_PLAN_MAX if agent.TASK_STEP_CHECKS else 1,
        "direct": agent.TASK_DIRECT,
        "fast": agent.TASK_DIRECT and agent.TASK_DIRECT_FAST,
        "warm": os.environ.get("BENCH_WARM") == "1",
        "method": report.get("method"),
        "planned_actions": (metrics.get("causal_summary") or {}).get(
            "planned_actions"),
        "trace_dir": report.get("trace_dir"),
    }), encoding="utf-8")


if __name__ == "__main__":
    main()
