#!/usr/bin/env python3
"""Exercise the live host with independent event/cognition/plan cadences."""
from __future__ import annotations
import argparse
import asyncio
import json
from pathlib import Path
import time
from async_host import AsyncHost
from bench_runtime import ROOT, stats, proc_memory


async def run(args):
    host = AsyncHost(cols=args.cols, rows=args.rows, seed=args.seed, agents=args.agents,
                     budget=args.budget, expanded=args.expanded, capacity=args.capacity,
                     lua=args.lua, node=args.node, timeout=args.timeout, execution=args.execution)
    start = time.perf_counter()
    await host.start()
    startup = time.perf_counter() - start
    pending = {}
    latencies = {"event": [], "cognition": [], "plan": []}
    counts = dict.fromkeys(latencies, 0)
    event_stages = {}
    rss_peak = None
    def sample_memory(frame):
        nonlocal rss_peak
        values = {"ui":proc_memory()["rss_kib"], "coordinator":frame.coordinator_rss_kib,
                  "ebe":frame.ebe_rss_kib,"fpe":frame.fpe_rss_kib}
        if all(v is not None for v in values.values()):
            total = sum(values.values())
            if rss_peak is None or total > rss_peak['sum_rss_kib']:
                rss_peak = {"sum_rss_kib":total,"component_rss_kib":values}
    sample_memory(host.latest)
    queues_full = 0
    ui_intervals = []
    ui_busy = 0
    start = time.perf_counter()
    last_ui = None
    next_ui = start
    missed_ui_deadlines = 0
    ui_period = 1/args.ui_hz
    due = dict.fromkeys(latencies, start)
    interval = {"event": args.event_interval, "cognition": 1/args.cognition_hz,
                "plan": 1/args.plan_hz}
    try:
        while counts["event"] < args.events:
            now = time.perf_counter()
            for key, (future, submitted) in list(pending.items()):
                if future.done():
                    frame = future.result()
                    sample_memory(frame)
                    latencies[key].append((now-submitted)*1000)
                    counts[key] += 1
                    del pending[key]
                    if key == "event":
                        revision, timing = host.last_event_timing
                        assert revision == frame.revision
                        for stage, ms in timing:
                            event_stages.setdefault(stage, []).append(ms)
                        print(f"Committed {frame.revision}/{args.events} | EBE evidence {frame.ebe_delivered}", flush=True)
            if counts["event"] >= args.events:
                break
            # The UI heartbeat only reads immutable published frames and never
            # calls an engine. Don't claim actual GPU/render FPS from this test.
            if now >= next_ui:
                if last_ui is not None:
                    ui_intervals.append((now-last_ui)*1000)
                last_ui = now
                missed = int((now-next_ui)/ui_period)
                missed_ui_deadlines += missed
                next_ui += (missed+1)*ui_period
                frame = host.latest
                assert frame.revision <= args.events
                ui_busy += int(host.pending > 0)
            for key in ("event", "cognition", "plan"):
                if key in pending or now < due[key]:
                    continue
                try:
                    if key == "event":
                        rev = counts[key]+1
                        ids = host.latest.fronts or host.latest.territories
                        target = ids[((rev-1)//2)%len(ids)]
                        prefix = "front" if host.latest.fronts else "territory"
                        kind = (("escalation" if rev%2 else "deescalation") if prefix=="front"
                                else ("weaken" if rev%2 else "strengthen"))
                        future=host.event({"id": f"host_event_{rev}", "event_type": f"{prefix}_{kind}",
                                           "target_id": target, "amount": .05, "source":"host_benchmark"})
                    elif key == "cognition":
                        future = host.cognition(.25)
                    else:
                        future = host.plan()
                    pending[key] = (future, time.perf_counter())
                    due[key] = now + interval[key]
                except asyncio.QueueFull:
                    queues_full += 1
            # Poll completion regularly even if the UI cadence is lower.
            await asyncio.sleep(min(max(0, next_ui-time.perf_counter()), .005))
        # Accepted commands are never dropped; drain any final periodic work.
        for key, (future, submitted) in pending.items():
            sample_memory(await future)
            counts[key] += 1
            latencies[key].append((time.perf_counter()-submitted)*1000)
        elapsed = time.perf_counter()-start
        frame = host.latest
        assert frame.revision == args.events and frame.fpe_updates <= counts["plan"]*host.config["budget"]
        assert frame.sequence == sum(counts.values())
        assert frame.ebe_delivered > 0, "no evidence delivered; use more agents"
        assert frame.fpe_tick == counts["plan"]-1
        assert frame.ebe_tick == counts["cognition"]*.25
        assert host.plan_transfers == args.events+1
        assert all(len(v) == args.events for v in event_stages.values())
        report = {"schema":1, "result":"pass", "execution":args.execution,
                  "profile": {k:host.config[k] for k in ("cols","rows","seed","agents","budget","expanded")},
                  "event_stage_ms":{k:stats(v,"cpu" if k.endswith("_cpu") else "wall") for k,v in event_stages.items()}, "startup_seconds":round(startup,3),
                  "elapsed_seconds":round(elapsed,3), "revision":frame.revision,
                  "world_fingerprint":frame.world_fingerprint,
                  "command_counts":counts, "ebe_delivered":frame.ebe_delivered,
                  "fpe_updates":frame.fpe_updates, "max_pending":host.max_pending,
                  "queue_full_retries":queues_full, "ui_heartbeats_while_pending":ui_busy,
                  "ui_target_hz":args.ui_hz, "missed_ui_deadlines":missed_ui_deadlines,
                  "heartbeat_interval_ms":stats(ui_intervals,"wall") if ui_intervals else None,
                  "submit_to_observe_ms":{k:stats(v,"wall") for k,v in latencies.items() if v},
                  "plan_bytes":len(frame.plan_json.encode("utf-8")),
                  "plan_transfers":host.plan_transfers,
                  "plan_payload_bytes":host.plan_payload_bytes,
                  "memory_peak_sampled":rss_peak,
                  "limitations":["Synthetic UI heartbeat, no graphics, GPU, or actual FPS.",
                                 "Periodic commands wait in FIFO behind authoritative events.",
                                 "Reported command latency includes queueing, worker IPC and polling.",
                                 "RSS sums sampled at completed commands may double-count shared pages and miss transient peaks.",
                                 "This benchmark does not exercise checkpoint/restore or graphics."]}
        args.report.parent.mkdir(parents=True,exist_ok=True)
        args.report.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
        print("HOST PASS | revision",frame.revision,"|",round(elapsed,3),"s | max pending",host.max_pending)
        print(json.dumps(report,indent=2))
        return report
    finally:
        await host.close()
        # Consume exceptions from commands accepted before a failure.
        for future,_ in pending.values():
            if future.done() and not future.cancelled():
                future.exception()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--execution",choices=("pipeline","reference"),default="pipeline")
    p.add_argument("--events",type=int,default=6)
    p.add_argument("--agents",type=int,default=30)
    p.add_argument("--cols",type=int,default=6)
    p.add_argument("--rows",type=int,default=5)
    p.add_argument("--seed",type=int,default=7301)
    p.add_argument("--budget",type=int,default=3)
    p.add_argument("--expanded",type=int,default=2)
    p.add_argument("--capacity",type=int,default=4)
    p.add_argument("--event-interval",type=float,default=.3)
    p.add_argument("--cognition-hz",type=float,default=4)
    p.add_argument("--plan-hz",type=float,default=10)
    p.add_argument("--ui-hz",type=float,default=60)
    p.add_argument("--timeout",type=int,default=120)
    p.add_argument("--lua")
    p.add_argument("--node",default="node")
    p.add_argument("--report",type=Path,default=ROOT/"reports/host-benchmark.json")
    args=p.parse_args()
    if not 1<=args.events<=60 or not 1<=args.agents<=256 or not 3<=args.capacity<=64:
        p.error("events 1..60, agents 1..256, capacity 3..64")
    if not (2<=args.cols<=12 and 2<=args.rows<=12 and 0<=args.seed<=2**31-1
            and 1<=args.budget<=144 and 0<=args.expanded<=args.cols*args.rows):
        p.error("cols/rows 2..12, seed 0..2^31-1, budget 1..144, expanded 0..cols*rows")
    for name in ("event_interval","cognition_hz","plan_hz","ui_hz"):
        if not .01<=getattr(args,name)<=120:
            p.error(name+" must be between .01 and 120")
    asyncio.run(run(args))


if __name__=="__main__":
    main()
