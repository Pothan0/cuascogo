"""Stage 0 tests: preconnect isolation and per-step causal telemetry.

No real desktop input, screenshots, or provider calls are used here.
"""

import asyncio
import json
import time
from types import SimpleNamespace

import agent


def test_azure_client_wait_offloaded_and_timed(monkeypatch):
    """A slow client construction must not block the event loop and must be timed."""
    ticks = []

    class FakeResponse:
        output_text = '{"ok": true}'
        usage = None

    class FakeResponses:
        async def create(self, **kwargs):
            return FakeResponse()

    client = SimpleNamespace(responses=FakeResponses())

    def slow_get_client():
        time.sleep(0.15)
        return client, "v1"

    monkeypatch.setattr(agent, "_get_azure_client", slow_get_client)
    monkeypatch.setattr(agent, "_reasoning_effort_for", lambda model: "")

    async def run():
        async def ticker():
            for _ in range(4):
                await asyncio.sleep(0.02)
                ticks.append(time.monotonic())

        meta = {}
        tick_task = asyncio.create_task(ticker())
        parsed, text = await agent._call_model_json(
            "azure", "prompt", b"jpeg-bytes", {"type": "object"},
            "test_schema", 50, 5.0, call_meta=meta,
        )
        finished = time.monotonic()
        await tick_task
        return parsed, text, meta, finished

    parsed, text, meta, finished = asyncio.run(run())
    assert parsed == {"ok": True}
    assert text == '{"ok": true}'
    assert len(ticks) == 4
    assert max(ticks) < finished, "event loop was blocked during client construction"
    assert meta["client_wait_ms"] >= 100.0
    assert meta["provider_ms"] is not None and meta["provider_ms"] < 100.0


def test_start_and_reap_azure_warmup(monkeypatch):
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def fake_preconnect(timeout=3.0):
        started.set()
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return False

    monkeypatch.setattr(agent, "TASK_PRECONNECT", True)
    monkeypatch.setattr(agent, "_preconnect_azure", fake_preconnect)

    async def run():
        task = agent._start_azure_warmup()
        assert task is not None
        await started.wait()
        assert agent._start_azure_warmup() is task
        await agent._reap_azure_warmup(task)
        return task

    task = asyncio.run(run())
    assert task.done()
    assert cancelled.is_set()

    monkeypatch.setattr(agent, "TASK_PRECONNECT", False)
    async def disabled():
        return agent._start_azure_warmup()

    assert asyncio.run(disabled()) is None


def _live_shape_mocks(monkeypatch, tmp_path):
    """Minimal fake capture/UIA/executor for live-shaped run_task tests."""
    monkeypatch.setattr(agent, "TASK_SAVE_TRACES", True)
    monkeypatch.setattr(agent, "TASK_TRACE_DIR", str(tmp_path))
    monkeypatch.setattr(agent, "TASK_PROMPT_CACHE", True)
    monkeypatch.setattr(agent, "TASK_SETTLE_MIN", 0.01)
    monkeypatch.setattr(agent, "TASK_SETTLE_MAX", 0.05)
    monkeypatch.setattr(agent, "TASK_SETTLE_POLL", 0.005)
    monkeypatch.setattr(agent, "TASK_SETTLE_STABLE", 1)
    monkeypatch.setattr(agent, "TASK_SETTLE_NOISE_PIXELS", 8)
    monkeypatch.setattr(agent, "TASK_VERIFY_DONE", True)
    monkeypatch.setattr(agent, "TASK_MAX_STEPS", 5)
    monkeypatch.setattr(agent, "_screen_size", lambda: (1600, 1000))
    monkeypatch.setattr(agent, "_foreground_window_title", lambda: "Desktop")
    monkeypatch.setattr(
        agent, "_ui_task_snapshot",
        lambda timeout=2.5: [{
            "id": "E0", "role": "button", "name": "Start",
            "x": 5, "y": 5, "rect": [0, 0, 10, 10],
        }],
    )
    monkeypatch.setattr(
        agent, "_perform_action", lambda params, size, dry=False: "clicked"
    )
    thumb = bytes(agent.TASK_THUMB_W * agent.TASK_THUMB_H)

    class FakeCapture:
        def __init__(self, width):
            self.width = width

        def snapshot(self, elements, annotate=True):
            return b"fake-jpeg", thumb, (1600, 1000)

        def thumb(self):
            return thumb

        def close(self):
            pass

    monkeypatch.setattr(agent, "_TaskCapture", FakeCapture)
    return thumb


