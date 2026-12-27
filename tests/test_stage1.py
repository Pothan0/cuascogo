"""Stage 1 tests: versioned state, readiness certs, observer, CAS executor.

All tests are offline/local: fake frames, fake UIA, fake model calls, no real
desktop input and no provider traffic.
"""

import asyncio
import json
from dataclasses import replace
import sys
import threading
import time

import pytest

import agent
import cua_runtime as cua

W, H = cua.WATCH_W, cua.WATCH_H
N = W * H
FULL_N = agent.TASK_THUMB_W * agent.TASK_THUMB_H


def _solid(v: int) -> bytes:
    return bytes([v]) * N


def _full(v: int = 0) -> bytes:
    return bytes([v]) * FULL_N


def _target_changed(base: int = 10, changed: int = 90) -> bytes:
    """Change a rectangle around normalized (500, 500) in the watch grid."""
    buf = bytearray(_solid(base))
    cx, cy = W // 2, H // 2
    for yy in range(max(0, cy - 5), min(H, cy + 6)):
        for xx in range(max(0, cx - 5), min(W, cx + 6)):
            buf[yy * W + xx] = changed
    return bytes(buf)


def _corner_changed(base: int = 10, changed: int = 90) -> bytes:
    """Change a corner far from normalized (500, 500)."""
    buf = bytearray(_solid(base))
    for yy in range(0, 6):
        for xx in range(0, 6):
            buf[yy * W + xx] = changed
    return bytes(buf)


def _elements() -> list[dict]:
    return [
        {
            "id": "E1", "role": "button", "name": "Equals", "x": 500, "y": 500,
            "rect": [400, 400, 600, 600], "focused": False,
        },
        {
            "id": "E2", "role": "edit", "name": "Display", "x": 500, "y": 500,
            "rect": [100, 100, 900, 300], "focused": True,
        },
    ]


def _commit(
    store: cua.StateStore,
    watch: bytes,
    *,
    source: str = "test_observe",
    at_ms: float | None = None,
    coherent: bool = True,
    fg: str = "Calculator",
    complete: bool = True,
) -> cua.Observation:
    return store.commit_observation(
        elements=_elements(),
        jpeg=b"fake-jpeg" if complete else None,
        thumb=_full(0) if complete else b"",
        dims=(1600, 1000) if complete else None,
        fg_title=fg,
        source=source,
        watch_thumb=watch,
        coherent=coherent,
        at_ms=at_ms,
    )


def test_state_store_version_monotonic_bounded_and_transitions():
    store = cua.StateStore(max_observations=2, max_transitions=3)
    store.set_observer(True, alive=True)
    watch = _solid(10)
    o1 = _commit(store, watch, at_ms=1000.0)
    assert o1.version == 1
    assert o1.snapshot_id == "v1:s0"
    o2 = _commit(store, watch, at_ms=1100.0)
    assert o2.version == 2
    assert store.current_version() == 2

    # Stable samples never invent versions.
    r = store.note_sample(watch, "Calculator", at_ms=1150.0, capture_ms=1.0)
    assert not r["changed"] and r["version"] == 2
    assert r["background_version"] is None

    # A change starts a transition; bounded quiet samples commit it.
    new_watch = _target_changed(10, 90)
    r1 = store.note_sample(
        new_watch, "Calculator", at_ms=1200.0, capture_ms=1.0,
        commit_quiet_ms=50.0, event_grace_ms=5.0,
    )
    assert r1["changed"] and r1["version"] == 2
    r2 = store.note_sample(
        new_watch, "Calculator", at_ms=1280.0, capture_ms=1.0,
        commit_quiet_ms=50.0, event_grace_ms=5.0,
    )
    assert r2["background_version"] is None  # needs 2 stable samples
    r3 = store.note_sample(
        new_watch, "Calculator", at_ms=1300.0, capture_ms=1.0,
        commit_quiet_ms=50.0, event_grace_ms=5.0,
    )
    assert r3["background_version"] == 3
    assert store.current_version() == 3
    bg = store.latest_observation()
    assert bg.source == "observer_settled" and not bg.complete
    assert bg.coherent

    # Locks/bounds: observation history and transition history are bounded.
    for i in range(5):
        _commit(store, new_watch, at_ms=2000.0 + i, source=f"c{i}")
    s = store.summary(at_ms=2200.0)
    assert s["version"] == 8
    assert s["observations_retained"] == 2
    assert s["transitions_recorded"] <= 3
    assert s["inbox"]["pending"] <= 1
    assert "thumb" not in json.dumps(s)
    assert "jpeg" not in json.dumps(s)

    # Plan generation only moves on semantic events/commits, not stable samples.
    gen_before = store.plan_generation()
    store.note_sample(new_watch, "Calculator", at_ms=2300.0)
    assert store.plan_generation() == gen_before
    store.note_ui_event("foreground", at_ms=2310.0)
    assert store.plan_generation() == gen_before + 1
    store.note_ui_event("layout_noise", at_ms=2320.0, semantic=False)
    assert store.plan_generation() == gen_before + 1


def test_certifier_ready_unstable_unknown_no_auto_ready():
    store = cua.StateStore()
    policy = cua.ReadinessPolicy(
        ready_quiet_ms=50.0,
        ready_stable_samples=2,
        no_change_grace_ms=80.0,
        event_grace_ms=5.0,
        unknown_after_ms=200.0,
        irreversible_quiet_ms=70.0,
        irreversible_stable_samples=3,
        commit_quiet_ms=40.0,
    )
    certifier = cua.ReadinessCertifier(policy)
    empty = certifier.certify(store)
    assert empty.status == cua.Readiness.UNKNOWN
    assert empty.reason == "no_observation"

    # Observer-enabled store requires fresh alive samples.
    store.set_observer(True, alive=True)
    watch = _solid(10)
    obs = _commit(store, watch, at_ms=1000.0)
    assert obs.version == 1
    c = certifier.certify(store, at_ms=1050.0)
    assert c.status == cua.Readiness.READY
    assert c.reason == "stable"

    # Event pending -> UNSTABLE, then timeout -> UNKNOWN (never automatic READY).
    store.note_ui_event("foreground", at_ms=1100.0)
    c1 = certifier.certify(store, at_ms=1150.0)
    assert c1.status == cua.Readiness.UNSTABLE
    assert c1.reason == "event_pending"
    c2 = certifier.certify(store, at_ms=1400.0)
    assert c2.status == cua.Readiness.UNKNOWN
    assert c2.reason == "event_unsettled"
    # Irreversible also times out to UNKNOWN, never READY.
    c2i = certifier.certify(
        store, at_ms=1400.0, risk=cua.RiskClass.IRREVERSIBLE_OUTBOUND
    )
    assert c2i.status == cua.Readiness.UNKNOWN

    # Action with visible effect: settling -> UNSTABLE, quiet -> READY.
    store2 = cua.StateStore()
    store2.set_observer(True, alive=True)
    _commit(store2, _solid(10), at_ms=2000.0)
    store2.mark_action_dispatched(
        "a1", "reversible_local", at_ms=2000.0, base_version=1
    )
    store2.note_sample(
        _solid(80), "Calculator", at_ms=2050.0, capture_ms=1.0,
        commit_quiet_ms=40.0, event_grace_ms=5.0,
    )
    c3 = certifier.certify(store2, at_ms=2070.0)
    assert c3.status == cua.Readiness.UNSTABLE
    assert c3.reason == "effect_settling"
    assert c3.effect_seen is True
    store2.note_sample(
        _solid(80), "Calculator", at_ms=2100.0, capture_ms=1.0,
        commit_quiet_ms=40.0, event_grace_ms=5.0,
    )
    r = store2.note_sample(
        _solid(80), "Calculator", at_ms=2130.0, capture_ms=1.0,
        commit_quiet_ms=40.0, event_grace_ms=5.0,
    )
    assert r["background_version"] == 2
    c4 = certifier.certify(store2, at_ms=2190.0)
    assert c4.status == cua.Readiness.READY
    assert c4.reason == "action_effect_settled"
    assert c4.effect_seen is True

    # No visible effect: grace + stable samples -> READY; otherwise timeout UNKNOWN.
    store3 = cua.StateStore()
    store3.set_observer(True, alive=True)
    _commit(store3, _solid(10), at_ms=3000.0)
    store3.mark_action_dispatched(
        "a2", "reversible_local", at_ms=3000.0, base_version=1
    )
    c5 = certifier.certify(store3, at_ms=3100.0)
    assert c5.status == cua.Readiness.UNSTABLE
    store3.note_sample(
        _solid(10), "Calculator", at_ms=3110.0, capture_ms=1.0
    )
    store3.note_sample(
        _solid(10), "Calculator", at_ms=3130.0, capture_ms=1.0
    )
    c6 = certifier.certify(store3, at_ms=3140.0)
    assert c6.status == cua.Readiness.READY
    assert c6.reason == "no_visible_effect_stable"
    # Missing samples (e.g. dead observer) remain UNSTABLE then UNKNOWN.
    store4 = cua.StateStore()
    store4.set_observer(True, alive=True)
    _commit(store4, _solid(10), at_ms=4000.0)
    store4.mark_action_dispatched(
        "a3", "reversible_local", at_ms=4000.0, base_version=1
    )
    c7 = certifier.certify(store4, at_ms=4250.0)
    assert c7.status == cua.Readiness.UNKNOWN
    assert c7.reason == "effect_unknown"
    stats = certifier.stats()
    assert stats["status_counts"].get("READY", 0) >= 2
    # Both the reversible and irreversible certs time out to UNKNOWN.
    assert stats["reason_counts"].get("event_unsettled") == 2


