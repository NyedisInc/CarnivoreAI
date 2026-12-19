import asyncio
import sys

from src.core.tmux_transport.local import LocalTransport


def test_cancelling_a_spawned_tmux_call_kills_the_child(monkeypatch):
    transport = LocalTransport()
    spawned = []
    real = asyncio.create_subprocess_exec

    async def spy(*argv, **kw):
        proc = await real(*argv, **kw)
        spawned.append(proc)
        return proc

    monkeypatch.setattr(transport, "argv_prefix", lambda socket: [sys.executable, "-c", "import time; time.sleep(60)"])
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy)

    async def go():
        task = asyncio.ensure_future(transport._spawn("probe", ["x"], None))
        await asyncio.sleep(0.4)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await asyncio.wait_for(spawned[0].wait(), 3)
        return spawned[0].returncode

    assert asyncio.run(go()) != 0
