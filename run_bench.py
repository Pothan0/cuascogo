"""Run concurrent agent (sim) for N seconds, then print benchmark report.

Needs Python 3.11+: the legacy infer loop in agent.py uses asyncio.timeout.
"""
import asyncio
import sys

if sys.version_info < (3, 11):
    sys.exit(
        "run_bench.py needs Python 3.11 or newer: the legacy infer loop uses "
        f"asyncio.timeout, which this interpreter ({sys.version.split()[0]}) "
        "does not have. The task-first modes (agent.py --task, --live) do not "
        "need it."
    )

import agent


async def run_concurrent(duration: float = 15.0):
    tasks = [
        asyncio.create_task(agent.observe(sim=True)),
        asyncio.create_task(agent.listen(sim=True)),
        asyncio.create_task(agent.infer(sim=True)),
        asyncio.create_task(agent.execute(sim=True)),
    ]
    await asyncio.sleep(duration)
    # Graceful shutdown: stop loops, wake infer(), send sentinel to execute()
    agent.bus.running = False
    agent.bus.changed.set()
    agent.bus.actions.put_nowait(None)
    await asyncio.gather(*tasks, return_exceptions=True)
    agent.print_report()


if __name__ == "__main__":
    dur = float(sys.argv[1]) if len(sys.argv) > 1 else 15.0
    if dur < 6:
        print("note: the first simulated instruction arrives after 2.5-5 s; "
              "runs under 6 s may report no actions")
    asyncio.run(run_concurrent(dur))