def test_latest_state_inbox_drops_obsolete_capacity_one():
    inbox = cua.LatestStateInbox()
    gens = [inbox.put({"n": i}) for i in range(6)]
    assert gens == [1, 2, 3, 4, 5, 6]
    assert inbox.stats()["submitted"] == 6
    assert inbox.stats()["dropped"] == 5
    assert inbox.stats()["pending"] == 1
    assert inbox.peek() == (6, {"n": 5})
    taken = inbox.take_latest()
    assert taken == (6, {"n": 5})
    assert inbox.take_latest() is None
    assert inbox.stats()["pending"] == 0
    assert inbox.generation() == 6

    store = cua.StateStore()
    for i in range(4):
        _commit(store, _solid(10 + i))
    latest = store.take_latest_notice()
    assert latest is not None
    gen, notice = latest
    assert gen == store.inbox_stats()["generation"]
    assert notice.version == 4
    assert store.take_latest_notice() is None


def _bound_obs(store, watch, *, fg="Calculator"):
    return _commit(store, watch, fg=fg)


def test_single_writer_executor_accepts_rejects_and_bounds():
    store = cua.StateStore()
    certifier = cua.ReadinessCertifier()
    watch = _solid(10)
    obs = _bound_obs(store, watch)
    executor = cua.SingleWriterExecutor(store, certifier)
    binding = cua.PlanBinding(
        action_id="a1", generation=store.plan_generation(),
        snapshot_version=obs.version, snapshot_id=obs.snapshot_id,
        risk=cua.RiskClass.REVERSIBLE_LOCAL,
        params={"action": "click", "x": 500, "y": 500},
        observed_at_ms=cua.now_ms(), fg_title="Calculator",
    )
    d1 = executor.dispatch(binding)
    assert d1.accepted, d1
    assert d1.decision == "accepted"
    assert d1.guard_ms < 50.0
    assert executor.in_flight() == "a1"
    assert store.pending_action()["action_id"] == "a1"

    # Single writer: a second action while one is in flight is rejected.
    d2 = executor.dispatch(binding)
    assert not d2.accepted and d2.decision == "writer_busy"
    assert executor.finish("a1")
    assert executor.in_flight() is None

    # Version drift alone does not invalidate a reversible plan whose target
    # is unchanged; the same drift still blocks an irreversible one.
    obs2 = _bound_obs(store, watch)
    d3 = executor.dispatch(binding)
    assert d3.accepted, d3
    assert d3.current_version == obs2.version
    assert executor.finish("a1")
    obs2 = _bound_obs(store, watch)
    risky = replace(binding, risk=cua.RiskClass.IRREVERSIBLE_OUTBOUND)
    d3b = executor.dispatch(risky)
    assert not d3b.accepted and d3b.decision == "stale_version"

    # Fresh target fingerprint rejection even when version still matches.
    binding2 = cua.PlanBinding(
        action_id="a2", generation=store.plan_generation(),
        snapshot_version=obs2.version, snapshot_id=obs2.snapshot_id,
        risk=cua.RiskClass.REVERSIBLE_LOCAL,
        params={"action": "click", "x": 500, "y": 500},
        observed_at_ms=cua.now_ms(), fg_title="Calculator",
    )
    fresh_exec = cua.SingleWriterExecutor(
        store, certifier,
        fresh_thumb_fn=lambda: _target_changed(10, 90),
        fresh_fg_fn=lambda: "Calculator",
    )
    d4 = fresh_exec.dispatch(binding2)
    assert not d4.accepted and d4.decision == "stale_target"
    assert d4.details["region_diff"] >= 12.0

    # Foreground change rejection.
    fg_exec = cua.SingleWriterExecutor(
        store, certifier, fresh_thumb_fn=lambda: watch,
        fresh_fg_fn=lambda: "Some Other Window",
    )
    d5 = fg_exec.dispatch(binding2)
    assert not d5.accepted and d5.decision == "stale_foreground"

    # A UI event blocks irreversible plans before dispatch.
    store.note_ui_event("foreground", at_ms=cua.now_ms())
    d6 = executor.dispatch(
        replace(binding2, risk=cua.RiskClass.IRREVERSIBLE_OUTBOUND)
    )
    assert not d6.accepted and d6.decision == "superseded_generation"

    # Explicit cancellation check.
    binding3 = cua.PlanBinding(
        action_id="a3", generation=store.plan_generation(),
        snapshot_version=store.current_version(),
        snapshot_id=store.latest_observation().snapshot_id,
        risk=cua.RiskClass.REVERSIBLE_LOCAL,
        params={"action": "click", "x": 500, "y": 500},
        observed_at_ms=cua.now_ms(), fg_title="Calculator",
    )
    d7 = executor.dispatch(binding3, cancel_check=lambda: False)
    assert not d7.accepted and d7.decision == "cancelled"

    # Irreversible requires a READY certificate and can never be speculative.
    store_ir = cua.StateStore()
    cert_ir = cua.ReadinessCertifier(
        cua.ReadinessPolicy(unknown_after_ms=100.0)
    )
    store_ir.set_observer(True, alive=True)
    obs_ir = _commit(store_ir, watch, at_ms=5000.0)
    exec_ir = cua.SingleWriterExecutor(store_ir, cert_ir)
    ir_binding = cua.PlanBinding(
        action_id="a4", generation=store_ir.plan_generation(),
        snapshot_version=obs_ir.version, snapshot_id=obs_ir.snapshot_id,
        risk=cua.RiskClass.IRREVERSIBLE_OUTBOUND,
        params={"action": "click", "x": 500, "y": 500},
        observed_at_ms=cua.now_ms(), fg_title="Calculator",
    )
    store_ir.note_ui_event("foreground", at_ms=5050.0)
    ir_ready_binding = cua.PlanBinding(
        action_id="a4", generation=store_ir.plan_generation(),
        snapshot_version=obs_ir.version, snapshot_id=obs_ir.snapshot_id,
        risk=cua.RiskClass.IRREVERSIBLE_OUTBOUND,
        params={"action": "click", "x": 500, "y": 500},
        observed_at_ms=cua.now_ms(), fg_title="Calculator",
    )
    d8 = exec_ir.dispatch(ir_ready_binding, at_ms=5100.0)
    assert not d8.accepted and d8.decision == "not_ready"
    assert d8.cert_status == "UNSTABLE"
    # After timeout the cert is UNKNOWN, still rejected.
    d9 = exec_ir.dispatch(ir_ready_binding, at_ms=5300.0)
    assert not d9.accepted and d9.decision == "not_ready"
    assert d9.cert_status == "UNKNOWN"
    speculative = cua.PlanBinding(
        action_id="a5", generation=store_ir.plan_generation(),
        snapshot_version=obs_ir.version, snapshot_id=obs_ir.snapshot_id,
        risk=cua.RiskClass.IRREVERSIBLE_OUTBOUND,
        params={"action": "click", "element_name": "Send", "x": 500, "y": 500},
        observed_at_ms=cua.now_ms(), fg_title="Calculator", speculative=True,
    )
    d10 = exec_ir.dispatch(speculative, at_ms=7500.0)
    assert not d10.accepted and d10.decision == "speculative_irreversible"

    # Clean stabilized store lets irreversible dispatch only with READY.
    store_clean = cua.StateStore()
    cert_clean = cua.ReadinessCertifier()
    obs_clean = _commit(store_clean, watch)
    exec_clean = cua.SingleWriterExecutor(store_clean, cert_clean)
    clean_binding = cua.PlanBinding(
        action_id="a6", generation=store_clean.plan_generation(),
        snapshot_version=obs_clean.version,
        snapshot_id=obs_clean.snapshot_id,
        risk=cua.RiskClass.IRREVERSIBLE_OUTBOUND,
        params={"action": "click", "element_name": "Send", "x": 500, "y": 500},
        observed_at_ms=cua.now_ms(), fg_title="Calculator",
    )
    d11 = exec_clean.dispatch(clean_binding)
    assert d11.accepted, d11
    assert d11.cert_status == "READY"
    assert exec_clean.finish("a6")

    # Guard timing is tracked and bounded (< 50 ms p95 requirement).
    for i in range(20):
        store_clean.clear_action()
        b = cua.PlanBinding(
            action_id=f"b{i}", generation=store_clean.plan_generation(),
            snapshot_version=store_clean.current_version(),
            snapshot_id=store_clean.latest_observation().snapshot_id,
            risk=cua.RiskClass.REVERSIBLE_LOCAL,
            params={"action": "click", "x": 500, "y": 500},
            observed_at_ms=cua.now_ms(), fg_title="Calculator",
        )
        d = exec_clean.dispatch(b)
        assert d.accepted
        exec_clean.finish(b.action_id)
    orig_stats = executor.stats()
    assert orig_stats["rejected"].get("writer_busy") == 1
    assert orig_stats["rejected"].get("stale_version") == 1
    assert orig_stats["rejected"].get("superseded_generation") == 1
    assert orig_stats["rejected"].get("cancelled") == 1
    stats = exec_clean.stats()
    assert stats["guard_ms"]["count"] >= 21
    assert stats["guard_ms"]["p95_ms"] < 50.0
    assert stats["accepted"] >= 21


