#!/usr/bin/env python3
"""Fixed-work three-engine scaling benchmark for constrained devices."""
from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
from contextlib import suppress
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re
import tempfile
import time

from async_host import AsyncHost, ROOT
from bench_runtime import proc_memory, stats
from host_checkpoint import canonical, read_checkpoint


@dataclass(frozen=True)
class Profile:
    cols: int
    rows: int
    agents: int

    @property
    def name(self):
        return f"{self.cols}x{self.rows}:{self.agents}"


def profile_arg(value):
    match = re.fullmatch(r"([0-9]+)x([0-9]+):([0-9]+)", value)
    if not match:
        raise argparse.ArgumentTypeError("profile must be COLSxROWS:AGENTS, e.g. 6x5:200")
    p = Profile(*(int(x) for x in match.groups()))
    if not (2 <= p.cols <= 12 and 2 <= p.rows <= 12 and 1 <= p.agents <= 256):
        raise argparse.ArgumentTypeError("cols/rows 2..12, agents 1..256")
    return p


PRESETS = {
    "npc": (Profile(6, 5, 30), Profile(6, 5, 100), Profile(6, 5, 200)),
    "world": (Profile(6, 5, 100), Profile(8, 6, 100), Profile(10, 8, 100)),
}


def rss_sample(frame):
    values = {"ui": proc_memory()["rss_kib"], "coordinator": frame.coordinator_rss_kib,
              "ebe": frame.ebe_rss_kib, "fpe": frame.fpe_rss_kib}
    if any(v is None for v in values.values()):
        return None
    return {"sum_rss_kib": sum(values.values()), "component_rss_kib": values}


class Heartbeat:
    """Synthetic UI deadline sampling; never generates simulation commands."""
    def __init__(self, host, hz):
        self.host = host
        self.period = 1 / hz
        self.hz = hz
        self.intervals = []
        self.busy = self.missed = self.count = 0

    async def run(self):
        deadline = time.perf_counter()
        last = None
        while True:
            await asyncio.sleep(max(0, deadline-time.perf_counter()))
            now = time.perf_counter()
            if last is not None:
                self.intervals.append((now-last)*1000)
            last = now
            self.count += 1
            self.busy += int(self.host.pending > 0)
            missed = max(0, int((now-deadline)/self.period))
            self.missed += missed
            deadline += (missed+1)*self.period
            # Only inspect the last coherent frame, just as a UI would.
            assert self.host.latest is not None

    def report(self):
        return {"target_hz": self.hz, "heartbeats": self.count,
                "while_pending": self.busy, "missed_deadlines": self.missed,
                "interval_ms": stats(self.intervals, "wall") if self.intervals else None}


