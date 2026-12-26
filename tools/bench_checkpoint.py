#!/usr/bin/env python3
"""Test exact three-engine continuation from a durable host checkpoint."""
from __future__ import annotations
import argparse
import asyncio
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import tempfile
import time
from async_host import AsyncHost, HostError, ROOT
from host_checkpoint import read_checkpoint, write_checkpoint


def semantic(frame):
    return {key: value for key,value in asdict(frame).items() if not key.endswith("_rss_kib")}


async def continue_run(host, path):
    target=host.latest.fronts[0]
    updated=await host.event({"id":"checkpoint_2","event_type":"front_deescalation",
                              "target_id":target,"amount":.05,"source":"checkpoint_benchmark"})
    planned=await host.plan()
    thought=await host.cognition(.5)
    assert planned.plan_json is updated.plan_json and thought.plan_json is planned.plan_json
    saved=await host.checkpoint(path)
    assert saved.plan_json is thought.plan_json
    return saved


async def reject(path, config):
    host=AsyncHost(restore_from=path,**config)
    try:
        await host.start()
    except HostError:
        assert host.latest is None and host._temp is None
        return
    finally:
        await host.close()
    raise AssertionError("invalid checkpoint was accepted")


async def run(args):
    config=dict(lua=args.lua, node=args.node, timeout=args.timeout)
    with tempfile.TemporaryDirectory(prefix="implements-checkpoint-test-") as tmp:
        root=Path(tmp)
        checkpoint=root/"base.json"
        reference=root/"reference.json"
        resumed=root/"resumed.json"
        start=time.perf_counter()
        async with AsyncHost(**config) as host:
            startup=time.perf_counter()-start
            event=host.event({"id":"checkpoint_1","event_type":"front_escalation",
                              "target_id":host.latest.fronts[0],"amount":.05,
                              "source":"checkpoint_benchmark"})
            plan=host.plan()
            cognition=host.cognition(.25)
            start=time.perf_counter()
            written=host.checkpoint(checkpoint)
            first,planned,thought,saved=await asyncio.gather(event,plan,cognition,written)
            queued_save_ms=(time.perf_counter()-start)*1000
            assert saved.sequence==4 and saved.revision==1
            assert first.plan_json is planned.plan_json is thought.plan_json is saved.plan_json
            payload=read_checkpoint(checkpoint)
            assert payload["sequence"]==saved.sequence and payload["revision"]==saved.revision
            start=time.perf_counter()
            saved=await host.checkpoint(checkpoint)
            save_ms=(time.perf_counter()-start)*1000
            reference_frame=await continue_run(host,reference)
            print("Reference continuation ready | revision",reference_frame.revision,flush=True)
        start=time.perf_counter()
        async with AsyncHost(restore_from=checkpoint,**config) as host:
            restore_ms=(time.perf_counter()-start)*1000
            assert semantic(host.latest)==semantic(saved)
            print("Restored complete state | revision",host.latest.revision,flush=True)
            restored_frame=await continue_run(host,resumed)
        assert semantic(restored_frame)==semantic(reference_frame)
        expected=reference.read_bytes()
        actual=resumed.read_bytes()
        assert actual==expected,"continuation snapshots differ"
        # Alter the envelope without updating its checksum; no frame may be published.
        damaged=root/"damaged.json"
        obj=json.loads(checkpoint.read_bytes())
        obj["payload"]["sequence"]+=1
        damaged.write_text(json.dumps(obj),encoding="utf-8")
        await reject(damaged,config)
        await reject(checkpoint,{**config,"agents":31})
        if args.strict:
            # Correct checksums do not make incoherent engine state acceptable.
            payload=read_checkpoint(checkpoint)
            bad_state=json.loads(json.dumps(payload))
            bad_state["state"]["clock"]["revision"]+=1
            write_checkpoint(damaged,bad_state)
            await reject(damaged,config)
            bad_ebe={**payload,"ebe_delivered":payload["ebe_delivered"]+1}
            write_checkpoint(damaged,bad_ebe)
            await reject(damaged,config)
            bad_fpe=json.loads(json.dumps(payload))
            bad_fpe["fpe_snapshot"]["projection"]["source"]["state_revision"]+=1
            write_checkpoint(damaged,bad_fpe)
            await reject(damaged,config)
        report={"schema":1,"result":"pass","startup_seconds":round(startup,3),
                "queued_checkpoint_ms":round(queued_save_ms,3),
                "checkpoint_ms":round(save_ms,3),"restore_ms":round(restore_ms,3),
                "saved_revision":saved.revision,"resumed_revision":restored_frame.revision,
                "saved_sequence":saved.sequence,"resumed_sequence":restored_frame.sequence,
                "checkpoint_bytes":checkpoint.stat().st_size,
                "continuation_bytes":len(actual),
                "continuation_sha256":hashlib.sha256(actual).hexdigest(),
                "exact_continuation":True,"corrupt_rejected":True,"config_mismatch_rejected":True,
                "cross_engine_mismatch_tested":args.strict}
        args.report.parent.mkdir(parents=True,exist_ok=True)
        args.report.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
        print("CHECKPOINT PASS | revisions 1 -> 2 | exact continuation")
        print(json.dumps(report,indent=2))
        return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--lua")
    p.add_argument("--node",default="node")
    p.add_argument("--strict",action="store_true",help="also test mismatched engine snapshots with valid checksum")
    p.add_argument("--timeout",type=int,default=120)
    p.add_argument("--report",type=Path,default=ROOT/"reports/host-checkpoint.json")
    asyncio.run(run(p.parse_args()))


if __name__=="__main__":
    main()