def test_risk_classifier_classes():
    assert cua.classify_risk({"action": "wait"}) == cua.RiskClass.OBSERVE
    assert cua.classify_risk({"action": "done"}) == cua.RiskClass.OBSERVE
    assert cua.classify_risk({"action": "fail"}) == cua.RiskClass.OBSERVE
    assert cua.classify_risk(
        {"action": "type", "text": "hello"}, summary="type greeting"
    ) == cua.RiskClass.REVERSIBLE_LOCAL
    assert cua.classify_risk(
        {"action": "click"}, summary="open calculator"
    ) == cua.RiskClass.REVERSIBLE_LOCAL
    assert cua.classify_risk(
        {"action": "click", "element_name": "Send"}, summary="click send"
    ) == cua.RiskClass.IRREVERSIBLE_OUTBOUND
    assert cua.classify_risk(
        {"action": "click"}, summary="submit the order"
    ) == cua.RiskClass.IRREVERSIBLE_OUTBOUND
    assert cua.classify_risk(
        {"action": "key", "text": "ctrl+shift+delete"}
    ) == cua.RiskClass.IRREVERSIBLE_OUTBOUND
    assert cua.classify_risk(
        {"action": "key", "text": "enter"}
    ) == cua.RiskClass.REVERSIBLE_LOCAL


def test_observer_adaptive_samples_and_transitions():
    store = cua.StateStore()
    state = {"watch": _solid(10), "fg": "Calculator"}
    observer = cua.DesktopObserver(
        store,
        watch_fn=lambda: state["watch"],
        fg_fn=lambda: state["fg"],
        active_fps=60.0,
        idle_fps=10.0,
        hooks_enabled=False,
        active_hold_ms=120.0,
        commit_quiet_ms=30.0,
        event_grace_ms=1.0,
    )
    observer.start()
    try:
        store.set_observer_alive(True)
        obs = _commit(store, state["watch"])
        assert obs.version == 1
        # Need one active sample to establish a fast cadence.
        observer.mark_active(300.0)
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline and observer.stats()["samples"] < 2:
            time.sleep(0.01)
        assert observer.stats()["samples"] >= 2
        # Idle cadence is slower but still samples.
        time.sleep(0.45)
        st = observer.stats()
        assert st["active_samples"] >= 1
        assert st["idle_samples"] >= 1
        assert st["mean_sample_wall_ms"] >= 0.0

        # Meaningful visual change is detected and committed as one compact
        # settled transition, not one version per frame.
        observer.mark_active(400.0)
        state["watch"] = _target_changed(10, 90)
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            if store.current_version() >= 2:
                break
            time.sleep(0.01)
        assert store.current_version() == 2
        latest = store.latest_observation()
        assert latest.source == "observer_settled"
        assert not latest.complete
        trans = store.recent_transitions(4)
        assert any(t.get("kind") == "background_settle" for t in trans)
        bg = [t for t in trans if t.get("kind") == "background_settle"][-1]
        assert bg["frames"] >= 1
        assert bg["changed_pixels_max"] > 0
        assert "watch_thumb" not in json.dumps(bg)

        # Foreground-only change also triggers a background transition.
        state["fg"] = "Notepad"
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            if store.current_version() >= 3:
                break
            time.sleep(0.01)
        assert store.current_version() == 3
        assert store.current_fg_title() == "Notepad"
        stats = store.summary()
        assert stats["background_commits"] >= 2
        assert stats["full_commits"] == 1
        assert stats["mixed_commits"] == 0
    finally:
        observer.stop(timeout=0.5)


def test_observer_hooks_install_on_windows():
    if sys.platform != "win32":
        pytest.skip("WinEvent hooks are Windows-only")
    store = cua.StateStore()
    observer = cua.DesktopObserver(
        store,
        watch_fn=lambda: _solid(10),
        fg_fn=lambda: "Desktop",
        active_fps=20.0,
        idle_fps=5.0,
        hooks_enabled=True,
    )
    observer.start()
    try:
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            if observer.stats()["hooks_installed"]:
                break
            time.sleep(0.02)
        st = observer.stats()
        assert st["hooks_installed"], st
        # Callback path: semantic event bumps plan generation and state version
        # only when committed; direct store event is the same code path.
        gen = store.plan_generation()
        store.note_ui_event("foreground", at_ms=cua.now_ms())
        assert store.plan_generation() == gen + 1
    finally:
        observer.stop(timeout=0.5)


class _SettleCapture:
    def __init__(self, state):
        self.state = state

    def snapshot(self, elements, annotate=True):
        return b"jpeg", _full(0), (1600, 1000)

    def thumb(self):
        return _full(0)

    def watch_thumb(self):
        return self.state["watch"]

    def close(self):
        pass


def test_settle_stage1_effect_ready_and_faster_than_legacy(monkeypatch):
    monkeypatch.setattr(agent, "_ui_task_snapshot", lambda timeout=2.5: _elements())
    monkeypatch.setattr(agent, "_foreground_window_title", lambda: "Calculator")
    agent._reset_bus_state()
    intent = agent.submit_intent("settle test")
    state = {"watch": _solid(10)}
    capture = _SettleCapture(state)

    # --- Dynamic effect: observer detects change -> quiet -> READY -> commit.
    store = cua.StateStore()
    policy = cua.ReadinessPolicy(
        ready_quiet_ms=60.0, ready_stable_samples=2,
        no_change_grace_ms=150.0, event_grace_ms=1.0,
        unknown_after_ms=800.0, commit_quiet_ms=35.0,
    )
    certifier = cua.ReadinessCertifier(policy)
    observer = cua.DesktopObserver(
        store, watch_fn=lambda: state["watch"], fg_fn=lambda: "Calculator",
        active_fps=60.0, idle_fps=10.0, hooks_enabled=False,
        active_hold_ms=500.0, commit_quiet_ms=35.0, event_grace_ms=1.0,
    )
    observer.start()
    try:
        obs0 = _commit(store, state["watch"])
        assert obs0.version == 1
        store.mark_action_dispatched(
            "a1", "reversible_local", at_ms=cua.now_ms(),
            base_version=obs0.version,
        )
        timer = threading.Timer(
            0.04, lambda: state.__setitem__("watch", _target_changed(10, 90))
        )
        timer.start()
        detail = {}
        info = {}
        res = asyncio.run(agent._settle_after_action(
            capture, _full(0), intent.seq, detail,
            store=store, certifier=certifier, observer=observer,
            risk=cua.RiskClass.REVERSIBLE_LOCAL, info=info,
            max_wait_ms=1200.0,
        ))
        timer.cancel()
        assert len(res) == 6
        elements, jpeg, thumb, dims, fg, after_obs = res
        assert after_obs.source == "settle_observe"
        assert after_obs.coherent
        assert after_obs.version > obs0.version
        assert info["strategy"] == "effect_ready"
        assert info["cert_status"] == "READY"
        assert info["effect_seen"] is True
        assert info["wait_ms"] < 600.0
        assert detail["settle_poll_count"] >= 1
    finally:
        observer.stop(timeout=0.5)

    # --- No visible effect: short grace/stable cert replaces legacy min sleep.
    state2 = {"watch": _solid(20)}
    capture2 = _SettleCapture(state2)
    store2 = cua.StateStore()
    policy2 = cua.ReadinessPolicy(
        ready_quiet_ms=40.0, ready_stable_samples=1,
        no_change_grace_ms=70.0, event_grace_ms=1.0,
        unknown_after_ms=500.0, commit_quiet_ms=20.0,
    )
    cert2 = cua.ReadinessCertifier(policy2)
    observer2 = cua.DesktopObserver(
        store2, watch_fn=lambda: state2["watch"], fg_fn=lambda: "Calculator",
        active_fps=60.0, idle_fps=10.0, hooks_enabled=False,
        active_hold_ms=500.0, commit_quiet_ms=20.0, event_grace_ms=1.0,
    )
    observer2.start()
    try:
        obs2 = _commit(store2, state2["watch"])
        store2.mark_action_dispatched(
            "a2", "reversible_local", at_ms=cua.now_ms(),
            base_version=obs2.version,
        )
        detail2 = {}
        info2 = {}
        capture2.snapshot = lambda elements, annotate=True: (
            b"jpeg2", _full(0), (1600, 1000)
        )
        res2 = asyncio.run(agent._settle_after_action(
            capture2, _full(0), intent.seq, detail2,
            store=store2, certifier=cert2, observer=observer2,
            risk=cua.RiskClass.REVERSIBLE_LOCAL, info=info2,
            max_wait_ms=600.0,
        ))
        assert len(res2) == 6
        assert info2["strategy"] == "no_effect_ready"
        assert info2["cert_status"] == "READY"
        stage1_wait = info2["wait_ms"]
        assert stage1_wait < 400.0
    finally:
        observer2.stop(timeout=0.5)

    # Legacy path for comparison: fixed min sleep + thumbnail poll.
    monkeypatch.setattr(agent, "TASK_SETTLE_MIN", 0.30)
    monkeypatch.setattr(agent, "TASK_SETTLE_MAX", 0.6)
    monkeypatch.setattr(agent, "TASK_SETTLE_POLL", 0.02)
    monkeypatch.setattr(agent, "TASK_SETTLE_STABLE", 1)
    monkeypatch.setattr(agent, "TASK_SETTLE_EPS", 0.02)
    monkeypatch.setattr(agent, "TASK_SETTLE_NOISE_PIXELS", 8)
    detail_legacy = {}
    t0 = time.monotonic()
    legacy_res = asyncio.run(agent._settle_after_action(
        capture2, _full(0), intent.seq, detail_legacy,
    ))
    legacy_wall_ms = (time.monotonic() - t0) * 1000.0
    assert len(legacy_res) == 5
    legacy_wait = detail_legacy.get("settle_wait_ms", legacy_wall_ms)
    assert legacy_wait >= 300.0
    assert stage1_wait < legacy_wait * 0.6


