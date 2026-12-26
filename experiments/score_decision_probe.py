#!/usr/bin/env python3
"""Rescore a decision_quality_probe result JSON with the current scorer."""
import importlib.util
import json
import pathlib
import statistics
import sys


def load_dq():
    spec = importlib.util.spec_from_file_location(
        "dq", pathlib.Path(__file__).with_name("decision_quality_probe.py")
    )
    dq = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dq)
    return dq


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "experiments/results/decision_r1.json"
    dq = load_dq()
    recs = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    if isinstance(recs, dict):
        recs = recs.get("records", [])
    print("records", len(recs))
    combos = []
    for r in recs:
        k = (r["model"], r["mode"])
        if k not in combos:
            combos.append(k)
    for model, mode in combos:
        rs = [r for r in recs if r["model"] == model and r["mode"] == mode]
        oks = []
        for r in rs:
            try:
                new, tags = dq.score_record(r)
            except Exception as e:
                new, tags = False, [f"score_error:{e}"]
            r["ok2"] = new
            r["tags2"] = tags
            oks.append(new)
        lats = [r["latency_ms"] for r in rs if r.get("usage")]
        ins = [(r.get("usage") or {}).get("input_tokens", 0) for r in rs if r.get("usage")]
        cached = [(r.get("usage") or {}).get("cached_input_tokens", 0) for r in rs if r.get("usage")]
        print(
            f"{model:13s} {mode:10s} acc={sum(oks)}/{len(rs)} "
            f"lat_med={statistics.median(lats)/1000 if lats else 0:.2f}s "
            f"in_med={statistics.median(ins) if ins else 0} "
            f"cached_med={statistics.median(cached) if cached else 0}"
        )
    print()
    for r in recs:
        new, tags = r.get("ok2"), r.get("tags2", [])
        a = r.get("action") or {}
        print(
            f"{r['model']:12s} {r['mode']:9s} {r['scene']:24s} "
            f"new={new} act={a.get('action')}:{a.get('element_id') or ''}:"
            f"{str(a.get('text') or '')[:34]!r} "
            f"xy=({a.get('x')},{a.get('y')}) tags={tags}"
        )


if __name__ == "__main__":
    main()
