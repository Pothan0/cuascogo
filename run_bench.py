"""Run concurrent agent (sim) for N seconds, then print benchmark report."""
import asyncio
import sys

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
    asyncio.run(run_concurrent(dur))