def test_settle_timeout_motion_is_unknown_not_ready(monkeypatch):
    monkeypatch.setattr(agent, "_ui_task_snapshot", lambda timeout=2.5: _elements())
    monkeypatch.setattr(agent, "_foreground_window_title", lambda: "Calculator")
    agent._reset_bus_state()
    intent = agent.submit_intent("motion test")
    state = {"watch": _solid(10)}
    counter = {"n": 0}

    def moving_watch():
        counter["n"] += 1
        return _solid(10 + (counter["n"] % 200))

    capture = _SettleCapture(state)
    capture.watch_thumb = moving_watch
    store = cua.StateStore()
    policy = cua.ReadinessPolicy(
        ready_quiet_ms=50.0, ready_stable_samples=2,
        no_change_grace_ms=80.0, event_grace_ms=1.0,
        unknown_after_ms=160.0, commit_quiet_ms=80.0,
    )
    cert = cua.ReadinessCertifier(policy)
    observer = cua.DesktopObserver(
        store, watch_fn=moving_watch, fg_fn=lambda: "Calculator",
        active_fps=60.0, idle_fps=10.0, hooks_enabled=False,
        active_hold_ms=500.0, commit_quiet_ms=80.0, event_grace_ms=1.0,
    )
    observer.start()
    try:
        obs = _commit(store, state["watch"])
        store.mark_action_dispatched(
            "a1", "reversible_local", at_ms=cua.now_ms(),
            base_version=obs.version,
        )
        detail = {}
        info = {}
        res = asyncio.run(agent._settle_after_action(
            capture, _full(0), intent.seq, detail,
            store=store, certifier=cert, observer=observer,
            risk=cua.RiskClass.REVERSIBLE_LOCAL, info=info,
            max_wait_ms=900.0,
        ))
        assert len(res) == 6
        assert info["strategy"].startswith("unknown_")
        assert info["cert_status"] == "UNKNOWN"
        assert info["strategy"] != "effect_ready"
        assert info["wait_ms"] < 800.0
        # Mixed/failed retries never authorize a READY certificate.
        assert info["cert_reason"] in (
            "motion_unsettled", "effect_motion_unsettled", "effect_unsettled",
            "effect_questions", "effect_events_unsettled",
        )
    finally:
        observer.stop(timeout=0.5)


def _live_shape_stage1(monkeypatch, tmp_path):
    monkeypatch.setattr(agent, "TASK_SAVE_TRACES", True)
    monkeypatch.setattr(agent, "TASK_TRACE_DIR", str(tmp_path))
    monkeypatch.setattr(agent, "TASK_PROMPT_CACHE", True)
    monkeypatch.setattr(agent, "TASK_VERIFY_DONE", True)
    monkeypatch.setattr(agent, "TASK_MAX_STEPS", 4)
    monkeypatch.setattr(agent, "TASK_SETTLE_MIN", 0.01)
    monkeypatch.setattr(agent, "TASK_SETTLE_MAX", 0.6)
    monkeypatch.setattr(agent, "TASK_SETTLE_POLL", 0.005)
    monkeypatch.setattr(agent, "TASK_SETTLE_STABLE", 1)
    monkeypatch.setattr(agent, "TASK_SETTLE_NOISE_PIXELS", 8)
    monkeypatch.setattr(agent, "TASK_SETTLE_EPS", 0.02)
    monkeypatch.setattr(agent, "CUA_STAGE1", True)
    monkeypatch.setattr(agent, "CUA_OBSERVER", True)
    monkeypatch.setattr(agent, "CUA_OBSERVER_HOOKS", False)
    monkeypatch.setattr(agent, "CUA_OBSERVER_ACTIVE_FPS", 60.0)
    monkeypatch.setattr(agent, "CUA_OBSERVER_IDLE_FPS", 20.0)
    monkeypatch.setattr(agent, "CUA_COMMIT_QUIET_MS", 20.0)
    monkeypatch.setattr(agent, "CUA_READY_QUIET_MS", 30.0)
    monkeypatch.setattr(agent, "CUA_READY_STABLE_SAMPLES", 1)
    monkeypatch.setattr(agent, "CUA_NO_CHANGE_GRACE_MS", 50.0)
    monkeypatch.setattr(agent, "CUA_UNKNOWN_AFTER_MS", 250.0)
    monkeypatch.setattr(agent, "CUA_IRREVERSIBLE_QUIET_MS", 50.0)
    monkeypatch.setattr(agent, "CUA_IRREVERSIBLE_STABLE_SAMPLES", 2)
    monkeypatch.setattr(agent, "CUA_OBSERVE_RETRIES", 2)
    monkeypatch.setattr(agent, "CUA_STATE_MAX_OBSERVATIONS", 8)
    monkeypatch.setattr(agent, "CUA_STATE_MAX_TRANSITIONS", 32)
    monkeypatch.setattr(agent, "_screen_size", lambda: (1600, 1000))
    monkeypatch.setattr(agent, "_foreground_window_title", lambda: "Calculator")
    monkeypatch.setattr(agent, "_foreground_hwnd", lambda: 1)
    monkeypatch.setattr(
        agent, "_ui_task_snapshot",
        lambda timeout=2.5: [{
            "id": "E0", "role": "button", "name": "Equals", "x": 500,
            "y": 500, "rect": [400, 400, 600, 600],
        }],
    )
    state = {"watch": _solid(10)}
    actions: list[dict] = []

    def perform(params, size, dry=False):
        actions.append(dict(params))
        return f"did {params.get('action')}"

    monkeypatch.setattr(agent, "_perform_action", perform)

    class FakeCapture:
        def __init__(self, width):
            self.width = width

        def snapshot(self, elements, annotate=True):
            return b"fake-jpeg", _full(0), (1600, 1000)

        def thumb(self):
            return _full(0)

        def watch_thumb(self):
            return state["watch"]

        def close(self):
            pass

    monkeypatch.setattr(agent, "_TaskCapture", FakeCapture)
    return state, actions


def _fake_call_log(call_log, phase, step):
    if call_log is not None:
        call_log.append({
            "phase": phase, "step": step, "attempt": 1,
            "ok": True, "aborted": False, "simulated": False,
            "latency_ms": 8.0,
            "usage": {
                "input_tokens": 100, "output_tokens": 10,
                "total_tokens": 110, "cached_input_tokens": 20,
                "reasoning_tokens": 0,
            },
            "model": "gpt-4.1-mini", "api": "responses",
            "client_wait_ms": 1.0, "provider_ms": 6.0, "error": None,
        })


