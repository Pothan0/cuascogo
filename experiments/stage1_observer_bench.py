#!/usr/bin/env python3
"""Local-only Stage 1 observer CPU/sample-rate probe (no input, no cloud).

Starts the real DesktopObserver against the live desktop capture and foreground
title helpers, measures active vs idle process CPU time and observed samples,
then stops it. Only timing/count summaries are printed or written; no screen
frames or window titles are persisted.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import agent  # noqa: E402
import cua_runtime as cua  # noqa: E402

try:
    import psutil
except Exception:  # pragma: no cover - optional probe dependency
    psutil = None


def _thread_cpu_s(pid: int, tid: int) -> float:
    if psutil is None:
        return 0.0
    try:
        for th in psutil.Process(pid).threads():
            if th.id == tid:
                return float(th.user_time + th.system_time)
    except Exception:
        pass
    return 0.0


def _measure(
    pid: int, observer: cua.DesktopObserver, duration_s: float, tid: int = 0
) -> dict:
    st0 = observer.stats() if observer is not None else {"samples": 0}
    cpu0 = time.process_time()
    tcpu0 = _thread_cpu_s(pid, tid) if tid else 0.0
    wall0 = time.monotonic()
    time.sleep(duration_s)
    wall = time.monotonic() - wall0
    cpu = time.process_time() - cpu0
    tcpu = (_thread_cpu_s(pid, tid) - tcpu0) if tid else 0.0
    st1 = observer.stats() if observer is not None else {"samples": 0}
    dsamples = st1["samples"] - st0["samples"] if observer is not None else 0
    return {
        "wall_s": round(wall, 3),
        "process_cpu_s": round(cpu, 4),
        "process_one_core_pct": round(100.0 * cpu / max(1e-6, wall), 2),
        "observer_thread_cpu_s": round(tcpu, 4),
        "observer_thread_one_core_pct": (
            round(100.0 * tcpu / max(1e-6, wall), 2) if tid else None
        ),
        "samples": dsamples,
        "effective_fps": round(dsamples / max(1e-6, wall), 2),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--active-sec", type=float, default=2.5)
    ap.add_argument("--idle-sec", type=float, default=2.5)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    agent._enable_dpi_awareness()
    cap = agent._TaskCapture(agent.TASK_CAPTURE_WIDTH)
    pid = os.getpid()
    # Baseline: capture object constructed/running, observer not started.
    time.sleep(0.3)
    capture_only = _measure(pid, None, 2.0)
    store = cua.StateStore(
        max_observations=agent.CUA_STATE_MAX_OBSERVATIONS,
        max_transitions=agent.CUA_STATE_MAX_TRANSITIONS,
    )
    observer = cua.DesktopObserver(
        store,
        watch_fn=lambda: agent._capture_watch_thumb(cap),
        fg_fn=agent._foreground_window_title,
        active_fps=agent.CUA_OBSERVER_ACTIVE_FPS,
        idle_fps=agent.CUA_OBSERVER_IDLE_FPS,
        hooks_enabled=agent.CUA_OBSERVER_HOOKS,
        active_hold_ms=4000.0,
        commit_quiet_ms=agent.CUA_COMMIT_QUIET_MS,
        event_grace_ms=25.0,
    )
    observer.start()
    tid = getattr(observer._thread, "native_id", 0) or 0
    try:
        time.sleep(0.5)
        observer.mark_active(4000.0)
        active = _measure(pid, observer, args.active_sec, tid)
        # Let the active hold expire before measuring idle cadence.
        time.sleep(1.5)
        idle = _measure(pid, observer, args.idle_sec, tid)
        obs_stats = observer.stats()
        summary = store.summary()
        result = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "config": {
                "active_fps": agent.CUA_OBSERVER_ACTIVE_FPS,
                "idle_fps": agent.CUA_OBSERVER_IDLE_FPS,
                "hooks_enabled": agent.CUA_OBSERVER_HOOKS,
                "watch_grid": [cua.WATCH_W, cua.WATCH_H],
            },
            "capture_only_baseline": capture_only,
            "active": active,
            "idle": idle,
            "observer": {
                "samples": obs_stats["samples"],
                "active_samples": obs_stats["active_samples"],
                "idle_samples": obs_stats["idle_samples"],
                "errors": obs_stats["errors"],
                "hooks_installed": obs_stats["hooks_installed"],
                "hook_events": obs_stats["hook_events"],
                "hook_filtered_events": obs_stats["hook_filtered_events"],
                "mean_sample_wall_ms": obs_stats["mean_sample_wall_ms"],
            },
            "state": {
                "version": summary["version"],
                "sample_count": summary["sample_count"],
                "background_commits": summary["background_commits"],
                "full_commits": summary["full_commits"],
                "mixed_commits": summary["mixed_commits"],
                "transitions_recorded": summary["transitions_recorded"],
                "max_transitions": summary["max_transitions"],
            },
        }
        text = json.dumps(result, indent=2)
        print(text)
        if args.out:
            p = Path(args.out)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
            print("wrote", p)
    finally:
        observer.stop(timeout=0.8)
        cap.close()


if __name__ == "__main__":
    main()