def event_for(frame, i, prefix="scale"):
    # Equal fixed trace for all agent counts of the same world; use both front
    # and territory mutations. A world with no fronts still has a valid trace.
    front = bool(frame.fronts) and i % 4 < 2
    ids = frame.fronts if front else frame.territories
    if not ids:
        raise RuntimeError("generated world has no event targets")
    kind = (("front_escalation" if i % 2 == 0 else "front_deescalation") if front
            else ("territory_alert" if i % 2 == 0 else "territory_strengthen"))
    return {"id": f"{prefix}_{i+1}", "event_type": kind,
            "target_id": ids[(i//2) % len(ids)], "amount": .05, "source": "scale_benchmark"}


def semantic(frame):
    return {k: v for k, v in asdict(frame).items() if not k.endswith("_rss_kib")}


def verify_save(path, frame, profile):
    saved = read_checkpoint(path)
    assert saved["revision"] == frame.revision and saved["sequence"] == frame.sequence
    assert saved["world_fingerprint"] == frame.world_fingerprint
    assert saved["ebe_delivered"] == frame.ebe_delivered
    assert saved["fpe_updates"] == frame.fpe_updates
    assert saved["config"]["agents"] == profile.agents
    # Count actual persisted NPCs and clusters, not merely CLI options.
    ebe = json.loads(saved["ebe_snapshot"])
    fpe = saved["fpe_snapshot"]
    assert set(ebe["agents"]) == {f"npc_{i:03d}" for i in range(1, profile.agents+1)}
    assert len(fpe["projection"]["clusters"]) == profile.cols*profile.rows
    assert ebe["tick"] == frame.ebe_tick and fpe["clock"]["last_tick"] == frame.fpe_tick
    return {"bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "agents_verified": len(ebe["agents"]), "clusters_verified": len(fpe["projection"]["clusters"]),
            "pixelgen_state_sha256": hashlib.sha256(canonical(saved["state"])).hexdigest()}


async def continue_run(host, path, event_index):
    await host.event(event_for(host.latest, event_index, "scale_resume"))
    await host.cognition(.25)
    await host.plan()
    return await host.checkpoint(path)


async def run_profile(p, args, verify_restore=False):
    config = dict(**asdict(p), seed=args.seed, budget=args.budget, expanded=2,
                  capacity=3, timeout=args.timeout, lua=args.lua, node=args.node)
    print(f"Scale profile {p.name} | {args.events} fixed cycles", flush=True)
    with tempfile.TemporaryDirectory(prefix="implements-scale-") as directory:
        root = Path(directory)
        save = root / "base.json"
        start = time.perf_counter()
        async with AsyncHost(**config) as host:
            startup = time.perf_counter()-start
            timings = defaultdict(list)
            stages = defaultdict(list)
            events = []
            rss_peak = rss_sample(host.latest)
            startup_rss = rss_peak

            def sample(frame):
                nonlocal rss_peak
                value = rss_sample(frame)
                if value is not None and (rss_peak is None or value["sum_rss_kib"] > rss_peak["sum_rss_kib"]):
                    rss_peak = value

            async def measure(key, submit):
                assert host.pending == 0
                t = time.perf_counter()
                frame = await submit()
                timings[key].append((time.perf_counter()-t)*1000)
                sample(frame)
                return frame

            heartbeat = Heartbeat(host, args.ui_hz)
            beat_task = asyncio.create_task(heartbeat.run())
            start = time.perf_counter()
            try:
                for i in range(args.events):
                    event = event_for(host.latest, i)
                    events.append(event)
                    frame = await measure("event", lambda: host.event(event))
                    revision, timing = host.last_event_timing
                    assert revision == frame.revision == i+1
                    for name, value in timing:
                        stages[name].append(value)
                    await measure("cognition_after_event", lambda: host.cognition(.25))
                    await measure("plan_after_event", host.plan)
                    await measure("cognition_quiet", lambda: host.cognition(.25))
                    await measure("plan_steady", host.plan)
                # A separate deterministic burst verifies bounded queue pressure
                # without contaminating the isolated command timing series.
                prior = host.latest
                burst_start = time.perf_counter()
                event = event_for(prior, args.events, "scale_burst")
                events.append(event)
                pending = [host.event(event), host.cognition(.25), host.plan()]
                assert host.pending == 3 and host.latest is prior
                try:
                    host.plan()
                except asyncio.QueueFull:
                    pass
                else:
                    raise AssertionError("queue accepted a fourth command")
                frames = await asyncio.gather(*pending, return_exceptions=True)
                burst_ms = (time.perf_counter()-burst_start)*1000
                for result in frames:
                    if isinstance(result, BaseException):
                        raise result
                    sample(result)
                assert [f.sequence for f in frames] == list(range(prior.sequence+1, prior.sequence+4))
                assert all(f.revision == prior.revision+1 for f in frames)
                trace_elapsed = time.perf_counter()-start
            finally:
                beat_task.cancel()
                with suppress(asyncio.CancelledError):
                    await beat_task

            frame = host.latest
            expected = {"event": args.events+1, "cognition": 2*args.events+1, "plan": 2*args.events+1}
            assert frame.sequence == sum(expected.values()) and frame.revision == expected["event"]
            assert frame.ebe_tick == .25*expected["cognition"]
            assert frame.fpe_tick == expected["plan"]-1
            assert frame.fpe_updates <= expected["plan"]*args.budget
            assert host.pending == 0 and host.max_pending == 3
            assert host.plan_transfers == expected["event"]+1
            assert frame.ebe_delivered > 0, "no observations delivered; increase agents or events"
            assert all(len(v)==args.events for v in timings.values())
            assert all(len(v)==args.events for v in stages.values())
            final_rss = rss_sample(frame)
            trace_peak = rss_peak
            t = time.perf_counter()
            checkpoint = await host.checkpoint(save)
            checkpoint_ms = (time.perf_counter()-t)*1000
            checkpoint_rss = rss_sample(checkpoint)
            save_info = verify_save(save, checkpoint, p)

            report = {"profile": p.name, **asdict(p), "result": "pass",
                      "world_fingerprint": frame.world_fingerprint,
                      "event_trace_sha256": hashlib.sha256(canonical(events)).hexdigest(),
                      "startup_seconds": round(startup,3), "trace_seconds": round(trace_elapsed,3),
                      "command_counts": expected, "revision": frame.revision, "sequence": frame.sequence,
                      "ebe_delivered": frame.ebe_delivered, "ebe_memories": frame.ebe_memories,
                      "fpe_updates": frame.fpe_updates, "max_pending": host.max_pending,
                      "isolated_ms": {k: stats(v,"wall") for k,v in timings.items()},
                      "event_stage_ms": {k: stats(v,"cpu" if k.endswith("_cpu") else "wall") for k,v in stages.items()},
                      "burst": {"commands": 3, "rejected_overflow": 1, "elapsed_ms": round(burst_ms,3)},
                      "ui": heartbeat.report(),
                      "plan_transfers": host.plan_transfers, "plan_payload_bytes": host.plan_payload_bytes,
                      "last_plan_bytes": len(frame.plan_json.encode("utf-8")),
                      "memory": {"startup": startup_rss, "trace_peak_sampled": trace_peak,
                                 "trace_final": final_rss, "checkpoint": checkpoint_rss},
                      "checkpoint": {**save_info, "write_ms": round(checkpoint_ms,3)},
                      "restore": {"tested": False}}
            if verify_restore:
                reference = root / "reference.json"
                ref_frame = await continue_run(host, reference, args.events+1)
        if verify_restore:
            resumed = root / "resumed.json"
            start = time.perf_counter()
            async with AsyncHost(restore_from=save, **config) as restored:
                restore_ms = (time.perf_counter()-start)*1000
                assert semantic(restored.latest) == semantic(checkpoint)
                new_frame = await continue_run(restored, resumed, args.events+1)
            assert semantic(new_frame) == semantic(ref_frame)
            assert resumed.read_bytes() == reference.read_bytes(), "non-identical continuation"
            report["restore"] = {"tested": True, "startup_ms": round(restore_ms,3),
                                 "exact_continuation": True,
                                 "continuation_sha256": hashlib.sha256(resumed.read_bytes()).hexdigest()}
        print(f"SCALE PASS | {p.name} | {report['trace_seconds']:.3f} s | revision {frame.revision}", flush=True)
        return report


def write_report(path, result):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Preserve earlier complete profiles if a later profile fails.
    pending = path.with_name(path.name+".tmp")
    pending.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    pending.replace(path)


async def run(args):
    profiles = args.profile or list(PRESETS[args.axis])
    result = {"schema": 1, "result": "running", "seed": args.seed, "budget": args.budget,
              "fixed_cycles": args.events, "profile_order": [p.name for p in profiles], "profiles": [],
              "limitations": ["Same fixed command sequence across all profiles; wall-clock cadences are not used.",
                              "Isolated command latency includes IPC; one separate burst exercises backpressure.",
                              "Synthetic heartbeat, not graphical FPS. Timings are single runs, not hard performance guarantees.",
                              "RSS sums sampled at command boundaries may double-count shared pages or miss peaks; "
                              "the same client process is reused for profiles.",
                              "Checkpoint verification is outside trace timing; optional exact restore is only for the final profile."]}
    write_report(args.report, result)
    for i, p in enumerate(profiles):
        try:
            profile = await run_profile(p, args, args.verify_restore and i == len(profiles)-1)
            for previous in result["profiles"]:
                if (previous["cols"],previous["rows"]) == (p.cols,p.rows):
                    assert previous["world_fingerprint"] == profile["world_fingerprint"]
                    assert previous["event_trace_sha256"] == profile["event_trace_sha256"]
                    assert previous["checkpoint"]["pixelgen_state_sha256"] == profile["checkpoint"]["pixelgen_state_sha256"]
            result["profiles"].append(profile)
            write_report(args.report, result)
        except Exception as exc:
            result["profiles"].append({"profile": p.name, **asdict(p), "result": "fail",
                                       "error": f"{type(exc).__name__}: {exc}"})
            result["result"] = "fail"
            write_report(args.report, result)
            print(json.dumps(result,indent=2))
            return 1
    result["result"] = "pass"
    write_report(args.report, result)
    print("\nProfile          Start s  Trace s   Event50   Think50   Plan50   RSS MiB  Save KiB")
    for p in result["profiles"]:
        a=p["isolated_ms"]
        m=p["memory"]["trace_peak_sampled"]
        rss=f"{m['sum_rss_kib']/1024:8.1f}" if m else "       -"
        print(f"{p['profile']:15s} {p['startup_seconds']:7.3f} {p['trace_seconds']:8.3f} "
              f"{a['event']['p50_ms']:9.2f} {a['cognition_quiet']['p50_ms']:9.2f} "
              f"{a['plan_steady']['p50_ms']:8.2f} {rss} {p['checkpoint']['bytes']/1024:9.1f}")
    print("Latency columns in ms. Report:", args.report)
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--axis", choices=tuple(PRESETS), default="npc")
    ap.add_argument("--profile", action="append", type=profile_arg,
                    help="repeat COLSxROWS:AGENTS to override the preset")
    ap.add_argument("--events", type=int, default=6, help="isolated cycles, plus one burst")
    ap.add_argument("--seed", type=int, default=7301)
    ap.add_argument("--budget", type=int, default=3)
    ap.add_argument("--ui-hz", type=int, default=60)
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--lua")
    ap.add_argument("--node", default="node")
    ap.add_argument("--verify-restore", action="store_true", help="exact continuation on last profile")
    ap.add_argument("--report", type=Path, default=ROOT/"reports/scale-benchmark.json")
    args=ap.parse_args()
    if not (1 <= args.events <= 30 and 0 <= args.seed <= 2**31-1 and 1 <= args.budget <= 144
            and 1 <= args.ui_hz <= 120 and 1 <= args.timeout <= 3600):
        ap.error("events 1..30, seed 0..2^31-1, budget 1..144, ui-hz 1..120, timeout 1..3600")
    if args.profile and len(args.profile) > 12:
        ap.error("at most 12 profiles per run")
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