def test_run_task_stage1_runtime_versions_guard_and_metrics(monkeypatch, tmp_path):
    state, actions = _live_shape_stage1(monkeypatch, tmp_path)

    async def fake_ask_json(*args, **kwargs):
        phase = kwargs.get("phase", "step")
        step = kwargs.get("step")
        await asyncio.sleep(0.005)
        _fake_call_log(kwargs.get("call_log"), phase, step)
        if phase == "verify":
            return {"verified": True, "reason": "calculator shows 5"}
        if step == 1:
            return {
                "thought": "click equals", "memory": "clicked equals",
                "action": "click", "x": 500, "y": 500,
            }
        return {
            "thought": "done", "memory": "done",
            "action": "done", "text": "finished",
        }

    monkeypatch.setattr(agent, "_ask_json", fake_ask_json)

    async def run():
        agent._reset_bus_state()
        intent = agent.submit_intent("fake stage1 task")
        return await agent.run_task(intent, provider="azure", sim=False)

    report = asyncio.run(run())
    assert report["status"] == "done", report["reason"]
    assert len(actions) == 1 and actions[0]["action"] == "click"
    m = report["metrics"]
    runtime = m["runtime"]
    assert runtime["enabled"] is True
    assert runtime["risk_counts"]["reversible_local"] >= 1
    assert runtime["executor"]["accepted"] == 1
    assert runtime["executor"]["guard_ms"]["p95_ms"] < 50.0
    assert runtime["observer"] is not None
    assert runtime["observer"]["samples"] >= 0
    assert runtime["state"]["version"] >= 2
    assert runtime["state"]["full_commits"] >= 2
    assert runtime["state"]["observations_retained"] <= 8
    assert runtime["state"]["transitions_recorded"] <= 32
    assert runtime["settle_strategy_counts"].get("no_effect_ready", 0) == 1
    assert m["causal_summary"]["outcomes"] == {
        "action": 1, "done_verified": 1,
    }
    assert m["causal_summary"]["observation_sources"] == {
        "fresh_observe": 1, "settle_reuse": 1,
    }
    trace_dir = report["trace_dir"]
    base = tmp_path / trace_dir.replace("\\", "/").split("/")[-1]
    causal = [
        json.loads(line) for line in
        (base / "causal.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(causal) == 2
    first, second = causal
    assert first["state_version"] == 1
    assert first["snapshot_id"].startswith("v1:")
    assert first["guard_decision"] == "accepted"
    assert first["guard_cert_status"] == "READY"
    assert first["risk_class"] == "reversible_local"
    assert first["settle_strategy"] == "no_effect_ready"
    assert first["settle_cert_status"] == "READY"
    assert first["settle_observe_coherent"] is True
    assert first["action_id"] == "a1"
    assert second["observation_source"] == "settle_reuse"
    assert second["state_version"] == 2
    assert second["verify_state_version"] > second["state_version"]
    assert second["verify_observation_coherent"] is True
    assert second["verify_snapshot_id"].startswith("v3:")
    # Timing/metadata-only records: no images/raw payloads.
    for rec in causal:
        for key in ("image", "raw", "thought", "thumb", "jpeg"):
            assert key not in rec


def test_run_task_stage1_rejects_stale_plan_and_replans(monkeypatch, tmp_path):
    state, actions = _live_shape_stage1(monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "CUA_OBSERVER", False)

    async def fake_ask_json(*args, **kwargs):
        phase = kwargs.get("phase", "step")
        step = kwargs.get("step")
        await asyncio.sleep(0.01)
        _fake_call_log(kwargs.get("call_log"), phase, step)
        if phase == "verify":
            return {"verified": True, "reason": "ok"}
        if step == 1:
            # Disturb the target region while the model is "thinking".
            state["watch"] = _target_changed(10, 90)
            return {
                "thought": "click stale target", "memory": "tried click",
                "action": "click", "x": 500, "y": 500,
            }
        return {
            "thought": "done", "memory": "done",
            "action": "done", "text": "finished",
        }

    monkeypatch.setattr(agent, "_ask_json", fake_ask_json)

    async def run():
        agent._reset_bus_state()
        intent = agent.submit_intent("stale target task")
        return await agent.run_task(intent, provider="azure", sim=False)

    report = asyncio.run(run())
    assert report["status"] == "done", report["reason"]
    assert actions == []
    summary = report["metrics"]["causal_summary"]
    assert summary["outcomes"] == {"stale_rejected": 1, "done_verified": 1}
    assert summary["stale_rejections"] == 1
    assert report["metrics"]["runtime"]["executor"]["guard_ms"]["count"] == 1
    assert report["metrics"]["runtime"]["executor"]["accepted"] == 0
    trace_dir = report["trace_dir"]
    base = tmp_path / trace_dir.replace("\\", "/").split("/")[-1]
    causal = [
        json.loads(line) for line in
        (base / "causal.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    first = causal[0]
    assert first["outcome"] == "stale_rejected"
    assert first["guard_decision"] in ("stale_target", "stale_version")
    assert "dispatch_start_at_ms" not in first
    assert "action_id" not in first


def test_run_task_stage1_drift_away_from_target_does_not_block_clicks(
    monkeypatch, tmp_path
):
    state, actions = _live_shape_stage1(monkeypatch, tmp_path)
    stores: list[cua.StateStore] = []
    orig_store = cua.StateStore

    class CapturingStore(orig_store):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            stores.append(self)

    monkeypatch.setattr(agent.cua, "StateStore", CapturingStore)
    monkeypatch.setattr(agent, "CUA_OBSERVER", False)

    async def fake_ask_json(*args, **kwargs):
        phase = kwargs.get("phase", "step")
        step = kwargs.get("step")
        await asyncio.sleep(0.005)
        _fake_call_log(kwargs.get("call_log"), phase, step)
        if phase == "verify":
            return {"verified": True, "reason": "ok"}
        if step == 1:
            # A new committed state version arrives mid-decision.
            st = stores[-1]
            _commit(st, state["watch"], source="external_change")
            return {
                "thought": "click", "memory": "",
                "action": "click", "x": 500, "y": 500,
            }
        if step == 2:
            # A semantic UI event advances the plan generation mid-decision.
            stores[-1].note_ui_event("foreground", at_ms=cua.now_ms())
            return {
                "thought": "click again", "memory": "",
                "action": "click", "x": 500, "y": 500,
            }
        return {
            "thought": "done", "memory": "done",
            "action": "done", "text": "finished",
        }

    monkeypatch.setattr(agent, "_ask_json", fake_ask_json)

    async def run():
        agent._reset_bus_state()
        intent = agent.submit_intent("version drift task")
        return await agent.run_task(intent, provider="azure", sim=False)

    report = asyncio.run(run())
    assert report["status"] == "done", report["reason"]
    # Neither change touched the target, so both clicks run.
    assert [a["action"] for a in actions] == ["click", "click"]
    summary = report["metrics"]["causal_summary"]
    assert summary["outcomes"] == {"action": 2, "done_verified": 1}
    assert report["metrics"]["runtime"]["executor"]["rejected"] == {}


def test_run_task_stage1_fail_closed_on_incoherent_verify(
    monkeypatch, tmp_path
):
    state, actions = _live_shape_stage1(monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "CUA_OBSERVER", False)
    monkeypatch.setattr(agent, "CUA_OBSERVE_RETRIES", 1)

    stores: list[cua.StateStore] = []
    orig_store = cua.StateStore

    class CapturingStore(orig_store):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            stores.append(self)

    monkeypatch.setattr(agent.cua, "StateStore", CapturingStore)
    snap_calls = {"n": 0}

    def snap(timeout=2.5):
        snap_calls["n"] += 1
        # Every second snapshot is verify observation; disturb it mid-read.
        if snap_calls["n"] % 2 == 0:
            stores[-1].note_ui_event("foreground", at_ms=cua.now_ms())
        return [{
            "id": "E0", "role": "button", "name": "Equals",
            "x": 500, "y": 500, "rect": [400, 400, 600, 600],
        }]

    monkeypatch.setattr(agent, "_ui_task_snapshot", snap)
    calls = {"step": 0, "verify": 0}

    async def fake_ask_json(*args, **kwargs):
        phase = kwargs.get("phase", "step")
        calls[phase] = calls.get(phase, 0) + 1
        await asyncio.sleep(0.005)
        _fake_call_log(kwargs.get("call_log"), phase, kwargs.get("step"))
        if phase == "verify":
            return {"verified": True, "reason": "should not be called"}
        return {
            "thought": "done", "memory": "done",
            "action": "done", "text": "finished",
        }

    monkeypatch.setattr(agent, "_ask_json", fake_ask_json)

    async def run():
        agent._reset_bus_state()
        intent = agent.submit_intent("incoherent verify task")
        return await agent.run_task(intent, provider="azure", sim=False)

    report = asyncio.run(run())
    assert report["status"] == "failed"
    assert actions == []
    assert calls["step"] == 3 and calls["verify"] == 0
    summary = report["metrics"]["causal_summary"]
    assert summary["outcomes"] == {"done_rejected": 3}
    trace_dir = report["trace_dir"]
    base = tmp_path / trace_dir.replace("\\", "/").split("/")[-1]
    causal = [
        json.loads(line) for line in
        (base / "causal.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(causal) == 3
    for rec in causal:
        assert rec["outcome"] == "done_rejected"
        assert rec["verify_observation_coherent"] is False
        assert rec["verify_calls"] == 0
    assert report["metrics"]["runtime"]["state"]["mixed_commits"] >= 3


def test_run_task_stage1_skips_incoherent_settle_reuse(
    monkeypatch, tmp_path
):
    state, actions = _live_shape_stage1(monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "CUA_OBSERVER", False)
    monkeypatch.setattr(agent, "CUA_OBSERVE_RETRIES", 1)

    stores: list[cua.StateStore] = []
    orig_store = cua.StateStore

    class CapturingStore(orig_store):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            stores.append(self)

    monkeypatch.setattr(agent.cua, "StateStore", CapturingStore)
    snap_calls = {"n": 0}

    def snap(timeout=2.5):
        snap_calls["n"] += 1
        # Call 2 is settle observation after step 1's click; disturb it.
        if snap_calls["n"] == 2:
            stores[-1].note_ui_event("foreground", at_ms=cua.now_ms())
        return [{
            "id": "E0", "role": "button", "name": "Equals",
            "x": 500, "y": 500, "rect": [400, 400, 600, 600],
        }]

    monkeypatch.setattr(agent, "_ui_task_snapshot", snap)

    async def fake_ask_json(*args, **kwargs):
        phase = kwargs.get("phase", "step")
        step = kwargs.get("step")
        await asyncio.sleep(0.005)
        _fake_call_log(kwargs.get("call_log"), phase, step)
        if phase == "verify":
            return {"verified": True, "reason": "ok"}
        if step == 1:
            return {
                "thought": "click", "memory": "",
                "action": "click", "x": 500, "y": 500,
            }
        return {
            "thought": "done", "memory": "done",
            "action": "done", "text": "finished",
        }

    monkeypatch.setattr(agent, "_ask_json", fake_ask_json)

    async def run():
        agent._reset_bus_state()
        intent = agent.submit_intent("incoherent settle task")
        return await agent.run_task(intent, provider="azure", sim=False)

    report = asyncio.run(run())
    assert report["status"] == "done", report["reason"]
    assert len(actions) == 1
    summary = report["metrics"]["causal_summary"]
    assert summary["outcomes"] == {"action": 1, "done_verified": 1}
    assert summary["observation_sources"] == {"fresh_observe": 2}
    trace_dir = report["trace_dir"]
    base = tmp_path / trace_dir.replace("\\", "/").split("/")[-1]
    causal = [
        json.loads(line) for line in
        (base / "causal.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    first, second = causal
    assert first["outcome"] == "action"
    assert first["settle_observe_coherent"] is False
    assert second["observation_source"] == "fresh_observe"
    # Incoherent settle observation v2 was committed but not planned on.
    assert second["state_version"] == 3
    assert report["metrics"]["runtime"]["state"]["mixed_commits"] >= 1


def test_trace_includes_decision_evidence_for_stale(monkeypatch, tmp_path):
    # Ensure stale guard decisions include planned element info and a watch diff record.
    state, actions = _live_shape_stage1(monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "CUA_OBSERVER", False)

    stores: list[cua.StateStore] = []
    orig_store = cua.StateStore

    class CapturingStore(orig_store):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            stores.append(self)

    monkeypatch.setattr(agent.cua, "StateStore", CapturingStore)

    async def fake_ask_json(*args, **kwargs):
        phase = kwargs.get("phase", "step")
        step = kwargs.get("step")
        await asyncio.sleep(0.005)
        _fake_call_log(kwargs.get("call_log"), phase, step)
        if phase == "verify":
            return {"verified": True, "reason": "ok"}
        if step == 1:
            # The target region changes mid-decision -> stale_target.
            state["watch"] = _target_changed(10, 90)
            return {"thought": "click", "memory": "", "action": "click", "x": 500, "y": 500}
        return {"thought": "done", "memory": "done", "action": "done", "text": "finished"}

    monkeypatch.setattr(agent, "_ask_json", fake_ask_json)

    async def run():
        agent._reset_bus_state()
        intent = agent.submit_intent("version drift evidence task")
        return await agent.run_task(intent, provider="azure", sim=False)

    report = asyncio.run(run())
    base = tmp_path / report["trace_dir"].replace("\\", "/").split("/")[-1]
    steps_lines = (base / "steps.jsonl").read_text(encoding="utf-8").splitlines()
    causal_lines = (base / "causal.jsonl").read_text(encoding="utf-8").splitlines()
    causal = [json.loads(line) for line in causal_lines if line.strip()]
    # first stale_rejected should include planned_element_id/name keys in trace
    # Decision evidence record should exist with watch_diff
    # decision_evidence record should exist with watch_diff
    found = False
    for line in steps_lines + causal_lines:
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("kind") == "decision_evidence":
            assert r["watch_diff"] >= 12.0
            found = True
            break
    assert found

def test_launch_heuristic_does_not_hijack_run_dialog_or_app_controls():
    # Run dialog: clicking OK must never be rewritten.
    p, why = agent._apply_launch_heuristic(
        {
            "action": "click", "element_id": "E17", "element_name": "OK",
            "x": 800, "y": 700, "summary": "click OK",
        },
        "open calculator and add 2 and 3",
        "Run",
    )
    assert why == ""
    assert p["action"] == "click" and p["element_name"] == "OK"

    # Inside the requested app: clicking its controls must never be rewritten.
    p, why = agent._apply_launch_heuristic(
        {
            "action": "click", "element_id": "E3", "element_name": "5",
            "x": 500, "y": 500, "summary": "click 5",
        },
        "open calculator and add 2 and 3",
        "Calculator",
    )
    assert why == ""
    assert p["action"] == "click" and p["element_name"] == "5"

    # Clearly grounded matching app control (e.g. taskbar button) is allowed.
    p, why = agent._apply_launch_heuristic(
        {
            "action": "click", "element_id": "E12", "element_name": "Calculator",
            "x": 500, "y": 990, "summary": "click Calculator",
        },
        "open calculator and add 2 and 3",
        "Desktop",
    )
    assert why == ""
    assert p["action"] == "click"

    # Start surface click on a wrong/non-matching tile -> deterministic Win+R.
    p, why = agent._apply_launch_heuristic(
        {
            "action": "click", "element_id": "E2", "element_name": "Prime Video",
            "x": 100, "y": 300, "summary": "click tile",
        },
        "open calculator and add 2 and 3",
        "Start",
    )
    assert why == "start_surface_click"
    assert p["action"] == "launch" and p["text"] == "calc"

    # Repeated no-effect click while target app not open -> Win+R after one
    # prior no-effect attempt; first attempt is allowed.
    click_params = {
        "action": "click", "element_id": "E5", "element_name": "Desktop icon",
        "x": 50, "y": 50, "summary": "click icon",
    }
    p, why = agent._apply_launch_heuristic(
        click_params, "open calculator", "Desktop"
    )
    assert why == "" and p["action"] == "click"
    p, why = agent._apply_launch_heuristic(
        click_params, "open calculator", "Desktop",
        last_element_id="E5",
    )
    assert why == "repeated_same_target"
    assert p["action"] == "launch" and p["text"] == "calc"

    # A repeated no-effect click inside Run dialog is still not rewritten.
    p, why = agent._apply_launch_heuristic(
        {
            "action": "click", "element_id": "E17", "element_name": "OK",
            "x": 800, "y": 700, "summary": "click OK",
        },
        "open calculator",
        "Run",
    )
    assert why == "" and p["action"] == "click"


def test_run_task_keeps_run_dialog_ok_click(monkeypatch, tmp_path):
    state, actions = _live_shape_stage1(monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "CUA_OBSERVER", False)
    monkeypatch.setattr(agent, "_foreground_window_title", lambda: "Run")
    monkeypatch.setattr(
        agent, "_ui_task_snapshot",
        lambda timeout=2.5: [{
            "id": "E0", "role": "button", "name": "OK", "x": 800,
            "y": 700, "rect": [760, 680, 840, 720],
        }],
    )

    async def fake_ask_json(*args, **kwargs):
        phase = kwargs.get("phase", "step")
        step = kwargs.get("step")
        await asyncio.sleep(0.005)
        _fake_call_log(kwargs.get("call_log"), phase, step)
        if phase == "verify":
            return {"verified": True, "reason": "calculator shows 5"}
        if step == 1:
            return {
                "thought": "click OK in Run dialog",
                "memory": "Run dialog open with calc typed",
                "action": "click", "element_id": "E0",
            }
        return {
            "thought": "done", "memory": "done",
            "action": "done", "text": "finished",
        }

    monkeypatch.setattr(agent, "_ask_json", fake_ask_json)

    async def run():
        agent._reset_bus_state()
        intent = agent.submit_intent("open calculator and add 2 and 3")
        return await agent.run_task(intent, provider="azure", sim=False)

    report = asyncio.run(run())
    assert report["status"] == "done", report["reason"]
    assert len(actions) == 1
    assert actions[0]["action"] == "click"
    assert actions[0]["element_name"] == "OK"


def test_run_task_start_tile_click_rewritten_to_win_r(monkeypatch, tmp_path):
    state, actions = _live_shape_stage1(monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "CUA_OBSERVER", False)
    monkeypatch.setattr(agent, "_foreground_window_title", lambda: "Start")
    monkeypatch.setattr(
        agent, "_ui_task_snapshot",
        lambda timeout=2.5: [{
            "id": "E0", "role": "button", "name": "Prime Video", "x": 100,
            "y": 300, "rect": [80, 280, 140, 340],
        }],
    )

    async def fake_ask_json(*args, **kwargs):
        phase = kwargs.get("phase", "step")
        step = kwargs.get("step")
        await asyncio.sleep(0.005)
        _fake_call_log(kwargs.get("call_log"), phase, step)
        if phase == "verify":
            return {"verified": True, "reason": "ok"}
        if step == 1:
            return {
                "thought": "click tile", "memory": "",
                "action": "click", "element_id": "E0",
            }
        return {
            "thought": "done", "memory": "done",
            "action": "done", "text": "finished",
        }

    monkeypatch.setattr(agent, "_ask_json", fake_ask_json)

    async def run():
        agent._reset_bus_state()
        intent = agent.submit_intent("open calculator and add 2 and 3")
        return await agent.run_task(intent, provider="azure", sim=False)

    report = asyncio.run(run())
    assert report["status"] == "done", report["reason"]
    assert len(actions) == 1
    assert actions[0]["action"] == "launch" and actions[0]["text"] == "calc"


def test_run_task_repeated_no_effect_click_escalates_to_win_r(
    monkeypatch, tmp_path
):
    state, actions = _live_shape_stage1(monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "CUA_OBSERVER", False)
    monkeypatch.setattr(agent, "_foreground_window_title", lambda: "Desktop")
    monkeypatch.setattr(
        agent, "_ui_task_snapshot",
        lambda timeout=2.5: [{
            "id": "E0", "role": "button", "name": "Shortcut", "x": 50,
            "y": 50, "rect": [20, 20, 80, 80],
        }],
    )

    async def fake_ask_json(*args, **kwargs):
        phase = kwargs.get("phase", "step")
        step = kwargs.get("step")
        await asyncio.sleep(0.005)
        _fake_call_log(kwargs.get("call_log"), phase, step)
        if phase == "verify":
            return {"verified": True, "reason": "ok"}
        if step == 1:
            return {
                "thought": "click shortcut", "memory": "",
                "action": "click", "element_id": "E0",
            }
        if step == 2:
            return {
                "thought": "click shortcut again", "memory": "",
                "action": "click", "element_id": "E0",
            }
        return {
            "thought": "done", "memory": "done",
            "action": "done", "text": "finished",
        }

    monkeypatch.setattr(agent, "_ask_json", fake_ask_json)

    async def run():
        agent._reset_bus_state()
        intent = agent.submit_intent("open calculator and add 2 and 3")
        return await agent.run_task(intent, provider="azure", sim=False)

    report = asyncio.run(run())
    assert report["status"] == "done", report["reason"]
    assert len(actions) == 2
    assert actions[0]["action"] == "click"
    assert actions[1]["action"] == "launch" and actions[1]["text"] == "calc"


# --- Regressions found in the December 2026 trace audit ---------------------
def _corner_changed(base: int, value: int) -> bytes:
    """Change only the top-right corner (a clock, toast or video)."""
    buf = bytearray(_solid(base))
    for y in range(3):
        for x in range(cua.WATCH_W - 6, cua.WATCH_W):
            buf[y * cua.WATCH_W + x] = value
    return bytes(buf)


def _binding(obs, risk=cua.RiskClass.REVERSIBLE_LOCAL):
    return cua.PlanBinding(
        action_id="r1", generation=obs.plan_generation,
        snapshot_version=obs.version, snapshot_id=obs.snapshot_id, risk=risk,
        params={"action": "click", "x": 300, "y": 800},
        observed_at_ms=cua.now_ms(), fg_title="Calculator",
    )


def test_guard_ignores_background_motion_but_not_for_irreversible():
    for risk, accepted in (
        (cua.RiskClass.REVERSIBLE_LOCAL, True),
        (cua.RiskClass.IRREVERSIBLE_OUTBOUND, False),
    ):
        store = cua.StateStore()
        store.set_observer(True, alive=True)
        obs = _commit(store, _solid(10), at_ms=1000.0)
        moved = _corner_changed(10, 200)
        for i in range(1, 12):
            store.note_sample(moved, "Calculator", at_ms=1000.0 + 50 * i)
        assert store.current_version() > obs.version
        ex = cua.SingleWriterExecutor(
            store, cua.ReadinessCertifier(), fresh_thumb_fn=lambda: moved,
            fresh_fg_fn=lambda: "Calculator",
        )
        assert ex.dispatch(_binding(obs, risk)).accepted is accepted


def test_background_commits_do_not_evict_the_planned_observation():
    store = cua.StateStore(max_observations=3)
    store.set_observer(True, alive=True)
    obs = _commit(store, _solid(10), at_ms=1000.0)
    t = 1000.0
    for n in range(8):
        frame = _corner_changed(10, 200 if n % 2 else 100)
        for _ in range(5):
            t += 50.0
            store.note_sample(frame, "Calculator", at_ms=t)
    assert store.current_version() >= obs.version + 5
    assert store.get_observation(obs.version) is obs


def test_guard_rejects_target_that_moved_during_the_read():
    store = cua.StateStore()
    after = _target_changed(10, 90)
    obs = store.commit_observation(
        elements=[], jpeg=b"x", thumb=b"", dims=(1600, 1000),
        fg_title="Calculator", source="t", watch_thumb=after,
        watch_before=_solid(10), coherent=False,
    )
    ex = cua.SingleWriterExecutor(
        store, cua.ReadinessCertifier(), fresh_thumb_fn=lambda: after,
        fresh_fg_fn=lambda: "Calculator",
    )
    hit = replace(_binding(obs), params={"action": "click", "x": 500, "y": 500})
    assert ex.dispatch(hit).decision == "incoherent_observation"
    away = replace(_binding(obs), params={"action": "click", "x": 50, "y": 950})
    assert ex.dispatch(away).accepted


def test_event_filter_ignores_other_windows():
    rel = cua.DesktopObserver._event_relevant
    assert rel("foreground", 7, 0, 7, 1)
    assert rel("value_change", 5, -4, 1, 1)       # inside the foreground window
    assert rel("object_show", 9, 0, 9, 1)         # new top-level dialog
    assert not rel("name_change", 7, 0, 7, 1)     # background title/clock
    assert not rel("focus", 7, -4, 7, 1)


def test_gemini_schema_has_no_additional_properties():
    schema = agent._to_gemini_schema(agent._task_step_schema())
    assert "additionalProperties" not in json.dumps(schema)
    assert schema["properties"]["action"]["type"] == "STRING"


def test_shortcut_typed_as_text_becomes_a_key_press():
    norm = agent._normalize_task_command
    p, _ = norm({"action": "type", "text": "ctrl+a"}, [], "search ronaldo")
    assert p["action"] == "key" and p["text"] == "ctrl+a"
    p, _ = norm({"action": "type", "text": "ctrl+a"}, [], "type ctrl+a in Notepad")
    assert p["action"] == "type"
    p, _ = norm({"action": "type", "text": "2+3"}, [], "add numbers")
    assert p["action"] == "type"


def _run(monkeypatch, replies, text="regression task"):
    """Run the loop with scripted step replies; the last one repeats."""
    calls = {"step": 0}

    async def fake_ask_json(*args, **kwargs):
        await asyncio.sleep(0.001)
        _fake_call_log(kwargs.get("call_log"), kwargs.get("phase"), 1)
        if kwargs.get("phase") == "verify":
            return {"verified": True, "reason": "ok"}
        reply = replies[min(calls["step"], len(replies) - 1)]
        calls["step"] += 1
        return reply() if callable(reply) else dict(reply)

    monkeypatch.setattr(agent, "_ask_json", fake_ask_json)

    async def run():
        agent._reset_bus_state()
        intent = agent.submit_intent(text)
        return await agent.run_task(intent, provider="azure", sim=False)

    return asyncio.run(run()), calls


CLICK = {"thought": "", "memory": "", "action": "click", "x": 500, "y": 500}
DONE = {"thought": "", "memory": "", "action": "done", "text": "finished"}


def test_rejected_plans_do_not_use_the_step_budget(monkeypatch, tmp_path):
    state, actions = _live_shape_stage1(monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "CUA_OBSERVER", False)
    monkeypatch.setattr(agent, "TASK_MAX_STEPS", 2)
    level = {"v": 10}

    def disturbed():
        level["v"] = 90 if level["v"] == 10 else 10
        state["watch"] = _solid(level["v"])
        return dict(CLICK)

    report, _ = _run(monkeypatch, [disturbed] * 4 + [CLICK, DONE])
    assert report["status"] == "done", report["reason"]
    assert len(actions) == 1

    # The replan allowance is still bounded.
    monkeypatch.setattr(agent, "TASK_MAX_REPLANS", 3)
    report, calls = _run(monkeypatch, [disturbed])
    assert report["status"] == "max_steps" and calls["step"] == 3


def test_consecutive_waits_back_off(monkeypatch, tmp_path):
    _live_shape_stage1(monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "CUA_OBSERVER", False)
    monkeypatch.setattr(agent, "TASK_MAX_STEPS", 6)
    waited = []

    async def fake_wait(capture, seconds, intent_seq):
        waited.append(seconds)
        return seconds

    monkeypatch.setattr(agent, "_wait_locally", fake_wait)
    wait = {"thought": "", "memory": "", "action": "wait", "seconds": 5}
    report, _ = _run(monkeypatch, [wait, wait, wait, wait, DONE])
    assert report["status"] == "done", report["reason"]
    assert waited == [5, 10, 20, 30]


def test_retrying_a_rejected_click_is_not_rewritten_to_launch(
    monkeypatch, tmp_path
):
    state, actions = _live_shape_stage1(monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "CUA_OBSERVER", False)
    monkeypatch.setattr(agent, "_foreground_window_title", lambda: "Desktop")

    def disturbed():
        state["watch"] = _solid(90)
        return dict(CLICK)

    report, _ = _run(
        monkeypatch, [disturbed, CLICK, DONE], "open calculator"
    )
    assert report["status"] == "done", report["reason"]
    assert [a["action"] for a in actions] == ["click"]


def test_target_confirmation_catches_shifted_lookalike_controls():
    two = {"id": "E1", "role": "button", "name": "Two", "x": 243, "y": 695}
    one = {"id": "E1", "role": "button", "name": "One", "x": 243, "y": 695}
    click = {"action": "click", "element_id": "E1", "x": 243, "y": 695}
    same = _full(40)
    ok = agent._target_confirmed
    assert ok(click, [two], [dict(two, id="E9")], same, same)   # renumbered
    assert not ok(click, [two], [one], same, same)               # other control
    assert not ok(click, [two], [dict(two, x=368)], same, same)  # moved
    # Coordinate-only targets fall back to pixels around the point.
    at = agent.TASK_THUMB_W * 72 + 128
    buf = bytearray(same)
    buf[at:at + 6] = bytes([200]) * 6
    assert not ok({"action": "click", "x": 500, "y": 500}, [], [], same, bytes(buf))
    assert ok({"action": "click", "x": 50, "y": 50}, [], [], same, bytes(buf))


def test_run_loop_rejects_click_when_control_shifts(monkeypatch, tmp_path):
    _state, actions = _live_shape_stage1(monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "CUA_OBSERVER", False)
    stores = []
    orig = cua.StateStore

    class Capturing(orig):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            stores.append(self)

    monkeypatch.setattr(agent.cua, "StateStore", Capturing)
    name = {"v": "Two"}
    monkeypatch.setattr(agent, "_ui_task_snapshot", lambda timeout=2.5: [{
        "id": "E0", "role": "button", "name": name["v"], "x": 500, "y": 500,
        "rect": [400, 400, 600, 600],
    }])
    click = {"thought": "", "memory": "", "action": "click", "element_id": "E0"}

    def shifted():
        name["v"] = "One"   # same pixels, different control under the pointer
        stores[-1].note_ui_event("value_change", at_ms=cua.now_ms())
        return dict(click)

    report, _ = _run(monkeypatch, [shifted, DONE])
    assert report["status"] == "done", report["reason"]
    assert actions == []


def test_verification_runs_while_window_content_moves(monkeypatch, tmp_path):
    _live_shape_stage1(monkeypatch, tmp_path)
    monkeypatch.setattr(agent, "CUA_OBSERVER", False)
    stores = []
    orig = cua.StateStore

    class Capturing(orig):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            stores.append(self)

    monkeypatch.setattr(agent.cua, "StateStore", Capturing)

    def busy(timeout=2.5):
        stores[-1].note_ui_event("value_change", at_ms=cua.now_ms())
        return [{"id": "E0", "role": "button", "name": "Equals", "x": 500,
                 "y": 500, "rect": [400, 400, 600, 600]}]

    monkeypatch.setattr(agent, "_ui_task_snapshot", busy)
    report, _ = _run(monkeypatch, [DONE])
    assert report["status"] == "done", report["reason"]


def test_reasoning_none_is_sent_to_reasoning_models(monkeypatch):
    monkeypatch.setattr(agent, "AZURE_REASONING_EFFORT", "none")
    assert agent._reasoning_effort_for("gpt-6-luna") == "none"
    assert agent._reasoning_effort_for("gpt-4.1-mini") is None
    monkeypatch.setattr(agent, "AZURE_REASONING_EFFORT", "low")
    assert agent._reasoning_effort_for("gpt-6-luna") == "low"


def test_new_window_wait_skips_old_and_half_drawn_frames(monkeypatch):
    """The foreground title changes before the new window is painted."""
    agent._reset_bus_state()
    intent = agent.submit_intent("open app")
    t0 = time.monotonic()

    class Capture:
        def thumb(self):
            t = time.monotonic() - t0
            if t < 0.30:
                return _full(10)       # old window still showing
            return _full(60) if t < 0.50 else _full(120)   # splash, then app

    cap = Capture()
    asyncio.run(agent._wait_for_new_window(cap, _full(10), intent.seq))
    waited = time.monotonic() - t0
    assert 0.75 <= waited < 1.6
    assert cap.thumb() == _full(120)


def test_new_window_wait_gives_up_when_nothing_appears(monkeypatch):
    agent._reset_bus_state()
    intent = agent.submit_intent("open app")
    monkeypatch.setattr(agent, "TASK_WINDOW_APPEAR", 0.2)

    class Capture:
        def thumb(self):
            return _full(10)

    ms = asyncio.run(
        agent._wait_for_new_window(Capture(), _full(10), intent.seq)
    )
    assert 150 <= ms < 800


@pytest.mark.parametrize("opens_window", [True, False])
def test_run_loop_waits_only_when_a_click_opens_a_window(
    monkeypatch, tmp_path, opens_window
):
    _live_shape_stage1(monkeypatch, tmp_path)
    hwnd = {"v": 1}
    waits = []
    monkeypatch.setattr(agent, "_foreground_hwnd", lambda: hwnd["v"])

    def perform(params, size, dry=False):
        if opens_window:
            hwnd["v"] = 2
        return "clicked"

    async def fake_wait(capture, before_thumb, intent_seq):
        waits.append(1)
        return 0.0

    monkeypatch.setattr(agent, "_perform_action", perform)
    monkeypatch.setattr(agent, "_wait_for_new_window", fake_wait)
    click = {"thought": "", "memory": "", "action": "click", "element_id": "E0"}
    report, _ = _run(monkeypatch, [click, DONE])
    assert report["status"] == "done", report["reason"]
    assert len(waits) == (1 if opens_window else 0)


@pytest.mark.parametrize("text_lost", [False, True])
def test_launch_retries_when_run_box_loses_the_text(monkeypatch, text_lost):
    import sys as _sys
    import types

    box = {"open": False, "text": "", "drop": text_lost}
    typed = []

    def hotkey(*keys):
        if keys == ("win", "r"):
            box["open"] = True

    def press(key):
        if key == "enter" and box["text"]:
            box["open"] = False

    def type_text(text):
        typed.append(text)
        if box["drop"]:
            box["drop"] = False   # first attempt is swallowed
        else:
            box["text"] = text

    monkeypatch.setitem(
        _sys.modules, "pyautogui",
        types.SimpleNamespace(hotkey=hotkey, press=press),
    )
    monkeypatch.setattr(agent, "_type_text_into_focus", type_text)
    monkeypatch.setattr(
        agent, "_foreground_window_title",
        lambda: "Run" if box["open"] else "Calculator",
    )
    agent._perform_action({"action": "launch", "text": "calc"}, (1600, 1000))
    assert box["open"] is False
    assert typed == ["calc"] * (2 if text_lost else 1)
