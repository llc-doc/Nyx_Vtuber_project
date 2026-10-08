from __future__ import annotations

import asyncio

from motiondeck.manual_control import LatestFrameDispatcher


def test_latest_frame_dispatcher_drops_stale_pointer_positions_and_orders_release():
    class SlowOutput:
        def __init__(self):
            self.frames = []
            self.releases = []
            self.first_started = asyncio.Event()
            self.allow_first = asyncio.Event()
            self.latest_sent = asyncio.Event()

        async def inject(self, values, *, intensity=1.0):
            self.frames.append(dict(values))
            if len(self.frames) == 1:
                self.first_started.set()
                await self.allow_first.wait()
            else:
                self.latest_sent.set()

        async def release(self, channels):
            self.releases.append(set(channels))

    async def exercise():
        output = SlowOutput()
        state = {"head.yaw": 0.1}
        dispatcher = LatestFrameDispatcher(
            asyncio.get_running_loop(), output, lambda: state,
        )
        await dispatcher.start()
        dispatcher.notify()
        await output.first_started.wait()
        for step in range(2, 10):
            state["head.yaw"] = step / 10
            dispatcher.notify()
        dispatcher.notify(release={"head.yaw"})
        output.allow_first.set()
        await asyncio.wait_for(output.latest_sent.wait(), timeout=1.0)
        while not output.releases:
            await asyncio.sleep(0)
        await dispatcher.close()
        return output

    output = asyncio.run(exercise())
    assert len(output.frames) == 2
    assert output.frames[-1] == {"head.yaw": 0.9}
    assert output.releases == [{"head.yaw"}]