def _fake_call_log(call_log, phase, step, *, client_wait_ms=2.0, provider_ms=8.0):
    if call_log is not None:
        call_log.append({
            "phase": phase, "step": step, "attempt": 1,
            "ok": True, "aborted": False, "simulated": False,
            "latency_ms": 10.0, "usage": {
                "input_tokens": 100, "output_tokens": 10,
                "total_tokens": 110, "cached_input_tokens": 20,
                "reasoning_tokens": 0,
            },
            "model": "gpt-4.1-mini", "api": "responses",
            "client_wait_ms": client_wait_ms,
            "provider_ms": provider_ms, "error": None,
        })


def test_run_task_causal_trace_and_no_preconnect_wait(monkeypatch, tmp_path):
    """Live-shaped fake loop writes causal.jsonl/metrics.json without images."""
    _live_shape_mocks(monkeypatch, tmp_path)

    async def forbidden_preconnect(timeout=3.0):
        raise AssertionError("run_task must not invoke preconnect")

    monkeypatch.setattr(agent, "_preconnect_azure", forbidden_preconnect)

    async def fake_ask_json(*args, **kwargs):
        phase = kwargs.get("phase", "step")
        step = kwargs.get("step")
        await asyncio.sleep(0.01)
        _fake_call_log(kwargs.get("call_log"), phase, step)
        if phase == "verify":
            return {"verified": True, "reason": "ok"}
        if step == 1:
            return {
                "thought": "click", "memory": "clicked",
                "action": "click", "x": 500, "y": 500,
            }
        return {
            "thought": "done", "memory": "done",
            "action": "done", "text": "finished",
        }

    monkeypatch.setattr(agent, "_ask_json", fake_ask_json)

    async def run():
        agent._reset_bus_state()
        intent = agent.submit_intent("fake task")
        return await agent.run_task(intent, provider="azure", sim=False)

    report = asyncio.run(run())
    assert report["status"] == "done", report["reason"]
    assert report["step_count"] == 2
    metrics = report["metrics"]
    assert metrics["phase_detail_ms"]["preconnect_wait_ms"] == 0.0
    summary = metrics["causal_summary"]
    assert summary["records"] == 2
    assert summary["outcomes"] == {"action": 1, "done_verified": 1}
    assert summary["observation_sources"] == {
        "fresh_observe": 1, "settle_reuse": 1,
    }
    assert summary["ttfa_ms"] is not None
    assert summary["spans_ms"]["model_ms"]["count"] == 2
    assert summary["spans_ms"]["settle_ms"]["count"] == 1
    startup = metrics["startup"]
    assert startup["process_to_task_accept_ms"] >= 0.0
    assert startup["queue_wait_ms"] >= 0.0
    assert startup["process_to_task_start_ms"] >= (
        startup["process_to_task_accept_ms"]
    )
    assert startup["process_to_first_action_ms"] == round(
        startup["process_to_task_start_ms"] + summary["ttfa_ms"], 1
    )
    phases = metrics["phases_ms"]
    assert abs(
        (phases["accounted"] + phases["overhead"]) - metrics["duration_ms"]
    ) < 25.0

    trace_dir = report["trace_dir"]
    assert trace_dir
    causal_path = tmp_path / trace_dir.split("\\")[-1] / "causal.jsonl"
    if not causal_path.exists():
        causal_path = tmp_path / trace_dir.split("/")[-1] / "causal.jsonl"
    assert causal_path.exists()
    records = [
        json.loads(line) for line in
        causal_path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert [r["step"] for r in records] == [1, 2]
    for rec in records:
        assert "image" not in rec and "raw" not in rec and "thought" not in rec
        assert rec["step_ms"] >= 0
        assert rec["preconnect_wait_ms"] == 0.0
        assert rec["queue_wait_ms"] == 0.0
    assert records[0]["observation_source"] == "fresh_observe"
    assert records[0]["state_version"] == 1
    assert records[1]["observation_source"] == "settle_reuse"
    assert records[1]["state_version"] == 2
    assert records[0]["model_client_wait_ms"] == 2.0

    steps_lines = [
        json.loads(line) for line in
        (causal_path.parent / "steps.jsonl").read_text(
            encoding="utf-8"
        ).splitlines() if line.strip()
    ]
    action_recs = [r for r in steps_lines if r.get("kind") == "action"]
    assert action_recs and action_recs[0]["action_id"] == "a1"
    saved_metrics = json.loads(
        (causal_path.parent / "metrics.json").read_text(encoding="utf-8")
    )
    assert saved_metrics["causal_summary"]["records"] == 2


def test_run_task_records_invalid_and_stale_rejections(monkeypatch, tmp_path):
    """Rejected plans are causal records with no dispatch timestamps."""
    _live_shape_mocks(monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "_action_still_fresh", lambda prev, now, params: False)

    async def fake_ask_json(*args, **kwargs):
        phase = kwargs.get("phase", "step")
        step = kwargs.get("step")
        await asyncio.sleep(0.005)
        _fake_call_log(kwargs.get("call_log"), phase, step)
        if phase == "verify":
            return {"verified": True, "reason": "ok"}
        if step == 1:
            return {
                "thought": "bad id", "memory": "",
                "action": "click", "element_id": "E999", "x": 0, "y": 0,
            }
        if step == 2:
            return {
                "thought": "stale click", "memory": "",
                "action": "click", "x": 500, "y": 500,
            }
        return {
            "thought": "done", "memory": "done",
            "action": "done", "text": "finished",
        }

    monkeypatch.setattr(agent, "_ask_json", fake_ask_json)

    async def run():
        agent._reset_bus_state()
        intent = agent.submit_intent("fake task")
        return await agent.run_task(intent, provider="azure", sim=False)

    report = asyncio.run(run())
    assert report["status"] == "done", report["reason"]
    assert report["step_count"] == 3
    summary = report["metrics"]["causal_summary"]
    assert summary["outcomes"] == {
        "invalid": 1, "stale_rejected": 1, "done_verified": 1,
    }
    assert summary["stale_rejections"] == 1
    assert summary["invalid_commands"] == 1
    assert summary["observation_sources"] == {"fresh_observe": 3}
    assert summary["spans_ms"]["stale_check_ms"]["count"] == 1
    assert "ttfa_ms" not in summary

    trace_dir = report["trace_dir"]
    causal_name = "causal.jsonl"
    trace_root = tmp_path
    candidates = list(trace_root.iterdir())
    assert len(candidates) == 1
    records = [
        json.loads(line) for line in
        (candidates[0] / causal_name).read_text(
            encoding="utf-8"
        ).splitlines() if line.strip()
    ]
    assert [r["outcome"] for r in records] == [
        "invalid", "stale_rejected", "done_verified",
    ]
    for rec in records[:2]:
        assert "dispatch_start_at_ms" not in rec
        assert "action_id" not in rec
    assert records[1]["stale_check_ms"] >= 0.0
    assert records[1]["state_version"] == 2


def test_run_task_cancellation_records_causal_outcome(monkeypatch, tmp_path):
    """Cancellation during a step still finalizes causal/metrics records."""
    _live_shape_mocks(monkeypatch, tmp_path)
    started = asyncio.Event()

    async def slow_ask(*args, **kwargs):
        started.set()
        await asyncio.sleep(30)

    monkeypatch.setattr(agent, "_ask_json", slow_ask)

    async def run():
        agent._reset_bus_state()
        intent = agent.submit_intent("fake task")
        task = asyncio.create_task(
            agent.run_task(intent, provider="azure", sim=False)
        )
        await started.wait()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        return agent.bus.task_reports[-1]

    report = asyncio.run(run())
    assert report["status"] == "cancelled"
    summary = report["metrics"]["causal_summary"]
    assert summary["outcomes"] == {"cancelled": 1}
    assert summary["cancelled_or_superseded"] == 1
    assert summary["records"] == 1


def test_summarize_causal_counts_and_inter_action():
    records = [
        {
            "step": 1, "outcome": "invalid", "observe_ms": 0.0,
            "model_ms": 10.0, "started_at_ms": 0.0, "ended_at_ms": 10.0,
            "step_ms": 10.0,
        },
        {
            "step": 2, "outcome": "action", "observe_ms": 5.0,
            "model_ms": 20.0, "exec_ms": 2.0, "settle_ms": 30.0,
            "started_at_ms": 10.0, "ended_at_ms": 70.0, "step_ms": 60.0,
            "dispatch_start_at_ms": 35.0, "dispatch_end_at_ms": 37.0,
            "settle_end_at_ms": 67.0,
        },
        {
            "step": 3, "outcome": "action", "observe_ms": 0.0,
            "model_ms": 15.0, "exec_ms": 3.0, "settle_ms": 25.0,
            "started_at_ms": 70.0, "ended_at_ms": 115.0, "step_ms": 45.0,
            "dispatch_start_at_ms": 85.0, "dispatch_end_at_ms": 88.0,
            "settle_end_at_ms": 113.0,
        },
        {
            "step": 4, "outcome": "stale_rejected", "observe_ms": 0.0,
            "model_ms": 5.0, "stale_check_ms": 2.0,
            "started_at_ms": 115.0, "ended_at_ms": 125.0, "step_ms": 10.0,
        },
    ]
    summary = agent._summarize_causal(records)
    assert summary["records"] == 4
    assert summary["outcomes"]["stale_rejected"] == 1
    assert summary["stale_rejections"] == 1
    assert summary["invalid_commands"] == 1
    assert summary["ttfa_ms"] == 35.0
    assert summary["first_action_input_complete_at_ms"] == 37.0
    assert summary["inter_action_ms"]["count"] == 1
    assert summary["inter_action_ms"]["max_ms"] == 18.0
