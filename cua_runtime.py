"""Stage 1 CUA runtime: versioned state, readiness certificates, observer, executor.

Local-only. No cloud calls and no image persistence in state/transition records.
"""

from __future__ import annotations

import ctypes
import os
import re
import sys
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Optional

try:
    import numpy as _np
except Exception:  # pragma: no cover - requirements include numpy on live hosts
    _np = None


WATCH_W, WATCH_H = 64, 36
FULL_THUMB_W, FULL_THUMB_H = 256, 144


def now_ms() -> float:
    return time.monotonic() * 1000.0


class Readiness(str, Enum):
    READY = "READY"
    UNSTABLE = "UNSTABLE"
    UNKNOWN = "UNKNOWN"


class RiskClass(str, Enum):
    OBSERVE = "observe"
    REVERSIBLE_LOCAL = "reversible_local"
    IRREVERSIBLE_OUTBOUND = "irreversible_outbound"


def _abs_diff_bytes(a: bytes, b: bytes) -> tuple[float, int]:
    """Return (mean abs diff, pixels changed by >= 12) for equal watch thumbs."""
    if not a or not b or len(a) != len(b):
        return 255.0, len(a or b)
    if _np is not None:
        x = _np.frombuffer(a, dtype=_np.uint8).astype(_np.int16)
        y = _np.frombuffer(b, dtype=_np.uint8).astype(_np.int16)
        d = _np.abs(x - y)
        return float(d.mean()), int((d >= 12).sum())
    total = 0
    changed = 0
    for x, y in zip(a, b):
        v = abs(x - y)
        total += v
        if v >= 12:
            changed += 1
    return total / len(a), changed


def watch_global_diff(a: bytes, b: bytes) -> float:
    return _abs_diff_bytes(a, b)[0]


def watch_region_diff(
    a: bytes, b: bytes, nx: float, ny: float, pad: int = 3,
    width: int = WATCH_W, height: int = WATCH_H,
) -> float:
    """Mean abs diff in a small watch-thumbnail window around normalized (nx, ny)."""
    if not a or not b or len(a) != width * height or len(b) != width * height:
        return 255.0
    col = max(0, min(width - 1, int(float(nx) / 1000.0 * width)))
    row = max(0, min(height - 1, int(float(ny) / 1000.0 * height)))
    x0, x1 = max(0, col - pad), min(width, col + pad + 1)
    y0, y1 = max(0, row - pad), min(height, row + pad + 1)
    if _np is not None:
        x = _np.frombuffer(a, dtype=_np.uint8).reshape(height, width)
        y = _np.frombuffer(b, dtype=_np.uint8).reshape(height, width)
        return float(_np.abs(
            x[y0:y1, x0:x1].astype(_np.int16)
            - y[y0:y1, x0:x1].astype(_np.int16)
        ).mean())
    total = 0
    n = 0
    for yy in range(y0, y1):
        base = yy * width
        for xx in range(x0, x1):
            total += abs(a[base + xx] - b[base + xx])
            n += 1
    return total / max(1, n)


