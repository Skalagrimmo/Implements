#!/usr/bin/env python3
"""Headless, bounded runtime benchmark for the stable Implements stack."""
from __future__ import annotations
import argparse
from collections import defaultdict
import importlib.util
import json
import math
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
PX = ROOT / "pixelgen/pixelgen-v1.0.0-stable"
EBE = ROOT / "ebe/ebe-v1.0.0-stable"
FPE = ROOT / "fpe/fpe-v1.0.0-stable"
sys.path[:0] = [str(PX), str(FPE)]
sys.dont_write_bytecode = True

def run_text(command):
    try:
        return subprocess.check_output(command, cwd=ROOT, text=True, stderr=subprocess.DEVNULL, timeout=5).strip() or None
    except (OSError, subprocess.SubprocessError):
        return None

def proc_memory():
    result = {"rss_kib": None, "peak_rss_kib": None}
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            for key, label in (("rss_kib", "VmRSS:"), ("peak_rss_kib", "VmHWM:")):
                if line.startswith(label):
                    result[key] = int(line.split()[1])
    except (OSError, ValueError):
        pass
    return result

def stats(values, clock):
    if not values:
        raise ValueError("empty timing series")
    if any(not math.isfinite(x) or x < 0 for x in values):
        raise ValueError("non-finite or negative timing sample")
    ordered = sorted(values)
    return {"n": len(values), "clock": clock, "mean_ms": round(statistics.mean(values), 4),
            "p50_ms": round(statistics.median(values), 4),
            "p95_ms": round(ordered[math.ceil(.95 * len(values))-1], 4),
            "max_ms": round(ordered[-1], 4)}

