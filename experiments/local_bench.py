#!/usr/bin/env python3
"""
Read-only local timing benchmark for the task loop's local overhead.

Measures (1) capture/thumbnail paths on the live desktop without sending any
input, and (2) settle-loop behavior on deterministic synthetic screen states
with the previous vs current settle parameters. No model calls, no desktop
input, no private screen data is written to disk (only timings).

Usage:
    python experiments/local_bench.py --out experiments/results/local_bench.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import agent  # noqa: E402


def _ms(start: float) -> float:
    return (time.perf_counter() - start) * 1000.0


def _stats(values: list[float]) -> dict:
    if not values:
        return {}
    s = sorted(values)
    return {
        "n": len(s),
        "median_ms": round(statistics.median(s), 2),
        "min_ms": round(s[0], 2),
        "p90_ms": round(s[int(len(s) * 0.9)], 2),
        "max_ms": round(s[-1], 2),
    }


def bench_capture(spaced_gap: float = 0.085) -> dict:
    agent._enable_dpi_awareness()
    cap = agent._TaskCapture(1600)
    try:
        raw = cap.camera.get_latest_frame() if cap.camera is not None else None
        if raw is None:
            raw = cap._raw_frame_bgr()
        # 1) Current thumb(): native frame directly -> gray -> resize.
        vals = []
        for _ in range(15):
            time.sleep(spaced_gap)
            t = time.perf_counter()
            cap.thumb()
            vals.append(_ms(t))
        new_thumb = _stats(vals)

        # 2) Previous thumb(): grab + resize to 1600px BGR + gray -> resize.
        def old_thumb():
            frame = cap._frame_bgr()
            return agent._thumb_from_bgr(frame)

        vals = []
        for _ in range(15):
            time.sleep(spaced_gap)
            t = time.perf_counter()
            old_thumb()
            vals.append(_ms(t))
        old_thumb_stats = _stats(vals)

        # 3) Pure thumbnail conversion on a held frame (no grab).
        vals = []
        for _ in range(25):
            t = time.perf_counter()
            agent._thumb_from_bgr(raw)
            vals.append(_ms(t))
        convert = _stats(vals)

        # 4) Full 1600px SoM snapshot used for the model call.
        vals = []
        for _ in range(12):
            time.sleep(spaced_gap)
            t = time.perf_counter()
            cap.snapshot([], True)
            vals.append(_ms(t))
        snapshot = _stats(vals)

        return {
            "camera": cap.camera is not None,
            "native_shape": list(raw.shape),
            "thumb_new_spaced": new_thumb,
            "thumb_old_path_spaced": old_thumb_stats,
            "thumb_from_bgr_only": convert,
            "snapshot_spaced": snapshot,
        }
    finally:
        cap.close()


class _SettleFakeCapture:
    def __init__(self, mode: str):
        self.mode = mode
        self.calls = 0
        self.t0 = time.monotonic()

    def _frame_at(self, elapsed: float) -> bytes:
        n = agent.TASK_THUMB_W * agent.TASK_THUMB_H
        base = bytearray([100]) * n
        if self.mode == "caret_blink":
            if int(elapsed / 0.53) % 2:
                for i in range(6):
                    base[5000 + i] = 255
        elif self.mode == "react_350ms_then_still":
            if elapsed < 0.35:
                off = 1000 + int(elapsed * 1000) % 500
                for i in range(off, off + 200):
                    base[i] = 255
        elif self.mode == "animated_forever":
            off = 1000 + int(elapsed * 1000) % 500
            for i in range(off, off + 200):
                base[i] = 255
        return bytes(base)

    def thumb(self) -> bytes:
        self.calls += 1
        return self._frame_at(time.monotonic() - self.t0)

    def snapshot(self, elements=None, annotate=True):
        return b"jpeg", self._frame_at(time.monotonic() - self.t0), (1600, 1000)

    def close(self):
        pass


def _fake_ui_snapshot(*_a, **_k):
    return []


def _fake_fg():
    return "Bench Window"


async def _settle_case(mode: str, params: tuple) -> dict:
    (
        agent.TASK_SETTLE_MIN,
        agent.TASK_SETTLE_MAX,
        agent.TASK_SETTLE_POLL,
        agent.TASK_SETTLE_EPS,
        agent.TASK_SETTLE_STABLE,
        agent.TASK_SETTLE_NOISE_PIXELS,
    ) = params
    cap = _SettleFakeCapture(mode)
    before = cap.thumb()
    detail: dict = {}
    t = time.perf_counter()
    await agent._settle_after_action(cap, before, 99, detail)
    wall_ms = _ms(t)
    return {
        "wall_ms": round(wall_ms, 1),
        "wait_ms": round(detail.get("settle_wait_ms", 0.0), 1),
        "polls": detail.get("settle_poll_count", 0.0),
        "thumbs": cap.calls,
    }


async def bench_settle() -> dict:
    old_params = (0.35, 2.5, 0.25, 0.02, 2, 0)
    new_params = (
        agent.TASK_SETTLE_MIN,
        agent.TASK_SETTLE_MAX,
        agent.TASK_SETTLE_POLL,
        agent.TASK_SETTLE_EPS,
        agent.TASK_SETTLE_STABLE,
        agent.TASK_SETTLE_NOISE_PIXELS,
    )
    agent.bus.running = True
    agent.bus.intent_seq = 99
    agent._ui_task_snapshot = _fake_ui_snapshot
    agent._foreground_window_title = _fake_fg
    out: dict = {"old_params": list(old_params), "current_params": list(new_params), "cases": []}
    for mode in ("idle", "caret_blink", "react_350ms_then_still", "animated_forever"):
        old_res = await _settle_case(mode, old_params)
        new_res = await _settle_case(mode, new_params)
        out["cases"].append({
            "mode": mode,
            "old": old_res,
            "current": new_res,
            "saved_ms": round(old_res["wall_ms"] - new_res["wall_ms"], 1),
        })
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-capture", action="store_true")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    result: dict = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "config": {
            "TASK_SETTLE_MIN": agent.TASK_SETTLE_MIN,
            "TASK_SETTLE_MAX": agent.TASK_SETTLE_MAX,
            "TASK_SETTLE_POLL": agent.TASK_SETTLE_POLL,
            "TASK_SETTLE_EPS": agent.TASK_SETTLE_EPS,
            "TASK_SETTLE_STABLE": agent.TASK_SETTLE_STABLE,
            "TASK_SETTLE_NOISE_PIXELS": agent.TASK_SETTLE_NOISE_PIXELS,
        },
    }
    if not args.skip_capture:
        result["capture"] = bench_capture()
    result["settle"] = asyncio.run(bench_settle())
    text = json.dumps(result, indent=2)
    print(text)
    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        print("wrote", p)


if __name__ == "__main__":
    main()
