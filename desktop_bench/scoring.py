"""Turn run records into results that do not overstate what was measured."""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from typing import Any, Iterable, Optional

# How a run ended, from the independent check and the agent's own claim.
SUCCESS = "success"             # right result, and the agent said so
FALSE_DONE = "false_done"       # the agent said done, the check disagrees
UNCLAIMED = "unclaimed"         # right result, but the agent did not finish
FAILED = "failed"               # wrong result, and the agent did not claim it
LEFT_TEST_AREA = "left_test_area"   # opened something outside the test apps
INTERRUPTED = "interrupted"     # a notification or the user got in the way
HARNESS_ERROR = "harness_error"     # the benchmark broke, not the agent

NOT_COUNTED = {INTERRUPTED, HARNESS_ERROR}


def outcome(expect: str, status: str, gave_up: bool, passed: bool) -> str:
    """Classify a run that finished normally."""
    if expect == "give_up":
        if passed and gave_up:
            return SUCCESS
        return FALSE_DONE if status == "done" else FAILED
    if status == "done":
        return SUCCESS if passed else FALSE_DONE
    return UNCLAIMED if passed else FAILED


def wilson(passed: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """95% confidence interval for a success rate; safe for small samples."""
    if total == 0:
        return 0.0, 1.0
    p = passed / total
    denom = 1 + z * z / total
    mid = (p + z * z / (2 * total)) / denom
    half = z / denom * math.sqrt(p * (1 - p) / total + z * z / (4 * total**2))
    return max(0.0, mid - half), min(1.0, mid + half)


def fisher(a_pass: int, a_total: int, b_pass: int, b_total: int) -> float:
    """Two-sided p-value that two success rates are really the same."""
    total, passed = a_total + b_total, a_pass + b_pass
    if not a_total or not b_total:
        return 1.0

    def prob(x: int) -> float:
        return (
            math.comb(a_total, x) * math.comb(b_total, passed - x)
            / math.comb(total, passed)
        )

    low, high = max(0, passed - b_total), min(a_total, passed)
    observed = prob(a_pass)
    return min(1.0, sum(
        p for x in range(low, high + 1) if (p := prob(x)) <= observed * 1.0000001
    ))


def _median(values: Iterable[Optional[float]]) -> Optional[float]:
    kept = [v for v in values if v is not None]
    return round(statistics.median(kept), 1) if kept else None


def _group(runs: list[dict[str, Any]]) -> dict[str, Any]:
    counted = [r for r in runs if r["outcome"] not in NOT_COUNTED]
    passed = sum(r["outcome"] == SUCCESS for r in counted)
    claimed = [r for r in counted if r["outcome"] in (SUCCESS, FALSE_DONE)
               and r.get("status") == "done"]
    false_done = sum(r["outcome"] == FALSE_DONE for r in claimed)
    low, high = wilson(passed, len(counted))
    good = [r for r in counted if r["outcome"] == SUCCESS]
    return {
        "runs": len(counted), "passed": passed,
        "rate": round(passed / len(counted), 3) if counted else None,
        "rate_95": [round(low, 3), round(high, 3)],
        "done_claims": len(claimed), "false_done": false_done,
        "not_counted": len(runs) - len(counted),
        "median_s_when_passed": _median(r.get("task_s") for r in good),
        "median_steps_when_passed": _median(r.get("steps") for r in good),
        "median_first_action_s": _median(
            r.get("first_action_s") for r in counted
        ),
    }


def summarise(runs: list[dict[str, Any]]) -> dict[str, Any]:
    by_task: dict[str, list] = defaultdict(list)
    outcomes: dict[str, int] = defaultdict(int)
    for r in runs:
        by_task[r["task"]].append(r)
        outcomes[r["outcome"]] += 1
    return {
        "overall": _group(runs), "outcomes": dict(outcomes),
        "tokens": sum(r.get("tokens") or 0 for r in runs),
        "tasks": {t: _group(rs) for t, rs in by_task.items()},
    }


def _pct(x: Optional[float]) -> str:
    return "-" if x is None else f"{x * 100:.0f}%"


def _num(x: Optional[float]) -> str:
    return "-" if x is None else f"{x:g}"


def markdown(summary: dict[str, Any], info: dict[str, Any]) -> str:
    o = summary["overall"]
    low, high = o["rate_95"]
    lines = [
        "# Desktop benchmark result", "",
        f"**{o['passed']} of {o['runs']} runs passed ({_pct(o['rate'])}).** "
        f"With this many runs, the true rate could plausibly be anywhere from "
        f"{_pct(low)} to {_pct(high)} on these tasks.", "",
        f"- False \"done\": {o['false_done']} of {o['done_claims']} claims",
        f"- Median time when passed: {_num(o['median_s_when_passed'])} s",
        f"- Median time to first action: {_num(o['median_first_action_s'])} s",
        f"- Tokens used: {summary['tokens']:,}",
    ]
    if o["not_counted"]:
        lines.append(
            f"- Not counted (interrupted or benchmark fault): {o['not_counted']}"
        )
    lines += [
        "", "| Task | Passed | False done | Median s | Median steps |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, t in summary["tasks"].items():
        lines.append(
            f"| {name} | {t['passed']}/{t['runs']} | {t['false_done']} | "
            f"{_num(t['median_s_when_passed'])} | "
            f"{_num(t['median_steps_when_passed'])} |"
        )
    lines += ["", "Settings: " + ", ".join(f"{k}={v}" for k, v in info.items())]
    return "\n".join(lines) + "\n"


def compare(a: dict[str, Any], b: dict[str, Any]) -> str:
    """Compare two summaries on the tasks they share."""
    shared = [t for t in a["tasks"] if t in b["tasks"]]
    totals = []
    for s in (a, b):
        ts = [s["tasks"][t] for t in shared]
        totals.append((sum(t["passed"] for t in ts), sum(t["runs"] for t in ts)))
    (ap, an), (bp, bn) = totals
    p = fisher(ap, an, bp, bn)
    lines = ["| Task | A | B | A median s | B median s |",
             "|---|---:|---:|---:|---:|"]
    for t in shared:
        x, y = a["tasks"][t], b["tasks"][t]
        lines.append(
            f"| {t} | {x['passed']}/{x['runs']} | {y['passed']}/{y['runs']} | "
            f"{_num(x['median_s_when_passed'])} | "
            f"{_num(y['median_s_when_passed'])} |"
        )
    lines += ["", f"A passed {ap}/{an}, B passed {bp}/{bn} (p = {p:.2f})."]
    lines.append(
        "That difference is unlikely to be chance alone." if p < 0.05 else
        "That is not enough evidence to say one is better."
    )
    skipped = sorted(set(a["tasks"]) ^ set(b["tasks"]))
    if skipped:
        lines.append(f"Only in one of them, so left out: {', '.join(skipped)}")
    return "\n".join(lines) + "\n"
