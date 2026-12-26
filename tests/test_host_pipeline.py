"""Prove private owned-world fast paths and overlapping handoff preserve semantics."""
import asyncio
from dataclasses import asdict
from pathlib import Path
import os
import sys
import tempfile
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
from async_host import AsyncHost
from host_worker import Coordinator
from pixelgen.runtime_api import (generate_semantic_world, load_runtime_profile,
                                  initialize_state, apply_event, world_fingerprint)
from pixelgen.serialization import to_plain
from pixelgen.world_state import apply_world_event
from pixelgen.world_state_integrity import validate_world_state, _validate_world_state
from fpe.bridge import build_projection, _build_projection, BridgeError, pixelgen_world_fingerprint


def test_owned_context():
    for seed, cols, rows in ((7301, 6, 5), (42, 3, 2)):
        world=generate_semantic_world(load_runtime_profile(),seed,cols,rows)
        plain=to_plain(world)
        fingerprint=world_fingerprint(world)
        assert fingerprint==pixelgen_world_fingerprint(plain)
        state=initialize_state(world)
        fast=state
        for n in range(8):
            front=bool(state["fronts"]) and n%2==0
            ids=sorted(state["fronts"] if front else state["territories"])
            kind=("front_escalation" if n%4==0 else "front_deescalation") if front else (
                "territory_alert" if n%3==0 else "territory_weaken")
            event={"id":f"test_{n}","event_type":kind,"target_id":ids[n%len(ids)],"amount":.05}
            state=apply_event(world,state,event)
            fast=apply_world_event(world,fast,event,source_fingerprint=fingerprint)
            assert state==fast and not _validate_world_state(world,fast,fingerprint)
            assert build_projection(plain,to_plain(state))==_build_projection(plain,to_plain(fast),fingerprint)
        assert world_fingerprint(world)==fingerprint and pixelgen_world_fingerprint(plain)==fingerprint
        # Untrusted public calls must still detect changes to world content,
        # including a mutation under the same dict identity.
        plain["gameplay"]["hostile_added_field"]=42
        assert any("fingerprint" in e for e in validate_world_state(plain,state))
        try:
            build_projection(plain,to_plain(state))
        except BridgeError as exc:
            assert "fingerprint" in str(exc)
        else:
            raise AssertionError("public bridge accepted stale world identity")


def semantic(frame):
    return {k:v for k,v in asdict(frame).items() if not k.endswith("_rss_kib")}


async def run_trace(mode, save):
    frames=[]
    async with AsyncHost(execution=mode,lua=os.getenv("LUA")) as host:
        frames.append(semantic(host.latest))
        for i in range(4):
            ids=host.latest.fronts if i%2==0 else host.latest.territories
            kind=("front_escalation" if i==0 else "front_deescalation") if i%2==0 else (
                "territory_alert" if i==1 else "territory_strengthen")
            event=host.event({"id":f"trace_{i}","event_type":kind,"target_id":ids[0],"amount":.04})
            think=host.cognition(.25)
            plan=host.plan()
            for frame in await asyncio.gather(event,think,plan):
                frames.append(semantic(frame))
            rev, timing=host.last_event_timing
            assert rev==i+1
            assert set(dict(timing))=={"apply","bundle","projection","handoff_wait","total",
                                       "fpe_read","fpe_accept","fpe_plan","ebe_load_cpu",
                                       "ebe_ingest_cpu","ebe_assign_cpu"}
            assert all(v>=0 for _,v in timing)
        final=await host.checkpoint(save)
        frames.append(semantic(final))
        assert final.revision==4 and final.sequence==13 and host.plan_transfers==5
    return frames


def test_partial_handoff_failure(directory):
    # Inject a failure after Lua was sent a candidate but before FPE got it.
    # None of the candidate state or sequence may become committed. Resident
    # cleanup must terminate both processes, including an outstanding sender.
    c=Coordinator(directory)
    try:
        c.run(dict(op="init",cols=6,rows=5,seed=7301,agents=30,budget=3,expanded=2,
                   execution="pipeline",lua=os.getenv("LUA"),node="node"))
        initial=c.frame(include_plan=True)
        event={"id":"interrupted","event_type":"front_escalation","target_id":initial["fronts"][0],"amount":.1}
        with patch.object(c,"prepare_projection",side_effect=RuntimeError("injected projection failure")):
            try:
                c.run({"op":"event","event":event})
            except RuntimeError as exc:
                assert str(exc)=="injected projection failure"
            else:
                raise AssertionError("partial handoff unexpectedly committed")
        assert c.sequence==0 and c.state["clock"]["revision"]==0
        assert c.ebe.pending and not c.fpe.pending
    finally:
        c.close()
    assert c.ebe.proc.returncode is not None and c.fpe.proc.returncode is not None


async def main():
    test_owned_context()
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        a,b=root/"reference.json",root/"pipeline.json"
        assert await run_trace("reference",a)==await run_trace("pipeline",b)
        assert a.read_bytes()==b.read_bytes()
        test_partial_handoff_failure(root)
    print("Pipeline PASS: full public validation, owned-world parity, exact FIFO snapshots and partial-handoff isolation")


if __name__=="__main__":
    asyncio.run(main())
