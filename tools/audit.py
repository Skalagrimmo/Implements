#!/usr/bin/env python3
"""Portable, dependency-free runtime audit for Implements (Python 3.9+).

Smoke runs sequentially: suitable for Termux. Full suites can take much longer.
No install, renderer, CDN access or network dependency is needed for the tests.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
PIXELGEN = ROOT / "pixelgen/pixelgen-v1.0.0-stable"
EBE = ROOT / "ebe/ebe-v1.0.0-stable"
FPE = ROOT / "fpe/fpe-v1.0.0-stable"
MIRROR = ROOT / "fpe-v1.0.0-stable"

def lua_executable(explicit):
    from importlib.util import spec_from_file_location, module_from_spec
    spec = spec_from_file_location("roundtrip", EBE / "tools/pixelgen_action_roundtrip.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.resolve_lua(explicit)

def check_mirror():
    # Compare checked-in code/data (not local Python caches). Neither copy is removed.
    if (ROOT / ".git").exists() and shutil.which("git"):
        listing = subprocess.check_output(
            ["git", "ls-files", "-z", "--", str(FPE.relative_to(ROOT)), str(MIRROR.relative_to(ROOT))],
            cwd=ROOT,
        ).decode("utf-8").split("\0")
        canonical = {Path(p).relative_to(FPE.relative_to(ROOT)) for p in listing if p.startswith(str(FPE.relative_to(ROOT)) + "/")}
        mirror = {Path(p).relative_to(MIRROR.relative_to(ROOT)) for p in listing if p.startswith(str(MIRROR.relative_to(ROOT)) + "/")}
    else:
        def files(directory):
            return {p.relative_to(directory) for p in directory.rglob("*")
                    if p.is_file() and "__pycache__" not in p.parts and ".pytest_cache" not in p.parts and not p.name.endswith(".pyc")}
        canonical, mirror = files(FPE), files(MIRROR)
    if not canonical or canonical != mirror:
        raise RuntimeError("FPE repo paths differ: " + str(sorted(str(p) for p in canonical ^ mirror)))
    for name in sorted(canonical):
        if (FPE / name).read_bytes() != (MIRROR / name).read_bytes():
            raise RuntimeError("FPE mirror differs: " + str(name))
    print("FPE mirror: PASS |", len(canonical), "identical files", flush=True)

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--suite", choices=["all", "pixelgen", "ebe", "fpe", "interop"], default="all")
    ap.add_argument("--mode", choices=["smoke", "full"], default="smoke")
    ap.add_argument("--lua", help="Lua executable; auto-detects common Termux/Linux names")
    ap.add_argument("--node", default=os.environ.get("NODE", "node"))
    ap.add_argument("--report", type=Path, help="optional JSON timing/result report")
    ap.add_argument("--timeout", type=int, default=600, help="per-command timeout in seconds")
    args = ap.parse_args()
    if args.timeout < 1:
        ap.error("--timeout must be positive")
    suites = ["interop", "pixelgen", "ebe", "fpe"] if args.suite == "all" else [args.suite]
    results = []
    full = args.mode == "full"
    py = sys.executable
    lua = None
    node = None
    started = time.monotonic()
    failed = False
    dependency_errors = {}
    blocked_suites = {}

    def run(label, command, cwd):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(cwd))
        begin = time.monotonic()
        print("\n== " + label + " ==", flush=True)
        try:
            p = subprocess.run([str(c) for c in command], cwd=cwd, env=env, timeout=args.timeout)
            code = p.returncode
        except subprocess.TimeoutExpired:
            print("TIMEOUT", file=sys.stderr, flush=True)
            code = 124
        except OSError as exc:
            print(str(exc), file=sys.stderr, flush=True)
            code = 127
        elapsed = round(time.monotonic() - begin, 3)
        results.append({"test": label, "exit_code": code, "elapsed_seconds": elapsed})
        print(f"{label}: {'PASS' if code == 0 else 'FAIL'} ({elapsed:.3f}s)", flush=True)

    # Discover dependencies independently; missing Lua or Node must not stop
    # unrelated suites from producing useful results on a constrained device.
    if "ebe" in suites or "interop" in suites:
        try:
            lua = lua_executable(args.lua)
        except (RuntimeError, OSError, SystemExit) as exc:
            dependency_errors["lua"] = str(exc)
    if "fpe" in suites or "interop" in suites:
        node = shutil.which(args.node)
        if not node:
            dependency_errors["node"] = "Node.js not found; Termux: pkg install nodejs-lts (or nodejs); or pass --node"
    requirements = {"pixelgen": (), "ebe": ("lua",), "fpe": ("node",), "interop": ("lua", "node")}
    for name, error in dependency_errors.items():
        print(f"{name}: {error}", file=sys.stderr, flush=True)
    try:
        for suite in suites:
            missing = [name for name in requirements[suite] if name in dependency_errors]
            if missing:
                blocked_suites[suite] = missing
                print(f"{suite}: BLOCKED (missing {', '.join(missing)}); continuing", flush=True)
                continue
            if suite == "pixelgen":
                run("PixelGen/runtime_fingerprint_fastpaths", [py, "tests/test_runtime_fingerprints.py"], ROOT)
                tests = ["test_v100.py", "test_v093.py"]
                if full:
                    tests += ["test_v091.py", "test_v092.py", "fuzz_v090.py", "fuzz_v091.py", "fuzz_v092.py", "fuzz_v093.py"]
                for name in tests:
                    run("PixelGen/" + name, [py, "tests/" + name], PIXELGEN)
            elif suite == "ebe":
                tests = ["smoke.lua", "hardening.lua", "renderer_forwarding.lua", "run_all.lua"]
                if full:
                    tests += ["fuzz_v090.lua", "fuzz_json_v090.lua", "fuzz_v100.lua", "soak_v100.lua"]
                for name in tests:
                    run("EBE/" + name, [lua, "tests/" + name, "."], EBE)
            elif suite == "fpe":
                for name in ["test_bridge.py", "test_validation.py", "test_cross_runtime_fingerprint.py", "test_fresh_process_determinism.py"]:
                    if not full and name in ("test_cross_runtime_fingerprint.py", "test_fresh_process_determinism.py"):
                        continue
                    run("FPE/" + name, [py, "tests/" + name], FPE)
                tests = ["test_web_core.js", "test_scheduler.js", "test_handoff.js", "test_public_api.js", "test_action_requests.js", "test_persistence.js", "test_rc_hardening.js", "test_v100_promotion.js", "test_owned_projection.js"]
                if full:
                    tests += ["fuzz_hierarchy.js", "fuzz_persistence.js", "fuzz_corruption.js", "stress_persistence.js", "stress_large_world.js"]
                for name in tests:
                    run("FPE/" + name, [node, "tests/" + name], FPE)
            elif suite == "interop":
                begin = time.monotonic()
                try:
                    check_mirror()
                    code = 0
                except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
                    print(str(exc), file=sys.stderr)
                    code = 1
                results.append({"test": "FPE/mirror", "exit_code": code, "elapsed_seconds": round(time.monotonic() - begin, 3)})
                run("PixelGen -> FPE bridge fuzz", [py, "tests/fuzz_bridge.py", "--pixelgen-root", PIXELGEN, "--worlds", "48" if full else "3"], FPE)
                with tempfile.TemporaryDirectory(prefix="implements-audit-") as tmp:
                    tmp = Path(tmp)
                    start_index = len(results)
                    run("EBE <-> PixelGen actual action", [py, "tools/pixelgen_action_roundtrip.py", "--ebe-root", EBE, "--pixelgen-root", PIXELGEN, "--lua", lua, "--projection-out", tmp], EBE)
                    if results[start_index]["exit_code"] == 0:
                        for stage in ("before", "after"):
                            run("PixelGen -> FPE " + stage, [py, "bridge_cli.py", "build", "--world", tmp/"world.json", "--state", tmp/(stage+".json"), "--out", tmp/(stage+".projection.json")], FPE)
                        if all(x["exit_code"] == 0 for x in results[start_index:]):
                            run("FPE handoff + intent + snapshot", [node, ROOT/"tools/stack_roundtrip.js", FPE, tmp/"before.projection.json", tmp/"after.projection.json"], ROOT)
    except (RuntimeError, OSError, SystemExit) as exc:
        print(str(exc), file=sys.stderr)
        failed = True
    failed = failed or bool(blocked_suites) or not results or any(x["exit_code"] != 0 for x in results)
    report = {
        "schema": 1, "suite": args.suite, "mode": args.mode,
        "python": sys.version.split()[0], "lua": Path(lua).name if lua else None,
        "node": Path(node).name if node else None,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "result": "fail" if failed else "pass", "tests": results,
        "dependency_errors": dependency_errors, "blocked_suites": blocked_suites,
    }
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2), flush=True)
    return 1 if failed else 0

if __name__ == "__main__":
    raise SystemExit(main())