def resolve_lua(explicit):
    spec = importlib.util.spec_from_file_location("lua_probe", EBE/"tools/pixelgen_action_roundtrip.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.resolve_lua(explicit)

def worker(command, output, timeout):
    start = time.perf_counter_ns()
    subprocess.run([str(x) for x in command], cwd=ROOT, check=True, timeout=timeout,
                   env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    elapsed = (time.perf_counter_ns() - start) / 1e6
    result = json.loads(output.read_text(encoding="utf-8"))
    result["process_wall_ms"] = round(elapsed, 4)
    return result

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cols", type=int, default=6)
    ap.add_argument("--rows", type=int, default=5)
    ap.add_argument("--seed", type=int, default=7301)
    ap.add_argument("--generations", type=int, default=2, help="cold generation plus warm generation(s)")
    ap.add_argument("--events", type=int, default=12)
    ap.add_argument("--agents", type=int, default=30)
    ap.add_argument("--ticks", type=int, default=120, help="steady FPE scheduler ticks before handoffs")
    ap.add_argument("--quiet-steps", type=int, default=24, help="EBE advances without new events")
    ap.add_argument("--budget", type=int, default=3)
    ap.add_argument("--expanded", type=int, default=2, help="number of expanded clusters, one detailed bud each")
    ap.add_argument("--lua")
    ap.add_argument("--node", default=os.environ.get("NODE", "node"))
    ap.add_argument("--timeout", type=int, default=300, help="per worker timeout in seconds")
    ap.add_argument("--report", type=Path, default=ROOT/"reports/runtime-benchmark.json")
    args = ap.parse_args()
    for name, lo, hi in (("cols", 2, 12), ("rows", 2, 12), ("generations", 1, 10),
                         ("events", 1, 60), ("agents", 1, 256), ("ticks", 1, 3000),
                         ("quiet_steps", 1, 300), ("budget", 1, 144), ("expanded", 0, args.cols*args.rows),
                         ("timeout", 1, 3600)):
        if not lo <= getattr(args, name) <= hi:
            ap.error(f"{name} must be in {lo}..{hi}")
    from pixelgen.runtime_api import (apply_event, ebe_runtime_bundle, export_lua,
        generate_semantic_world, initialize_state, load_runtime_profile, replay_events, world_fingerprint)
    from pixelgen.serialization import to_plain
    from fpe.bridge import build_projection, write_json
    lua = resolve_lua(args.lua)
    node = shutil.which(args.node)
    if not node:
        ap.error("Node.js not found; install nodejs or pass --node")
    print("Implements headless benchmark |", args.cols, "x", args.rows, "| agents", args.agents,
          "| events", args.events, "| FPE ticks", args.ticks, flush=True)
    py_raw = defaultdict(list)
    def timed(name, fn, *values, **kw):
        begin = time.perf_counter_ns()
        result = fn(*values, **kw)
        py_raw[name].append((time.perf_counter_ns()-begin)/1e6)
        return result
    start_all = time.perf_counter_ns()
    with tempfile.TemporaryDirectory(prefix="implements-bench-") as tmp:
        tmp = Path(tmp)
        profile = timed("pixelgen.profile_load", load_runtime_profile)
        world = timed("pixelgen.world_cold", generate_semantic_world, profile, args.seed, args.cols, args.rows)
        fp = world_fingerprint(world)
        for _ in range(args.generations - 1):
            again = timed("pixelgen.world_warm", generate_semantic_world, profile, args.seed, args.cols, args.rows)
            assert world_fingerprint(again) == fp, "world generation changed fingerprint"
            del again
        state = timed("pixelgen.state_initialize", initialize_state, world)
        plain_world = to_plain(world)
        front_ids, territory_ids = sorted(state["fronts"]), sorted(state["territories"])
        if not front_ids and not territory_ids:
            raise RuntimeError("chosen world has no event targets; try canonical seed 7301 / 6x5")
        # Fixture serialization and disk I/O are not part of the API latencies.
        projection = timed("bridge.projection_initial", build_projection, plain_world, to_plain(state))
        write_json(projection, tmp/"projection-000.json")
        bundle = timed("pixelgen.bundle_initial", ebe_runtime_bundle, world, state, since_revision=0)
        export_lua(bundle, tmp/"bundle-000.lua")
        print("World ready | fingerprint", fp[:12], flush=True)
        for rev in range(1, args.events + 1):
            if front_ids:
                target = front_ids[((rev-1)//2) % len(front_ids)]
                kind = "front_escalation" if rev % 2 else "front_deescalation"
            else:
                target = territory_ids[((rev-1)//2) % len(territory_ids)]
                kind = "territory_weaken" if rev % 2 else "territory_strengthen"
            state = timed("pixelgen.apply_event", apply_event, world, state,
                          {"id": f"bench_event_{rev}", "event_type": kind, "target_id": target,
                           "amount": .05, "source": "runtime_benchmark"})
            assert state["clock"]["revision"] == rev
            bundle = timed("pixelgen.bundle_incremental", ebe_runtime_bundle, world, state, since_revision=rev-1)
            assert len(bundle["events"]) == 1
            export_lua(bundle, tmp/f"bundle-{rev:03}.lua")
            projection = timed("bridge.projection_update", build_projection, plain_world, to_plain(state))
            assert projection["source"]["state_revision"] == rev
            write_json(projection, tmp/f"projection-{rev:03}.json")
            if rev % 4 == 0 or rev == args.events:
                print(f"Prepared revision {rev}/{args.events}", flush=True)
        replayed = timed("pixelgen.replay_check", replay_events, world, state["event_log"])
        assert replayed == state and world_fingerprint(world) == fp, "PixelGen replay or authority mismatch"
        del replayed
        py_memory = proc_memory()
        print("Benchmarking EBE agent updates...", flush=True)
        ebe = worker([lua, ROOT/"tools/bench_ebe.lua", EBE, tmp, args.cols, args.rows, args.agents,
                      args.events, args.quiet_steps, args.seed, tmp/"ebe-result.json"],
                     tmp/"ebe-result.json", args.timeout)
        print("Benchmarking FPE headless planner...", flush=True)
        fpe = worker([node, ROOT/"tools/bench_fpe.js", FPE, tmp, args.events, args.ticks, args.budget,
                      args.expanded, tmp/"fpe-result.json"], tmp/"fpe-result.json", args.timeout)
        assert ebe["observed_revisions"] == args.events
        assert fpe["final_revision"] == args.events
        assert ebe["restore_exact"] and fpe["restore_exact"] and fpe["budget_respected"]
        assert ebe["delivered_observations"] > 0, "benchmark did not deliver any evidence to NPCs"
        fixture_bytes = sum(p.stat().st_size for p in tmp.glob("bundle-*.lua")) + sum(
            p.stat().st_size for p in tmp.glob("projection-*.json"))
    timings = {name: stats(values, "wall") for name, values in py_raw.items()}
    for name, values in ebe.pop("samples_ms").items():
        timings[name] = stats(values, "cpu")
    for name, values in fpe.pop("samples_ms").items():
        timings[name] = stats(values, "wall")
    report = {"schema": 1, "result": "pass", "git_commit": run_text(["git","rev-parse","HEAD"]),
              "environment": {"device": run_text(["getprop","ro.product.model"]) if shutil.which("getprop") else None,
                              "android_release": run_text(["getprop","ro.build.version.release"]) if shutil.which("getprop") else None,
                              "machine": platform.machine(), "system": platform.system(), "python": platform.python_version(),
                              "cpu_count": os.cpu_count(), "lua": ebe["lua_version"], "node": fpe["node_version"]},
              "config": {k: getattr(args,k) for k in ("cols","rows","seed","generations","events","agents","ticks",
                                                          "quiet_steps","budget","expanded")},
              "world_fingerprint": fp, "final_revision": state["clock"]["revision"], "replay_exact": True,
              "elapsed_seconds": round((time.perf_counter_ns()-start_all)/1e9,3),
              "fixture_bytes": fixture_bytes, "timings": timings,
              "memory": {"python": py_memory, "ebe": ebe.pop("memory"), "fpe": fpe.pop("memory")},
              "ebe": ebe, "fpe": fpe,
              "limitations": ["Headless CPU runtime only; no GPU, renderer FPS, or host real-time pacing.",
                              "Lua os.clock reports CPU milliseconds; Python/Node use monotonic wall time.",
                              "Fixture I/O and process startup excluded from operation samples; workers run sequentially, not live concurrently.",
                              "Process memory includes interpreter and benchmark fixtures; do not sum independent peaks."]}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print("\nBENCHMARK PASS |", report["elapsed_seconds"], "s | revision", report["final_revision"],
          "| exact replay/restore |", fpe["updates_total"], "FPE updates")
    print(f"{'operation':34s} {'clock':4s} {'n':>5s} {'p50 ms':>10s} {'p95 ms':>10s} {'max ms':>10s}")
    for name, item in timings.items():
        print(f"{name:34s} {item['clock']:4s} {item['n']:5d} {item['p50_ms']:10.3f} {item['p95_ms']:10.3f} {item['max_ms']:10.3f}")
    print("MEMORY KiB:", json.dumps(report["memory"], separators=(",",":")))
    print("EBE delivered:", ebe["delivered_observations"], "| memories:", ebe["memory_entries"],
          "| FPE budget:", args.budget)
    print("Report:", args.report)
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError, AssertionError) as exc:
        print("BENCHMARK FAILED:", exc, file=sys.stderr)
        raise SystemExit(1)
