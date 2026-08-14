import asyncio
from types import SimpleNamespace

from pumpburst.position_guard import run_position_guard
from pumpburst.timeutil import now_utc


class FakeRuntime:
    def __init__(self, *, with_context: bool) -> None:
        self.position = SimpleNamespace(
            position_id="p1",
            mint="mint1",
            symbol="TEST",
            opened_utc=now_utc(),
        )
        self.state = SimpleNamespace(open_positions={"p1": self.position})
        self.contexts = {}
        self.restore_calls = 0
        self.watchdog_calls = 0
        if with_context:
            self.contexts["mint1"] = self._ctx()

    @staticmethod
    def _ctx():
        return SimpleNamespace(
            position_id="p1",
            pending_exit=None,
            last_virtual_sol_reserves=10,
            last_virtual_token_reserves=20,
        )

    async def _restore_position(self, position) -> None:
        self.restore_calls += 1
        self.contexts[position.mint] = self._ctx()

    async def _watchdog_context(self, ctx, now_mono) -> None:
        self.watchdog_calls += 1
        self.state.open_positions.pop(ctx.position_id, None)


async def _run_briefly(runtime: FakeRuntime) -> None:
    task = asyncio.create_task(run_position_guard(runtime, interval_seconds=0.001))
    await asyncio.sleep(0.01)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def test_position_guard_restores_orphan_and_supervises_it():
    runtime = FakeRuntime(with_context=False)
    asyncio.run(_run_briefly(runtime))
    assert runtime.restore_calls == 1
    assert runtime.watchdog_calls >= 1
    assert runtime.state.open_positions == {}


def test_position_guard_supervises_existing_context_without_restore():
    runtime = FakeRuntime(with_context=True)
    asyncio.run(_run_briefly(runtime))
    assert runtime.restore_calls == 0
    assert runtime.watchdog_calls >= 1
    assert runtime.state.open_positions == {}
