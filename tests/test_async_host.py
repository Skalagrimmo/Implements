"""Real three-runtime host integration (not timing-sensitive)."""
import asyncio
from dataclasses import FrozenInstanceError
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
from async_host import AsyncHost, HostError


async def main():
    # Capacity includes the active command, not just queued commands.
    import os
    async with AsyncHost(capacity=3,lua=os.getenv("LUA")) as host:
        initial=host.latest
        assert initial.sequence==initial.revision==0 and initial.fpe_tick==-1
        assert json.loads(initial.plan_json)["items"]
        try:
            initial.revision=99
            raise AssertionError("mutable frame")
        except FrozenInstanceError:
            pass
        event={"id":"host_1","event_type":"front_escalation","target_id":initial.fronts[0],"amount":.05}
        a=host.event(event)
        event["target_id"]="mutated_after_submission"
        b=host.plan()
        c=host.cognition(.25)
        assert host.latest is initial and host.pending==3
        try:
            host.plan()
            raise AssertionError("queue overflow accepted")
        except asyncio.QueueFull:
            pass
        frames=await asyncio.gather(a,b,c)
        assert [x.sequence for x in frames]==[1,2,3]
        assert [x.revision for x in frames]==[1,1,1]
        assert [x.fpe_tick for x in frames]==[-1,0,0]
        assert [x.ebe_tick for x in frames]==[0,0,.25]
        assert frames[0].ebe_delivered>0
        assert host.latest is frames[2] and host.pending==0
        assert initial.revision==0
        # Cancellation only stops waiting; an accepted command remains in FIFO.
        cancelled=host.plan()
        cancelled.cancel()
        following=await host.cognition(.25)
        assert following.sequence==5 and following.fpe_tick==1 and following.ebe_tick==.5
        # Invalid authority event: never publish a partial revision; fail closed,
        # including all later accepted requests. No silent retry or frame rollback.
        last=host.latest
        bad=host.event({"id":"bad","event_type":"front_escalation","target_id":"missing","amount":.1})
        later=host.plan()
        results=await asyncio.gather(bad,later,return_exceptions=True)
        assert all(isinstance(x,HostError) for x in results)
        assert host.latest is last and host.failure is not None
        try:
            host.plan()
            raise AssertionError("failed host accepted more commands")
        except HostError:
            pass
    assert host._process.returncode is not None and host._temp is None and host.pending==0
    # A normal close drains all accepted work, even if it hasn't been awaited.
    async with AsyncHost(capacity=2,lua=os.getenv("LUA")) as normal:
        future=normal.plan()
    assert future.result().fpe_tick==0 and normal.pending==0 and normal._process.returncode==0
    # Unexpected coordinator death must also fail closed and reap residents.
    if sys.platform.startswith("linux"):
        async with AsyncHost(capacity=2,lua=os.getenv("LUA")) as crashed:
            previous=crashed.latest
            crashed._process.kill()
            failed=crashed.plan()
            result=await asyncio.gather(failed,return_exceptions=True)
            assert isinstance(result[0],HostError) and crashed.latest is previous
        assert crashed._process.returncode is not None and crashed._temp is None
    print("Async host PASS: real engines, bounded FIFO, detached frames, independent clocks, failure isolation and drained shutdown")


if __name__=="__main__":
    asyncio.run(main())
