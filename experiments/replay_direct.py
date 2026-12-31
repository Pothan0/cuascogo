"""Replays recorded direct-control decisions against the model, off the desktop.

    python experiments/replay_direct.py bench_results/<round> [--fast]

Each recorded decision (task, results so far, state) is sent again through the
agent's own request code. Nothing is carried out, so this needs no free desktop
and is safe to run at any time. Reported:

- how long a call takes and how many tokens it uses;
- whether the reply has the same status and commands as the recorded one;
- with --fast, how often the task would end without a second call, and whether
  the recorded run really was finished at that point.

The recorded rounds come from a passing benchmark run, so "same" means "as good
as a reply that led to a pass". A different reply is not always a worse one.
"""
import argparse
import asyncio
import glob
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import agent  # noqa: E402
import cua_direct as direct  # noqa: E402


class Recorded(direct.View):
    """A view that shows the recorded state text again."""
    state = ""

    def text(self):
        return self.state


def rounds_of(folder):
    """Every recorded decision below `folder`, and the reply that followed it."""
    found = []
    for path in sorted(glob.glob(os.path.join(folder, "**", "steps.jsonl"),
                                 recursive=True)):
        task = os.path.basename(os.path.dirname(os.path.dirname(path)))
        instruction, results, mine = "", [], []
        for line in open(path, encoding="utf-8"):
            r = json.loads(line)
            if r.get("_meta") == "task_start":
                instruction = r["instruction"]
            elif r.get("kind") == "direct_command":
                results.append(f"{direct.describe_command(r['command'])} -> "
                               f"{r['result']}")
            elif r.get("kind") == "direct_reply":
                state = r["state"]
                view = Recorded(
                    folder_name="x" if "\nFolder open in File Explorer:" in state
                    else "",
                    page="x" if "\nWeb page in the browser" in state else "",
                    page_hidden="A web page is open; read_page" in state,
                    page_long="(long page:" in state)
                view.state = state
                mine.append({"task": task, "round": r["round"], "view": view,
                             "instruction": instruction, "results": list(results),
                             "recorded": r["reply"], "next": None})
        for a, b in zip(mine, mine[1:]):
            a["next"] = b["recorded"]
        found += mine
    return found


def plain(reply):
    return (reply.get("status"), json.dumps(
        reply.get("commands") or [], sort_keys=True).lower())


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("folder")
    p.add_argument("--fast", action="store_true",
                   help="short reply format, read while it arrives")
    p.add_argument("--pair", action="store_true",
                   help="time both formats on every decision, in turn")
    p.add_argument("--only", default="", help="first | later")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--parallel", type=int, default=1)
    p.add_argument("--show", action="store_true", help="print different replies")
    args = p.parse_args()
    items = rounds_of(args.folder)
    if args.only:
        items = [i for i in items if (i["round"] == 1) == (args.only == "first")]
    items = items[:args.limit or None]
    await agent._preconnect_azure()   # connect before timing anything
    gate = asyncio.Semaphore(args.parallel)

    async def one(item, fast=None):
        fast = args.fast if fast is None else fast
        meta = {}
        view = item["view"]
        async with gate:
            try:
                reply, _ = await agent._call_model_json(
                    "azure", direct.build_prompt(
                        item["instruction"], view, item["results"], fast),
                    None, direct.reply_schema(view.commands(), fast),
                    "direct_commands", 1000, 60.0, call_meta=meta,
                    static_prompt=direct.FAST_RULES if fast else direct.RULES,
                    first_object=fast)
            except Exception as e:   # one refusal must not lose the rest
                return {"error": f"{type(e).__name__}: {e}"[:200]}
        reply["commands"] = [direct.named(c) for c in reply.get("commands") or []]
        return {"reply": reply, "ms": meta["provider_ms"],
                "usage": meta.get("usage") or {},
                "same": plain(reply) == plain(item["recorded"])}

    if args.pair:
        gaps, both = [], {True: [], False: []}
        for n, item in enumerate(items):
            got = {}
            for fast in ((True, False) if n % 2 else (False, True)):
                got[fast] = await one(item, fast)
            if not any("error" in g for g in got.values()):
                gaps.append(got[False]["ms"] - got[True]["ms"])
                for fast in got:
                    both[fast].append(got[fast]["ms"])
        print(f"pairs={len(gaps)} old median={statistics.median(both[False]):.0f} ms "
              f"fast median={statistics.median(both[True]):.0f} ms "
              f"median saving per call={statistics.median(gaps):.0f} ms "
              f"fast was quicker in {sum(g > 0 for g in gaps)} of {len(gaps)}")
        return
    out = await asyncio.gather(*(one(i) for i in items))
    good = [(i, o) for i, o in zip(items, out) if "error" not in o]
    early = right = 0
    for item, o in zip(items, out):
        if "error" in o:
            print("ERROR", item["task"], item["round"], o["error"])
            continue
        reply, nxt = o["reply"], item["next"]
        ends = direct.finishes_unseen(
            item["instruction"], reply, [c["command"] for c in reply["commands"]])
        was_done = bool(nxt) and nxt["status"] == "finished" and \
            not nxt.get("commands")
        early += ends
        right += ends and was_done and o["same"]
        if ends and not (was_done and o["same"]):
            print("ENDS EARLY, CHECK:", item["task"], item["round"],
                  json.dumps(reply)[:260], "| recorded next:",
                  json.dumps(nxt)[:160])
        elif args.show and not o["same"]:
            print("DIFFERENT", item["task"], item["round"],
                  "\n  recorded", json.dumps(item["recorded"])[:260],
                  "\n  now     ", json.dumps(reply)[:260])
    ms = sorted(o["ms"] for _, o in good)
    tokens = [o["usage"] for _, o in good if o["usage"]]
    print(f"{'fast' if args.fast else 'old '} rounds={len(good)}/{len(items)} "
          f"same={sum(o['same'] for _, o in good)} "
          f"call median={statistics.median(ms) / 1000:.2f}s "
          f"p90={ms[int(len(ms) * .9) - 1] / 1000:.2f}s "
          f"in={statistics.median(t['input_tokens'] for t in tokens):.0f} "
          f"out={statistics.median(t['output_tokens'] for t in tokens):.0f} "
          f"no_usage={len(good) - len(tokens)} "
          f"ends_early={early} of which matching the record={right}")


if __name__ == "__main__":
    asyncio.run(main())