def watch_thumb_from_full(
    full_thumb: bytes, width: int = WATCH_W, height: int = WATCH_H,
    full_w: int = FULL_THUMB_W, full_h: int = FULL_THUMB_H,
) -> bytes:
    """Downsample a 256x144 grayscale task thumb to the 64x36 watch grid."""
    if not full_thumb or len(full_thumb) != full_w * full_h:
        return b""
    if _np is not None:
        arr = _np.frombuffer(full_thumb, dtype=_np.uint8).reshape(full_h, full_w)
        fy, fx = full_h // height, full_w // width
        if fy * height == full_h and fx * width == full_w:
            small = arr.reshape(height, fy, width, fx).mean(axis=(1, 3))
            return _np.rint(small).astype(_np.uint8).tobytes()
        # generic nearest fallback
        ys = (_np.arange(height) * full_h // height)
        xs = (_np.arange(width) * full_w // width)
        return arr[ys][:, xs].astype(_np.uint8).tobytes()
    out = bytearray(width * height)
    for yy in range(height):
        sy = min(full_h - 1, int(yy * full_h / height))
        for xx in range(width):
            sx = min(full_w - 1, int(xx * full_w / width))
            total = 0
            n = 0
            for dy in range(max(1, full_h // height)):
                for dx in range(max(1, full_w // width)):
                    total += full_thumb[(sy + dy) * full_w + (sx + dx)]
                    n += 1
            out[yy * width + xx] = total // max(1, n)
    return bytes(out)


@dataclass(frozen=True)
class Observation:
    version: int
    sample_seq: int
    source: str
    at_ms: float
    elements: tuple[dict[str, Any], ...]
    jpeg: Optional[bytes]
    thumb: bytes
    watch_thumb: bytes
    dims: Optional[tuple[int, int]]
    fg_title: str
    coherent: bool = True
    complete: bool = True
    transition: Optional[dict[str, Any]] = None
    plan_generation: int = 0
    # Fingerprint from just before the UIA/screenshot read. Comparing it with
    # `watch_thumb` shows whether a given target moved during the read.
    watch_before: bytes = b""
    # The same window stayed in front for the whole read, even if its content
    # moved. `coherent` is stricter: nothing at all changed.
    window_stable: bool = True

    @property
    def snapshot_id(self) -> str:
        return f"v{self.version}:s{self.sample_seq}"


@dataclass(frozen=True)
class StateNotice:
    generation: int
    version: int
    sample_seq: int
    at_ms: float
    kind: str


class LatestStateInbox:
    """Capacity-1 latest-only inbox. Old pending state is dropped, never queued."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._slot: Optional[tuple[int, Any]] = None
        self._gen = 0
        self.submitted = 0
        self.dropped = 0

    def put(self, payload: Any) -> int:
        with self._lock:
            self._gen += 1
            if self._slot is not None:
                self.dropped += 1
            self._slot = (self._gen, payload)
            self.submitted += 1
            return self._gen

    def take_latest(self) -> Optional[tuple[int, Any]]:
        with self._lock:
            slot = self._slot
            self._slot = None
            return slot

    def peek(self) -> Optional[tuple[int, Any]]:
        with self._lock:
            return self._slot

    def generation(self) -> int:
        with self._lock:
            return self._gen

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "submitted": self.submitted,
                "dropped": self.dropped,
                "pending": 1 if self._slot is not None else 0,
                "generation": self._gen,
            }


WINDOW_EVENTS = frozenset({
    "foreground", "menu_start", "menu_end", "minimize_start", "minimize_end",
})


class StateStore:
    """Monotonic coherent observation store with bounded history.

    `version` increments on committed observations and settled background
    transitions, never on every raw sampled frame. Live motion is tracked in
    transition state and exposed to the readiness certifier.
    """

    def __init__(self, max_observations: int = 8, max_transitions: int = 64):
        self._lock = threading.RLock()
        self._max_observations = max(1, int(max_observations))
        self._max_transitions = max(1, int(max_transitions))
        self._transitions: deque[dict[str, Any]] = deque(
            maxlen=self._max_transitions
        )
        self._inbox = LatestStateInbox()
        self._observations: "OrderedDict[int, Observation]" = OrderedDict()
        self._latest: Optional[Observation] = None
        self._version = 0
        self._sample_seq = 0
        self._transition_seq = 0
        self._event_seq = 0
        self._semantic_event_seq = 0
        self._window_event_seq = 0
        self._plan_generation = 0
        self._sample_semantic_seq = 0
        self._fg_seq = 0
        self._observer_enabled = False
        self._observer_alive = False
        self._observer_started_ms: Optional[float] = None
        self._observer_errors = 0
        self._observer_error_last = ""
        self._last_sample_ms: Optional[float] = None
        self._sample_wall_ms_total = 0.0
        self._sample_wall_ms_max = 0.0
        self._sample_count = 0
        self._sample_seq_at_commit = 0
        self._stable_samples = 0
        self._dirty = False
        self._event_dirty = False
        self._burst_started_ms: Optional[float] = None
        self._last_change_ms: Optional[float] = None
        self._last_event_ms: Optional[float] = None
        self._last_observer_thumb: Optional[bytes] = None
        self._last_observer_fg: Optional[str] = None
        self._live_thumb: Optional[bytes] = None
        self._live_fg = ""
        self._burst_frames = 0
        self._burst_changed_pixels = 0
        self._burst_max_diff = 0.0
        self._burst_sum_diff = 0.0
        self._burst_events = 0
        self._burst_kinds: dict[str, int] = {}
        self._burst_fg_before = ""
        self._pending_action: Optional[dict[str, Any]] = None
        self._background_commits = 0
        self._full_commits = 0
        self._mixed_commits = 0
        self._event_kinds: dict[str, int] = {}
        self._dispatch_seq = 0
        self._suppress_commits_until = 0.0

    # ---- observer/lifecycle -------------------------------------------------
    def set_observer(self, enabled: bool, alive: Optional[bool] = None) -> None:
        with self._lock:
            self._observer_enabled = bool(enabled)
            if alive is not None:
                self._observer_alive = bool(alive)
            if enabled and self._observer_started_ms is None:
                self._observer_started_ms = now_ms()

    def set_observer_alive(self, alive: bool) -> None:
        with self._lock:
            self._observer_alive = bool(alive)

    def note_observer_error(self, error: str) -> None:
        with self._lock:
            self._observer_errors += 1
            self._observer_error_last = str(error)[:200]

    # ---- events -------------------------------------------------------------
    def note_ui_event(
        self, kind: str, at_ms: Optional[float] = None, semantic: bool = True
    ) -> None:
        at = now_ms() if at_ms is None else float(at_ms)
        with self._lock:
            self._event_seq += 1
            self._last_event_ms = at
            if not semantic:
                return
            self._semantic_event_seq += 1
            if kind in WINDOW_EVENTS:
                self._window_event_seq += 1
            self._plan_generation += 1
            self._event_dirty = True
            self._dirty = True
            self._stable_samples = 0
            self._last_change_ms = at
            if self._burst_started_ms is None:
                self._burst_started_ms = at
            self._burst_events += 1
            key = str(kind or "event")[:40]
            if len(self._burst_kinds) < 16 or key in self._burst_kinds:
                self._burst_kinds[key] = self._burst_kinds.get(key, 0) + 1
            if len(self._event_kinds) < 32 or key in self._event_kinds:
                self._event_kinds[key] = self._event_kinds.get(key, 0) + 1
            if self._pending_action is not None:
                pa = self._pending_action
                if not pa.get("effect_seen"):
                    pa["effect_seen"] = True
                    pa["first_effect_ms"] = at
                pa["last_effect_ms"] = at
        self._inbox.put(StateNotice(
            self._inbox.generation() + 1, self._version, self._sample_seq,
            at, f"event:{kind}",
        ))

    # ---- persistence/commit ------------------------------------------------
    def _trim_observations_locked(self) -> None:
        """Evict background commits first: a plan is bound to a full observation."""
        while len(self._observations) > self._max_observations:
            victim = next(
                (v for v, o in self._observations.items() if not o.complete), None
            )
            if victim is None or victim == self._version:
                victim = next(iter(self._observations))
            del self._observations[victim]

    def _make_transition_locked(
        self, from_version: int, to_version: int, at_ms: float,
        source: str, transition: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        rec: dict[str, Any] = {
            "from_version": from_version,
            "to_version": to_version,
            "at_ms": round(at_ms, 1),
            "source": source,
            "frames": self._burst_frames,
            "changed_pixels_max": self._burst_changed_pixels,
            "max_diff": round(self._burst_max_diff, 3),
            "mean_diff": round(
                self._burst_sum_diff / max(1, self._burst_frames), 3
            ),
            "events": self._burst_events,
            "event_kinds": dict(self._burst_kinds),
            "fg_before": self._burst_fg_before,
            "fg_after": self._live_fg,
        }
        if transition:
            rec.update(transition)
        self._transitions.append(rec)
        return rec

    def _reset_burst_locked(self) -> None:
        self._burst_frames = 0
        self._burst_changed_pixels = 0
        self._burst_max_diff = 0.0
        self._burst_sum_diff = 0.0
        self._burst_events = 0
        self._burst_kinds = {}
        self._burst_fg_before = self._live_fg
        self._burst_started_ms = None
        self._dirty = False
        self._event_dirty = False

    def _commit_background_locked(
        self, at_ms: float, quiet_ms: float
    ) -> Observation:
        from_v = self._version
        self._version += 1
        # Advance plan_generation for a background commit only when there is no
        # pending action, or when the pending action has a visible effect (so
        # the commit records the action effect). This prevents observer-driven
        # churn from invalidating planner generations while still recording
        # legitimate action effects.
        if self._pending_action is None or bool(self._pending_action.get("effect_seen")):
            self._plan_generation += 1
        watch = self._last_observer_thumb or self._live_thumb or b""
        rec = self._make_transition_locked(
            from_v, self._version, at_ms, "observer_settled",
            {
                "kind": "background_settle",
                "quiet_ms": round(quiet_ms, 1),
                "background": True,
            },
        )
        obs = Observation(
            version=self._version,
            sample_seq=self._sample_seq,
            source="observer_settled",
            at_ms=at_ms,
            elements=(),
            jpeg=None,
            thumb=b"",
            watch_thumb=watch,
            dims=None,
            fg_title=self._live_fg,
            coherent=True,
            complete=False,
            transition=rec,
            plan_generation=self._plan_generation,
        )
        self._latest = obs
        self._observations[self._version] = obs
        self._trim_observations_locked()
        self._background_commits += 1
        self._stable_samples = 999
        self._last_change_ms = None
        self._reset_burst_locked()
        self._sample_semantic_seq = self._semantic_event_seq
        self._sample_seq_at_commit = self._sample_seq
        self._inbox.put(StateNotice(
            self._inbox.generation() + 1, self._version, self._sample_seq,
            at_ms, "commit:background",
        ))
        return obs

    def note_sample(
        self,
        watch_thumb: bytes,
        fg_title: str,
        at_ms: Optional[float] = None,
        *,
        capture_ms: float = 0.0,
        commit_quiet_ms: float = 120.0,
        event_grace_ms: float = 25.0,
        change_diff: float = 0.25,
        change_min_diff: float = 0.06,
        change_pixels: int = 6,
    ) -> dict[str, Any]:
        at = now_ms() if at_ms is None else float(at_ms)
        with self._lock:
            self._sample_seq += 1
            self._sample_count += 1
            self._last_sample_ms = at
            self._sample_wall_ms_total += max(0.0, float(capture_ms))
            self._sample_wall_ms_max = max(
                self._sample_wall_ms_max, max(0.0, float(capture_ms))
            )
            fg_now = str(fg_title or "")
            fg_changed = False
            visual_diff = 0.0
            pixels = 0
            new_events = self._semantic_event_seq > self._sample_semantic_seq
            prev = self._last_observer_thumb
            prev_fg = self._last_observer_fg
            changed = False
            if prev is None:
                # Seed the observer baseline without inventing a version bump.
                self._last_observer_thumb = watch_thumb
                self._last_observer_fg = fg_now
                self._live_thumb = watch_thumb
                self._live_fg = fg_now
                self._burst_fg_before = fg_now
                self._sample_semantic_seq = self._semantic_event_seq
                if not self._dirty:
                    self._stable_samples = min(1000, self._stable_samples + 1)
                if self._event_dirty or new_events:
                    changed = True
                    self._dirty = True
                    if self._burst_started_ms is None:
                        self._burst_started_ms = at
                    self._last_change_ms = at
                    if self._pending_action is not None:
                        pa = self._pending_action
                        if not pa.get("effect_seen"):
                            pa["effect_seen"] = True
                            pa["first_effect_ms"] = at
                        pa["last_effect_ms"] = at
            else:
                visual_diff, pixels = _abs_diff_bytes(prev, watch_thumb)
                fg_changed = bool(
                    (fg_now or prev_fg) and fg_now != (prev_fg or "")
                )
                visual_change = bool(
                    visual_diff >= change_diff
                    or (pixels >= change_pixels and visual_diff >= change_min_diff)
                )
                changed = bool(visual_change or fg_changed or new_events)
                self._live_thumb = watch_thumb
                self._live_fg = fg_now
                self._sample_semantic_seq = self._semantic_event_seq
                if changed:
                    self._last_observer_thumb = watch_thumb
                    self._last_observer_fg = fg_now
                    self._last_change_ms = at
                    self._stable_samples = 0
                    self._dirty = True
                    self._transition_seq += 1
                    if fg_changed:
                        self._fg_seq += 1
                    if self._burst_started_ms is None:
                        self._burst_started_ms = at
                        self._burst_fg_before = prev_fg or ""
                    self._burst_frames += 1
                    self._burst_changed_pixels = max(
                        self._burst_changed_pixels, pixels
                    )
                    self._burst_max_diff = max(
                        self._burst_max_diff, visual_diff
                    )
                    self._burst_sum_diff += visual_diff
                    if self._pending_action is not None:
                        pa = self._pending_action
                        if not pa.get("effect_seen"):
                            pa["effect_seen"] = True
                            pa["first_effect_ms"] = at
                        pa["last_effect_ms"] = at
                else:
                    self._stable_samples = min(1000, self._stable_samples + 1)
            self._inbox.put(StateNotice(
                self._inbox.generation() + 1, self._version, self._sample_seq,
                at, "sample:changed" if changed else "sample:stable",
            ))
            background_version = None
            if self._dirty and self._observer_enabled:
                last_activity = max(
                    self._last_change_ms or -1e18,
                    self._last_event_ms or -1e18,
                )
                last_event = self._last_event_ms or -1e18
                if (
                    self._burst_started_ms is not None
                    and at - last_activity >= commit_quiet_ms
                    and at - last_event >= event_grace_ms
                    and self._stable_samples >= 2
                    and at >= getattr(self, "_suppress_commits_until", 0.0)
                ):
                    # Defer background commits that would advance plan_generation
                    # while an action is pending. Frequent observer-driven commits
                    # during a task's decision/dispatch window can cause the
                    # planner's captured generation to become stale and lead to
                    # repeated rejections. When a pending action exists, record
                    # the transition but do not perform a full background commit
                    # that bumps the plan_generation.
                    pa = self._pending_action
                    # Commit if no pending action, or if a pending action's effect
                    # has been observed (we should record the effect as a full
                    # background commit). Otherwise defer to avoid spuriously
                    # advancing plan_generation while dispatch decisions are in
                    # flight.
                    if pa is None or bool(pa.get("effect_seen")):
                        obs = self._commit_background_locked(
                            at, at - last_activity
                        )
                        background_version = obs.version
                    else:
                        background_version = None
            return {
                "changed": changed,
                "diff": round(visual_diff, 3),
                "changed_pixels": pixels,
                "fg_changed": fg_changed,
                "new_events": new_events,
                "background_version": background_version,
                "version": self._version,
            }

    def commit_observation(
        self,
        *,
        elements: list[dict] | tuple[dict, ...] | None,
        jpeg: Optional[bytes],
        thumb: bytes,
        dims: Optional[tuple[int, int]],
        fg_title: str,
        source: str,
        watch_thumb: Optional[bytes] = None,
        coherent: bool = True,
        at_ms: Optional[float] = None,
        watch_before: bytes = b"",
        window_stable: bool = True,
    ) -> Observation:
        at = now_ms() if at_ms is None else float(at_ms)
        with self._lock:
            from_v = self._version
            self._version += 1
            self._plan_generation += 1
            watch = watch_thumb or watch_thumb_from_full(thumb or b"")
            elements_t = tuple(dict(e) for e in (elements or ()))
            trans = None
            if from_v > 0:
                trans = self._make_transition_locked(
                    from_v, self._version, at, source,
                    {
                        "kind": "full_commit",
                        "coherent": bool(coherent),
                        "background": False,
                    },
                )
            obs = Observation(
                version=self._version,
                sample_seq=self._sample_seq,
                source=str(source),
                at_ms=at,
                elements=elements_t,
                jpeg=jpeg,
                thumb=thumb or b"",
                watch_thumb=watch,
                dims=dims,
                fg_title=str(fg_title or ""),
                coherent=bool(coherent),
                complete=bool(jpeg is not None and dims is not None),
                transition=trans,
                plan_generation=self._plan_generation,
                watch_before=watch_before or b"",
                window_stable=bool(window_stable),
            )
            self._latest = obs
            self._observations[self._version] = obs
            self._trim_observations_locked()
            self._full_commits += 1
            if not coherent:
                self._mixed_commits += 1
            self._pending_action = None
            self._live_thumb = watch
            self._live_fg = obs.fg_title
            self._last_observer_thumb = watch
            self._last_observer_fg = obs.fg_title
            self._sample_seq_at_commit = self._sample_seq
            self._last_sample_ms = at
            self._stable_samples = 999
            self._sample_semantic_seq = self._semantic_event_seq
            self._last_change_ms = None
            self._last_event_ms = None
            self._reset_burst_locked()
            self._inbox.put(StateNotice(
                self._inbox.generation() + 1, self._version, self._sample_seq,
                at, f"commit:{source}",
            ))
            return obs

    # ---- observation coherence / reads -------------------------------------
    def observation_token(self) -> dict[str, Any]:
        with self._lock:
            return {
                "version": self._version,
                "semantic_event_seq": self._semantic_event_seq,
                "fg_seq": self._fg_seq,
                "window_event_seq": self._window_event_seq,
                "transition_seq": self._transition_seq,
                "sample_seq": self._sample_seq,
            }

    def token_consistent(self, token: Optional[dict[str, Any]]) -> bool:
        if not token:
            return True
        with self._lock:
            return (
                int(token.get("version", -1)) == self._version
                and int(token.get("semantic_event_seq", -1))
                == self._semantic_event_seq
                and int(token.get("fg_seq", -1)) == self._fg_seq
            )

    def window_stable_since(self, token: Optional[dict[str, Any]]) -> bool:
        """True if no foreground, menu or minimize change happened."""
        if not token:
            return True
        with self._lock:
            return (
                int(token.get("fg_seq", -1)) == self._fg_seq
                and int(token.get("window_event_seq", -1))
                == self._window_event_seq
            )

    def drifted_since(self, version: int, generation: int) -> bool:
        """True if anything on screen changed since that observation."""
        with self._lock:
            obs = self._observations.get(int(version))
            return bool(
                obs is None or not obs.coherent or self._dirty
                or self._version != int(version)
                or self._plan_generation != int(generation)
            )

    def current_version(self) -> int:
        with self._lock:
            return self._version

    def plan_generation(self) -> int:
        """Semantic state generation: bumps on commits and UI events only."""
        with self._lock:
            return self._plan_generation

    def latest_observation(self) -> Optional[Observation]:
        with self._lock:
            return self._latest

    def get_observation(self, version: int) -> Optional[Observation]:
        with self._lock:
            return self._observations.get(int(version))

    def current_watch_thumb(self) -> Optional[bytes]:
        with self._lock:
            if (
                self._sample_seq > self._sample_seq_at_commit
                and self._live_thumb
            ):
                return self._live_thumb
            if self._latest is not None and self._latest.watch_thumb:
                return self._latest.watch_thumb
            return self._live_thumb

    def current_fg_title(self) -> str:
        with self._lock:
            if self._sample_seq > self._sample_seq_at_commit:
                return self._live_fg
            return self._latest.fg_title if self._latest else self._live_fg

    def recent_transitions(self, limit: int = 32) -> list[dict[str, Any]]:
        with self._lock:
            if limit <= 0:
                return []
            return [dict(r) for r in list(self._transitions)[-limit:]]

    def inbox_stats(self) -> dict[str, int]:
        return self._inbox.stats()

    def take_latest_notice(self) -> Optional[tuple[int, StateNotice]]:
        latest = self._inbox.take_latest()
        if latest is None:
            return None
        return latest[0], latest[1]

    # ---- single-writer action lifecycle ------------------------------------
    def mark_action_dispatched(
        self, action_id: str, risk: str, at_ms: Optional[float] = None,
        base_version: Optional[int] = None,
    ) -> None:
        at = now_ms() if at_ms is None else float(at_ms)
        with self._lock:
            self._dispatch_seq += 1
            self._pending_action = {
                "action_id": str(action_id),
                "risk": str(risk),
                "dispatched_at_ms": at,
                "base_version": int(
                    self._version if base_version is None else base_version
                ),
                "effect_seen": False,
                "first_effect_ms": None,
                "last_effect_ms": None,
            }
            if self._observer_enabled:
                self._stable_samples = 0
            self._last_change_ms = at
            # Suppress observer-driven background commits for a short window
            # after dispatch to avoid generation bumps during the planner's
            # decision/dispatch window.
            # Short suppress window to avoid immediate generation bumps while
            # the action is being dispatched; keep small so tests/real effects
            # that settle within a few hundred ms still commit.
            try:
                self._suppress_commits_until = at + 80.0
            except Exception:
                self._suppress_commits_until = at

    def clear_action(self, action_id: Optional[str] = None) -> None:
        with self._lock:
            if self._pending_action is None:
                return
            if action_id is None or self._pending_action.get("action_id") == action_id:
                self._pending_action = None

    def pending_action(self) -> Optional[dict[str, Any]]:
        with self._lock:
            return dict(self._pending_action) if self._pending_action else None

    # ---- readiness snapshot ------------------------------------------------
    def snapshot_stats(self, at_ms: Optional[float] = None) -> dict[str, Any]:
        at = now_ms() if at_ms is None else float(at_ms)
        with self._lock:
            latest = self._latest
            last_sample = self._last_sample_ms
            return {
                "at_ms": at,
                "version": self._version,
                "plan_generation": self._plan_generation,
                "has_observation": latest is not None,
                "latest": latest,
                "latest_at_ms": latest.at_ms if latest else None,
                "latest_complete": bool(latest.complete) if latest else False,
                "latest_coherent": bool(latest.coherent) if latest else False,
                "latest_source": latest.source if latest else None,
                "observer_enabled": self._observer_enabled,
                "observer_alive": self._observer_alive,
                "observer_started_ms": self._observer_started_ms,
                "observer_errors": self._observer_errors,
                "observer_error_last": self._observer_error_last,
                "last_sample_ms": last_sample,
                "sample_age_ms": (
                    None if last_sample is None else max(0.0, at - last_sample)
                ),
                "sample_count": self._sample_count,
                "sample_seq": self._sample_seq,
                "stable_samples": self._stable_samples,
                "dirty": self._dirty,
                "burst_started_ms": self._burst_started_ms,
                "burst_age_ms": (
                    None if self._burst_started_ms is None
                    else max(0.0, at - self._burst_started_ms)
                ),
                "last_change_ms": self._last_change_ms,
                "last_event_ms": self._last_event_ms,
                "pending_events": max(
                    0, self._semantic_event_seq - self._sample_semantic_seq
                ),
                "pending_action": (
                    dict(self._pending_action) if self._pending_action else None
                ),
                "sample_wall_ms_total": round(self._sample_wall_ms_total, 1),
                "sample_wall_ms_max": round(self._sample_wall_ms_max, 1),
                "background_commits": self._background_commits,
                "full_commits": self._full_commits,
                "mixed_commits": self._mixed_commits,
                "error_last": latest is None,
                "event_kinds": dict(self._event_kinds),
            }

    def summary(self, at_ms: Optional[float] = None) -> dict[str, Any]:
        s = self.snapshot_stats(at_ms)
        latest = s.pop("latest", None)
        s["latest"] = None if latest is None else {
            "version": latest.version,
            "source": latest.source,
            "complete": latest.complete,
            "coherent": latest.coherent,
            "snapshot_id": latest.snapshot_id,
        }
        s["transitions_recorded"] = len(self._transitions)
        s["observations_retained"] = len(self._observations)
        s["max_transitions"] = self._max_transitions
        s["max_observations"] = self._max_observations
        s["inbox"] = self._inbox.stats()
        return s


@dataclass(frozen=True)
class ReadinessPolicy:
    ready_quiet_ms: float = 120.0
    ready_stable_samples: int = 2
    no_change_grace_ms: float = 240.0
    event_grace_ms: float = 25.0
    unknown_after_ms: float = 450.0
    observation_max_age_ms: float = 900.0
    irreversible_quiet_ms: float = 220.0
    irreversible_stable_samples: int = 3
    commit_quiet_ms: float = 120.0


@dataclass(frozen=True)
class ReadinessCertificate:
    status: Readiness
    version: int
    risk: RiskClass
    at_ms: float
    reason: str
    quiet_needed_ms: float
    stable_samples: int
    pending_events: int
    observer_alive: bool
    sample_age_ms: Optional[float]
    effect_seen: Optional[bool]
    dirty: bool
    details: dict[str, Any]


class ReadinessCertifier:
    """Classifies state as READY / UNSTABLE / UNKNOWN from store evidence."""

    def __init__(self, policy: Optional[ReadinessPolicy] = None):
        self.policy = policy or ReadinessPolicy()
        self._lock = threading.Lock()
        self._status_counts: dict[str, int] = {}
        self._reason_counts: dict[str, int] = {}

    def _cert(
        self, status: Readiness, reason: str, stats: dict[str, Any],
        risk: RiskClass, needed_quiet: float, needed_samples: int,
    ) -> ReadinessCertificate:
        with self._lock:
            self._status_counts[status.value] = (
                self._status_counts.get(status.value, 0) + 1
            )
            self._reason_counts[reason] = self._reason_counts.get(reason, 0) + 1
        pa = stats.get("pending_action")
        return ReadinessCertificate(
            status=status,
            version=int(stats.get("version", 0)),
            risk=risk,
            at_ms=float(stats.get("at_ms", now_ms())),
            reason=reason,
            quiet_needed_ms=needed_quiet,
            stable_samples=int(stats.get("stable_samples", 0)),
            pending_events=int(stats.get("pending_events", 0)),
            observer_alive=bool(stats.get("observer_alive")),
            sample_age_ms=stats.get("sample_age_ms"),
            effect_seen=(bool(pa.get("effect_seen")) if pa else None),
            dirty=bool(stats.get("dirty")),
            details={
                "needed_samples": needed_samples,
                "burst_age_ms": stats.get("burst_age_ms"),
                "last_change_ms": stats.get("last_change_ms"),
                "last_event_ms": stats.get("last_event_ms"),
                "pending_action": pa,
                "observer_enabled": stats.get("observer_enabled"),
            },
        )

    def certify(
        self, store: StateStore, at_ms: Optional[float] = None,
        risk: Optional[RiskClass] = None,
    ) -> ReadinessCertificate:
        risk = risk or RiskClass.REVERSIBLE_LOCAL
        p = self.policy
        irreducible = risk == RiskClass.IRREVERSIBLE_OUTBOUND
        needed_quiet = p.irreversible_quiet_ms if irreducible else p.ready_quiet_ms
        needed_samples = (
            p.irreversible_stable_samples if irreducible
            else p.ready_stable_samples
        )
        stats = store.snapshot_stats(at_ms)
        at = float(stats["at_ms"])
        if not stats["has_observation"]:
            return self._cert(
                Readiness.UNKNOWN, "no_observation", stats, risk,
                needed_quiet, needed_samples,
            )
        if stats["observer_enabled"]:
            sample_age = stats.get("sample_age_ms")
            if sample_age is None:
                return self._cert(
                    Readiness.UNKNOWN, "no_observer_samples", stats, risk,
                    needed_quiet, needed_samples,
                )
            if sample_age > p.observation_max_age_ms:
                return self._cert(
                    Readiness.UNKNOWN, "observer_stale", stats, risk,
                    needed_quiet, needed_samples,
                )
            if not stats.get("observer_alive"):
                return self._cert(
                    Readiness.UNKNOWN, "observer_dead", stats, risk,
                    needed_quiet, needed_samples,
                )
        pa = stats.get("pending_action")
        if pa:
            dispatched = float(pa.get("dispatched_at_ms") or at)
            elapsed = max(0.0, at - dispatched)
            stable = int(stats.get("stable_samples", 0))
            pending_events = int(stats.get("pending_events", 0))
            dirty = bool(stats.get("dirty"))
            if pa.get("effect_seen"):
                last_effect = max(
                    float(pa.get("last_effect_ms") or 0.0),
                    float(stats.get("last_event_ms") or 0.0),
                    float(stats.get("last_change_ms") or 0.0),
                )
                quiet = max(0.0, at - last_effect) if last_effect else 0.0
                if pending_events > 0:
                    if elapsed >= p.unknown_after_ms:
                        return self._cert(
                            Readiness.UNKNOWN, "effect_events_unsettled",
                            stats, risk, needed_quiet, needed_samples,
                        )
                    return self._cert(
                        Readiness.UNSTABLE, "effect_events_pending",
                        stats, risk, needed_quiet, needed_samples,
                    )
                if dirty or quiet < needed_quiet or stable < needed_samples:
                    if elapsed >= p.unknown_after_ms:
                        return self._cert(
                            Readiness.UNKNOWN, "effect_unsettled",
                            stats, risk, needed_quiet, needed_samples,
                        )
                    return self._cert(
                        Readiness.UNSTABLE, "effect_settling",
                        stats, risk, needed_quiet, needed_samples,
                    )
                return self._cert(
                    Readiness.READY, "action_effect_settled", stats, risk,
                    needed_quiet, needed_samples,
                )
            if pending_events > 0 or dirty:
                if elapsed >= p.unknown_after_ms:
                    return self._cert(
                        Readiness.UNKNOWN, "effect_motion_unsettled",
                        stats, risk, needed_quiet, needed_samples,
                    )
                return self._cert(
                    Readiness.UNSTABLE, "awaiting_effect", stats, risk,
                    needed_quiet, needed_samples,
                )
            if elapsed >= p.no_change_grace_ms and stable >= needed_samples:
                return self._cert(
                    Readiness.READY, "no_visible_effect_stable", stats, risk,
                    needed_quiet, needed_samples,
                )
            if elapsed >= max(p.unknown_after_ms, p.no_change_grace_ms):
                return self._cert(
                    Readiness.UNKNOWN, "effect_unknown", stats, risk,
                    needed_quiet, needed_samples,
                )
            return self._cert(
                Readiness.UNSTABLE, "awaiting_effect_or_grace", stats, risk,
                needed_quiet, needed_samples,
            )
        pending_events = int(stats.get("pending_events", 0))
        dirty = bool(stats.get("dirty"))
        burst_age = float(stats.get("burst_age_ms") or 0.0)
        if pending_events > 0:
            if burst_age >= p.unknown_after_ms:
                return self._cert(
                    Readiness.UNKNOWN, "event_unsettled", stats, risk,
                    needed_quiet, needed_samples,
                )
            return self._cert(
                Readiness.UNSTABLE, "event_pending", stats, risk,
                needed_quiet, needed_samples,
            )
        if dirty:
            if burst_age >= p.unknown_after_ms:
                return self._cert(
                    Readiness.UNKNOWN, "motion_unsettled", stats, risk,
                    needed_quiet, needed_samples,
                )
            return self._cert(
                Readiness.UNSTABLE, "motion_active", stats, risk,
                needed_quiet, needed_samples,
            )
        last_activity = max(
            float(stats.get("last_change_ms") or -1e18),
            float(stats.get("last_event_ms") or -1e18),
        )
        quiet = 1e12 if last_activity <= -1e17 else max(0.0, at - last_activity)
        if quiet < needed_quiet:
            return self._cert(
                Readiness.UNSTABLE, "quiet_window", stats, risk,
                needed_quiet, needed_samples,
            )
        if int(stats.get("stable_samples", 0)) < needed_samples:
            return self._cert(
                Readiness.UNSTABLE, "awaiting_stable_samples", stats, risk,
                needed_quiet, needed_samples,
            )
        return self._cert(
            Readiness.READY, "stable", stats, risk,
            needed_quiet, needed_samples,
        )

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "status_counts": dict(self._status_counts),
                "reason_counts": dict(self._reason_counts),
            }


_IRREVERSIBLE_RE = re.compile(
    r"\b(send|submit|post|publish|upload|share|tweet|buy|purchase|pay|"
    r"checkout|confirm|delete|erase|format|uninstall|shutdown|restart|"
    r"reboot|discard|transfer|wire|order)\b",
    re.I,
)
_RISKY_KEYS = ("alt+f4", "shift+delete", "ctrl+shift+delete")


def classify_risk(
    params: dict[str, Any],
    *,
    thought: str = "",
    summary: str = "",
    element_name: str = "",
) -> RiskClass:
    action = str(params.get("action") or "").strip().lower()
    if action in ("wait", "done", "fail"):
        return RiskClass.OBSERVE
    if action == "type":
        return RiskClass.REVERSIBLE_LOCAL
    if action == "key":
        combo = " ".join(str(params.get("text") or "").lower().split())
        if any(k in combo for k in _RISKY_KEYS):
            return RiskClass.IRREVERSIBLE_OUTBOUND
        return RiskClass.REVERSIBLE_LOCAL
    target = " ".join(
        str(x or "") for x in (
            element_name, params.get("element_name"), summary,
            params.get("summary"), thought,
        )
    )
    if _IRREVERSIBLE_RE.search(target):
        return RiskClass.IRREVERSIBLE_OUTBOUND
    if action == "scroll":
        return RiskClass.REVERSIBLE_LOCAL
    return RiskClass.REVERSIBLE_LOCAL


@dataclass(frozen=True)
class PlanBinding:
    action_id: str
    generation: int
    snapshot_version: int
    snapshot_id: str
    risk: RiskClass
    params: dict[str, Any]
    observed_at_ms: float
    fg_title: str = ""
    speculative: bool = False


@dataclass(frozen=True)
class DispatchDecision:
    accepted: bool
    decision: str
    reason: str
    action_id: str
    risk: str
    snapshot_version: int
    current_version: Optional[int]
    cert_status: str
    cert_reason: str
    guard_ms: float
    details: dict[str, Any] | None = None


class SingleWriterExecutor:
    """At most one input action in flight; immediate CAS + fingerprint guard."""

    TARGET_STALE_THRESHOLD = 12.0

    def __init__(
        self,
        store: StateStore,
        certifier: ReadinessCertifier,
        *,
        region_diff_fn: Optional[Callable[[bytes, bytes, float, float], float]] = None,
        global_diff_fn: Optional[Callable[[bytes, bytes], float]] = None,
        fresh_thumb_fn: Optional[Callable[[], bytes]] = None,
        fresh_fg_fn: Optional[Callable[[], str]] = None,
    ):
        self.store = store
        self.certifier = certifier
        self._region_diff_fn = region_diff_fn or (
            lambda a, b, x, y: watch_region_diff(a, b, x, y, pad=3)
        )
        self._global_diff_fn = global_diff_fn or watch_global_diff
        self._fresh_thumb_fn = fresh_thumb_fn
        self._fresh_fg_fn = fresh_fg_fn
        self._lock = threading.Lock()
        self._in_flight: Optional[str] = None
        self._lease_seq = 0
        self._accepted = 0
        self._rejected_by_decision: dict[str, int] = {}
        self._guard_ms: list[float] = []
        self._last_decision: Optional[dict[str, Any]] = None

    @staticmethod
    def _element_lookup(obs: Observation, element_id: Any) -> Optional[dict]:
        if not element_id:
            return None
        eid = str(element_id).strip()
        for el in obs.elements:
            if str(el.get("id", "")).strip() == eid:
                return el
        return None

    def _target_points(
        self, obs: Observation, params: dict[str, Any]
    ) -> tuple[list[tuple[float, float, int]], bool]:
        """Return ([(x,y,pad)], verify_global_fallback)."""
        action = str(params.get("action") or "").strip().lower()
        if action in ("wait", "done", "fail"):
            return [], False
        if action in ("click", "double_click", "right_click"):
            el = self._element_lookup(obs, params.get("element_id"))
            x = params.get("x")
            y = params.get("y")
            if el is not None and (not x or not y):
                x, y = el.get("x"), el.get("y")
            if x and y and float(x) > 0 and float(y) > 0:
                return [(float(x), float(y), 3)], False
            return [(500.0, 500.0, 3)], True
        if action == "drag":
            pts: list[tuple[float, float, int]] = []
            x, y = params.get("x"), params.get("y")
            ex, ey = params.get("end_x"), params.get("end_y")
            if x and y:
                pts.append((float(x), float(y), 3))
            if ex and ey:
                pts.append((float(ex), float(ey), 3))
            if pts:
                return pts, False
            return [(500.0, 500.0, 3)], True
        if action == "scroll":
            el = self._element_lookup(obs, params.get("element_id"))
            x, y = params.get("x"), params.get("y")
            if el is not None and (not x or not y):
                x, y = el.get("x"), el.get("y")
            if x and y and float(x) > 0 and float(y) > 0:
                return [(float(x), float(y), 5)], False
            return [], False
        if action == "type":
            for el in obs.elements:
                if el.get("focused"):
                    x, y = el.get("x"), el.get("y")
                    if x and y:
                        rect = el.get("rect") or []
                        pad = 4
                        if len(rect) == 4:
                            width_cells = (
                                float(rect[2]) - float(rect[0])
                            ) / 1000.0 * WATCH_W
                            pad = int(max(2, min(10, round(width_cells / 2.0))))
                        return [(float(x), float(y), pad)], False
            return [], True
        if action == "key":
            for el in obs.elements:
                if el.get("focused"):
                    x, y = el.get("x"), el.get("y")
                    if x and y:
                        return [(float(x), float(y), 4)], False
            return [], False
        return [], False

    def _check_target(
        self, obs: Observation, params: dict[str, Any]
    ) -> tuple[bool, str, dict[str, Any]]:
        current_thumb = self.store.current_watch_thumb() or b""
        if self._fresh_thumb_fn is not None:
            try:
                fresh = self._fresh_thumb_fn()
                if fresh:
                    current_thumb = fresh
            except Exception:
                pass
        planned_thumb = obs.watch_thumb or b""
        current_fg = self.store.current_fg_title() or ""
        if self._fresh_fg_fn is not None:
            try:
                fresh_fg = self._fresh_fg_fn()
                if fresh_fg:
                    current_fg = fresh_fg
            except Exception:
                pass
        if obs.fg_title and current_fg and obs.fg_title != current_fg:
            return False, "stale_foreground", {
                "planned_fg": obs.fg_title, "current_fg": current_fg,
            }
        if not planned_thumb or not current_thumb:
            return False, "missing_fingerprint", {}
        points, global_fallback = self._target_points(obs, params)
        details: dict[str, Any] = {}
        if obs.watch_before:
            for x, y, _pad in points:
                moved = float(self._region_diff_fn(
                    obs.watch_before, planned_thumb, x, y
                ))
                if moved >= self.TARGET_STALE_THRESHOLD:
                    return False, "incoherent_observation", {
                        "read_region_diff": round(moved, 3),
                    }
        for x, y, pad in points:
            diff = float(self._region_diff_fn(
                planned_thumb, current_thumb, x, y
            ))
            details["region_diff"] = round(diff, 3)
            if diff >= self.TARGET_STALE_THRESHOLD:
                return False, "stale_target", {
                    "region_diff": round(diff, 3),
                    "target": [round(float(x), 1), round(float(y), 1)],
                }
        if not points and global_fallback:
            diff = float(self._global_diff_fn(planned_thumb, current_thumb))
            details["global_diff"] = round(diff, 3)
            if diff >= 20.0:
                return False, "stale_target_global", {
                    "global_diff": round(diff, 3),
                }
        return True, "fingerprint_ok", details

    def _check_drift(
        self,
        obs: Observation,
        binding: PlanBinding,
        current_version: int,
        current_generation: Optional[Callable[[], Optional[int]]],
    ) -> tuple[str, str]:
        """Decide whether desktop-wide drift alone invalidates the plan.

        Version and generation move whenever anything on the desktop changes
        (a clock, a notification, a video), so for reversible actions they are
        not evidence that this plan is stale. `_check_target` compares the
        foreground window and the pixels at the target instead, and the task
        loop re-confirms the control itself after any drift. Irreversible
        actions fail closed on any drift.
        """
        if binding.risk != RiskClass.IRREVERSIBLE_OUTBOUND:
            if not obs.coherent and not obs.watch_before:
                return "incoherent_observation", (
                    "plan snapshot changed during collection"
                )
            return "", ""
        if not obs.coherent:
            return "incoherent_observation", (
                "plan snapshot changed during collection"
            )
        if current_version != int(binding.snapshot_version):
            return "stale_version", (
                f"plan v{binding.snapshot_version} != current v{current_version}"
            )
        gen_now = (
            current_generation()
            if current_generation is not None
            else self.store.plan_generation()
        )
        if int(binding.generation) != int(gen_now):
            return "superseded_generation", (
                f"generation {binding.generation} is no longer current ({gen_now})"
            )
        return "", ""

    def dispatch(
        self,
        binding: PlanBinding,
        *,
        at_ms: Optional[float] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        current_generation: Optional[Callable[[], Optional[int]]] = None,
    ) -> DispatchDecision:
        t0 = time.perf_counter()
        at = now_ms() if at_ms is None else float(at_ms)
        current_version: Optional[int] = None
        cert_status = ""
        cert_reason = ""
        decision = ""
        reason = ""
        details: dict[str, Any] = {}
        accepted = False
        lease_id = None

        with self._lock:
            try:
                if not binding.action_id or not isinstance(binding.params, dict):
                    decision, reason = "invalid_plan", "missing action_id or params"
                elif self._in_flight is not None:
                    decision, reason = "writer_busy", (
                        f"action {self._in_flight!r} already in flight"
                    )
                elif cancel_check is not None and not bool(cancel_check()):
                    decision, reason = "cancelled", "task cancelled or superseded before dispatch"
                elif (
                    binding.risk == RiskClass.IRREVERSIBLE_OUTBOUND
                    and binding.speculative
                ):
                    decision, reason = "speculative_irreversible", (
                        "irreversible/outbound action cannot be speculative"
                    )
                else:
                    current_version = self.store.current_version()
                    # Fetch the planned observation (if retained) while holding lock
                    obs = self.store.get_observation(int(binding.snapshot_version))
                    if obs is None:
                        decision, reason = "stale_evicted", (
                            f"observation v{binding.snapshot_version} not retained"
                        )
                    elif not obs.complete:
                        decision, reason = "incomplete_observation", (
                            "plan snapshot has no full screenshot/UIA observation"
                        )
                    else:
                        decision, reason = self._check_drift(
                            obs, binding, current_version, current_generation
                        )
                        if not decision:
                            ok, why, details = self._check_target(
                                obs, binding.params
                            )
                            if not ok:
                                decision, reason = why, why
                    if not decision:
                        cert = self.certifier.certify(
                            self.store, at_ms=at, risk=binding.risk
                        )
                        cert_status = cert.status.value
                        cert_reason = cert.reason
                        if (
                            binding.risk == RiskClass.IRREVERSIBLE_OUTBOUND
                            and cert.status != Readiness.READY
                        ):
                            decision = "not_ready"
                            reason = (
                                f"irreversible requires READY cert; "
                                f"got {cert.status.value}:{cert.reason}"
                            )
                        else:
                            accepted = True
                            decision = "accepted"
                            reason = (
                                f"v{binding.snapshot_version} verified; "
                                f"cert={cert.status.value}:{cert.reason}"
                            )
                            self._in_flight = binding.action_id
                            self._lease_seq += 1
                            lease_id = self._lease_seq
                            self._accepted += 1
                            self.store.mark_action_dispatched(
                                binding.action_id,
                                binding.risk.value,
                                at_ms=at,
                                base_version=binding.snapshot_version,
                            )
            finally:
                guard_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                if not accepted:
                    self._rejected_by_decision[decision or "rejected"] = (
                        self._rejected_by_decision.get(decision or "rejected", 0)
                        + 1
                    )
                self._guard_ms.append(guard_ms)
                self._last_decision = {
                    "accepted": accepted,
                    "decision": decision,
                    "reason": reason,
                    "action_id": binding.action_id,
                    "risk": binding.risk.value,
                    "snapshot_version": binding.snapshot_version,
                    "current_version": current_version,
                    "cert_status": cert_status,
                    "cert_reason": cert_reason,
                    "guard_ms": guard_ms,
                }
                if details:
                    self._last_decision["details"] = details
                if isinstance(self._guard_ms, list) and len(self._guard_ms) > 1000:
                    del self._guard_ms[:500]
        decision_obj = DispatchDecision(
            accepted=accepted,
            decision=decision,
            reason=reason,
            action_id=binding.action_id,
            risk=binding.risk.value,
            snapshot_version=int(binding.snapshot_version),
            current_version=current_version,
            cert_status=cert_status,
            cert_reason=cert_reason,
            guard_ms=guard_ms,
            details={**details, "lease_id": lease_id} if lease_id else details,
        )
        return decision_obj

    def finish(self, action_id: str) -> bool:
        with self._lock:
            if self._in_flight == action_id:
                self._in_flight = None
                return True
            return False

    def in_flight(self) -> Optional[str]:
        with self._lock:
            return self._in_flight

    def stats(self) -> dict[str, Any]:
        with self._lock:
            vals = sorted(self._guard_ms)
            n = len(vals)
            if n:
                mid = n // 2
                p50 = vals[mid] if n % 2 else (vals[mid - 1] + vals[mid]) / 2
                idx = max(0, min(n - 1, (95 * n + 99) // 100 - 1))
                p95 = vals[idx]
                guard = {
                    "count": n,
                    "p50_ms": round(p50, 3),
                    "p95_ms": round(p95, 3),
                    "max_ms": round(vals[-1], 3),
                }
            else:
                guard = {
                    "count": 0, "p50_ms": 0.0, "p95_ms": 0.0, "max_ms": 0.0,
                }
            return {
                "accepted": self._accepted,
                "rejected": dict(self._rejected_by_decision),
                "guard_ms": guard,
                "in_flight": self._in_flight,
                "last_decision": (
                    dict(self._last_decision) if self._last_decision else None
                ),
            }


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("message", ctypes.c_uint),
        ("wParam", ctypes.c_size_t),
        ("lParam", ctypes.c_ssize_t),
        ("time", ctypes.c_uint),
        ("pt", _POINT),
    ]


class DesktopObserver:
    """Daemon observer thread: WinEvent hooks + adaptive ROI/thumbnail fallback.

    It has no input authority and never calls the cloud. Samples update the
    shared versioned StateStore only.
    """

    _SEMANTIC_EVENTS = {
        0x0003: "foreground",
        0x0004: "menu_start",
        0x0005: "menu_end",
        0x0016: "minimize_start",
        0x0017: "minimize_end",
        0x8000: "object_create",
        0x8001: "object_destroy",
        0x8002: "object_show",
        0x8003: "object_hide",
        0x8005: "focus",
        0x8006: "selection",
        0x800C: "name_change",
        0x800E: "value_change",
    }

    def __init__(
        self,
        store: StateStore,
        *,
        watch_fn: Callable[[], bytes],
        fg_fn: Optional[Callable[[], str]] = None,
        active_fps: float = 20.0,
        idle_fps: float = 5.0,
        hooks_enabled: bool = True,
        active_hold_ms: float = 2000.0,
        commit_quiet_ms: float = 120.0,
        event_grace_ms: float = 25.0,
    ):
        self.store = store
        self._watch_fn = watch_fn
        self._fg_fn = fg_fn
        self._active_interval_ms = 1000.0 / max(1.0, min(60.0, float(active_fps)))
        self._idle_interval_ms = 1000.0 / max(1.0, min(60.0, float(idle_fps)))
        self._hooks_enabled = bool(hooks_enabled)
        self._active_hold_ms = max(100.0, float(active_hold_ms))
        self._commit_quiet_ms = max(20.0, float(commit_quiet_ms))
        self._event_grace_ms = max(0.0, float(event_grace_ms))
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._sample_lock = threading.Lock()
        self._sched_lock = threading.Lock()
        self._stats_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._next_sample_ms = now_ms()
        self._active_until_ms = 0.0
        self._sample_count = 0
        self._active_samples = 0
        self._idle_samples = 0
        self._errors = 0
        self._last_error = ""
        self._last_capture_ms = 0.0
        self._hook_events = 0
        self._hook_dropped = 0
        self._hooks_installed = False
        self._hook_handles: list[Any] = []
        self._hook_cb = None
        self._user32 = None

    # ---- lifecycle ---------------------------------------------------------
    def start(self) -> "DesktopObserver":
        if self._thread is not None and self._thread.is_alive():
            return self
        self.store.set_observer(True, alive=True)
        self._stop.clear()
        self._next_sample_ms = now_ms()
        self._thread = threading.Thread(
            target=self._run, name="cua-observer", daemon=True
        )
        self._thread.start()
        return self

    def stop(self, timeout: float = 0.8) -> None:
        self._stop.set()
        self._wake.set()
        th = self._thread
        if th is not None and th is not threading.current_thread():
            th.join(timeout=max(0.05, float(timeout)))
        self.store.set_observer_alive(False)

    def mark_active(self, duration_ms: Optional[float] = None) -> None:
        at = now_ms()
        hold = self._active_hold_ms if duration_ms is None else float(duration_ms)
        with self._sched_lock:
            self._active_until_ms = max(self._active_until_ms, at + hold)
            self._next_sample_ms = min(self._next_sample_ms, at)
        self._wake.set()

    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ---- sampling ----------------------------------------------------------
    def _sample_once(self) -> Optional[dict[str, Any]]:
        with self._sample_lock:
            t0 = time.perf_counter()
            try:
                thumb = self._watch_fn()
                if not thumb:
                    raise RuntimeError("empty watch thumbnail")
                fg = self._fg_fn() if self._fg_fn is not None else ""
            except Exception as e:
                with self._stats_lock:
                    self._errors += 1
                    self._last_error = f"{type(e).__name__}: {e}"
                self.store.note_observer_error(f"{type(e).__name__}: {e}")
                return None
            cap_ms = (time.perf_counter() - t0) * 1000.0
            active = now_ms() < self._active_until_ms
            try:
                result = self.store.note_sample(
                    thumb, fg, now_ms(), capture_ms=cap_ms,
                    commit_quiet_ms=self._commit_quiet_ms,
                    event_grace_ms=self._event_grace_ms,
                )
            except Exception as e:
                with self._stats_lock:
                    self._errors += 1
                    self._last_error = f"{type(e).__name__}: {e}"
                self.store.note_observer_error(f"{type(e).__name__}: {e}")
                return None
            with self._stats_lock:
                self._sample_count += 1
                if active:
                    self._active_samples += 1
                else:
                    self._idle_samples += 1
                self._last_capture_ms = cap_ms
            return result

    # ---- Windows hooks / pump ---------------------------------------------
    @classmethod
    def _event_relevant(
        cls, kind: str, hwnd: Any, id_object: int, root: Any, foreground: Any
    ) -> bool:
        """Ignore events from windows the agent is not looking at.

        Hooks are desktop-wide, so without this a background app updating its
        title counts as the agent's screen changing. Kept: global transitions,
        anything in the foreground window, and new top-level windows (dialogs).
        """
        if kind in WINDOW_EVENTS:
            return True
        if root and root == foreground:
            return True
        return bool(
            kind == "object_show" and id_object == 0 and hwnd and hwnd == root
        )

    def _install_hooks(self) -> None:
        if not self._hooks_enabled or sys.platform != "win32":
            return
        try:
            from ctypes import wintypes

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            proc_type = ctypes.WINFUNCTYPE(
                None, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p,
                ctypes.c_long, ctypes.c_long, ctypes.c_uint, ctypes.c_uint,
            )
            set_hook = user32.SetWinEventHook
            set_hook.argtypes = [
                wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, proc_type,
                wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
            ]
            set_hook.restype = ctypes.c_void_p
            unhook = user32.UnhookWinEvent
            unhook.argtypes = [ctypes.c_void_p]
            unhook.restype = wintypes.BOOL
            peek = user32.PeekMessageW
            peek.argtypes = [
                ctypes.POINTER(_MSG), ctypes.c_void_p, wintypes.UINT,
                wintypes.UINT, wintypes.UINT,
            ]
            peek.restype = wintypes.BOOL
            translate = user32.TranslateMessage
            translate.argtypes = [ctypes.POINTER(_MSG)]
            dispatch = user32.DispatchMessageW
            dispatch.argtypes = [ctypes.POINTER(_MSG)]
            dispatch.restype = ctypes.c_void_p

            get_root = user32.GetAncestor
            get_root.argtypes = [ctypes.c_void_p, wintypes.UINT]
            get_root.restype = ctypes.c_void_p
            get_fg = user32.GetForegroundWindow
            get_fg.restype = ctypes.c_void_p

            def _callback(
                _hook, event, hwnd, id_object, _id_child, _thread, _time
            ):
                try:
                    kind = self._SEMANTIC_EVENTS.get(int(event))
                    if kind is None or not self._event_relevant(
                        kind, hwnd, id_object,
                        get_root(hwnd, 2) if hwnd else None,  # GA_ROOT
                        get_fg(),
                    ):
                        with self._stats_lock:
                            self._hook_dropped += 1
                        return
                    with self._stats_lock:
                        self._hook_events += 1
                    self.store.note_ui_event(kind, now_ms(), semantic=True)
                except Exception:
                    pass

            self._hook_cb = proc_type(_callback)
            self._user32 = user32
            flags = 0x0000 | 0x0002  # WINEVENT_OUTOFCONTEXT|SKIPOWNPROCESS
            for lo, hi in ((0x0001, 0x0005), (0x0012, 0x0017),
                           (0x8000, 0x800F)):
                handle = set_hook(lo, hi, None, self._hook_cb, 0, 0, flags)
                if handle:
                    self._hook_handles.append(handle)
            self._hooks_installed = bool(self._hook_handles)
        except Exception as e:
            with self._stats_lock:
                self._errors += 1
                self._last_error = f"hooks: {type(e).__name__}: {e}"
            self._hooks_installed = False

    def _uninstall_hooks(self) -> None:
        if not self._hook_handles or self._user32 is None:
            return
        try:
            for handle in self._hook_handles:
                self._user32.UnhookWinEvent(handle)
        except Exception:
            pass
        finally:
            self._hook_handles = []
            self._hooks_installed = False
            self._hook_cb = None

    def _pump_events(self) -> None:
        if not self._hook_handles or self._user32 is None:
            return
        try:
            msg = _MSG()
            while self._user32.PeekMessageW(
                ctypes.byref(msg), None, 0, 0, 1  # PM_REMOVE
            ):
                self._user32.TranslateMessage(ctypes.byref(msg))
                self._user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            pass

    def _run(self) -> None:
        self._install_hooks()
        try:
            while not self._stop.is_set():
                self._pump_events()
                now = now_ms()
                with self._sched_lock:
                    due = self._next_sample_ms
                    active = now < self._active_until_ms
                if now >= due:
                    self._sample_once()
                    self._pump_events()
                    now2 = now_ms()
                    with self._sched_lock:
                        active = now2 < self._active_until_ms
                        interval = (
                            self._active_interval_ms if active
                            else self._idle_interval_ms
                        )
                        self._next_sample_ms = now2 + interval
                    continue
                wait_s = max(0.002, (due - now) / 1000.0)
                self._wake.wait(timeout=wait_s)
                self._wake.clear()
                self._pump_events()
        finally:
            self._uninstall_hooks()
            self.store.set_observer_alive(False)

    def stats(self) -> dict[str, Any]:
        with self._stats_lock:
            n = max(1, self._sample_count)
            return {
                "running": self.is_alive(),
                "samples": self._sample_count,
                "active_samples": self._active_samples,
                "idle_samples": self._idle_samples,
                "errors": self._errors,
                "last_error": self._last_error,
                "mean_sample_wall_ms": round(
                    self.store.snapshot_stats()["sample_wall_ms_total"] / n, 2
                ),
                "last_sample_wall_ms": round(self._last_capture_ms, 2),
                "active_fps": round(1000.0 / self._active_interval_ms, 1),
                "idle_fps": round(1000.0 / self._idle_interval_ms, 1),
                "hooks_enabled": self._hooks_enabled,
                "hooks_installed": self._hooks_installed,
                "hook_events": self._hook_events,
                "hook_filtered_events": self._hook_dropped,
            }
