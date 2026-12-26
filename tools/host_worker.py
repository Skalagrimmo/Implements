#!/usr/bin/env python3
"""Private process coordinator: all engine calls occur outside the UI process."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from bench_runtime import ROOT, PX, EBE, FPE, resolve_lua
from pixelgen.runtime_api import (apply_event, ebe_runtime_bundle, export_lua,
                                  generate_semantic_world, initialize_state,
                                  load_runtime_profile, world_fingerprint)
from pixelgen.serialization import to_plain
from fpe.bridge import build_projection, write_json

MAX_LINE = 8 * 1024 * 1024


def send(stream, value):
    stream.write(json.dumps(value, ensure_ascii=False, allow_nan=False,
                            separators=(",", ":")) + "\n")
    stream.flush()


def rss_kib(pid):
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except (OSError, ValueError):
        pass
    return None


class Resident:
    def __init__(self, command):
        self.proc = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, text=True, encoding="utf-8",
                                     env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))

    def request(self, message):
        send(self.proc.stdin, message)
        line = self.proc.stdout.readline(MAX_LINE + 1)
        if not line.endswith("\n") or len(line) > MAX_LINE:
            raise RuntimeError("resident worker exited or returned an invalid frame")
        reply = json.loads(line)
        if not isinstance(reply, dict):
            raise RuntimeError("invalid resident reply")
        return reply

    def close(self, graceful=False):
        try:
            if graceful and self.proc.poll() is None:
                self.request({"op": "close"})
        finally:
            self.proc.stdin.close()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.proc.stdout.close()


class Coordinator:
    def __init__(self, directory):
        self.bundle_path = str(directory / "bundle.lua")
        self.projection_path = str(directory / "projection.json")
        self.ebe = self.fpe = None
        self.world = None
        self.sequence = 0

    def prepare(self, state, since):
        # A single bounded pair of scratch files is reused, only after both readers finish.
        export_lua(ebe_runtime_bundle(self.world, state, since_revision=since),
                   self.bundle_path)
        projection = build_projection(self.plain_world, to_plain(state))
        write_json(projection, self.projection_path)

    def frame(self):
        revision = self.state["clock"]["revision"]
        if not (self.ep["revision"] == self.fp["revision"] == revision):
            raise RuntimeError("inconsistent engine revisions")
        return {"sequence": self.sequence, "revision": revision,
                "world_fingerprint": self.world_fp,
                "ebe_tick": self.ep["tick"], "ebe_delivered": self.ep["delivered"],
                "ebe_memories": self.ep["memories"], "fpe_tick": self.fp["tick"],
                "fpe_updates": self.fp["updates"], "plan_json": self.fp["plan_json"],
                "coordinator_rss_kib": rss_kib(os.getpid()),
                "ebe_rss_kib": rss_kib(self.ebe.proc.pid),
                "fpe_rss_kib": rss_kib(self.fpe.proc.pid),
                "fronts": sorted(self.state["fronts"]),
                "territories": sorted(self.state["territories"])}

    def initialize(self, c):
        if self.world is not None:
            raise RuntimeError("already initialized")
        lua = resolve_lua(c.get("lua"))
        node = shutil.which(c["node"])
        if not node:
            raise RuntimeError("Node.js not found")
        self.world = generate_semantic_world(load_runtime_profile(), c["seed"], c["cols"], c["rows"])
        self.plain_world = to_plain(self.world)
        self.state = initialize_state(self.world)
        self.world_fp = world_fingerprint(self.world)
        self.prepare(self.state, 0)
        self.ebe = Resident([lua, str(ROOT / "tools/host_ebe.lua"), str(EBE)])
        self.fpe = Resident([node, str(ROOT / "tools/host_fpe.js"), str(FPE)])
        self.ep = self.ebe.request({"op": "init", "path": self.bundle_path,
                                   **{k: c[k] for k in ("cols", "rows", "agents", "seed")}})
        self.fp = self.fpe.request({"op": "init", "path": self.projection_path,
                                   **{k: c[k] for k in ("budget", "expanded")}})
        return self.frame()

    def run(self, c):
        op = c["op"]
        if op == "init":
            return self.initialize(c)
        if self.world is None:
            raise RuntimeError("host is not initialized")
        if op == "event":
            # PixelGen remains sole authoritative writer. No public frame is
            # released until both consumers acknowledge exactly this revision.
            prior = self.state["clock"]["revision"]
            candidate = apply_event(self.world, self.state, c["event"])
            self.prepare(candidate, prior)
            self.ep = self.ebe.request({"op": "event", "path": self.bundle_path})
            self.fp = self.fpe.request({"op": "event", "path": self.projection_path})
            self.state = candidate
        elif op == "cognition":
            self.ep = self.ebe.request({"op": op, "hours": c["hours"]})
        elif op == "plan":
            self.fp = self.fpe.request({"op": op})
        else:
            raise RuntimeError("unknown host command")
        self.sequence += 1
        return self.frame()

    def close(self, graceful=False):
        for resident in (self.fpe, self.ebe):
            if resident:
                try:
                    resident.close(graceful)
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                    print("resident cleanup:", exc, file=sys.stderr)


def main():
    if len(sys.argv) != 2:
        raise SystemExit("private worker requires scratch directory")
    coordinator = Coordinator(Path(sys.argv[1]))
    graceful = False
    try:
        while True:
            line = sys.stdin.readline(MAX_LINE + 1)
            if not line:
                break
            if not line.endswith("\n") or len(line) > MAX_LINE:
                raise RuntimeError("invalid host request frame")
            command = json.loads(line)
            if command.get("op") == "close":
                graceful = True
                coordinator.close(True)
                coordinator.ebe = coordinator.fpe = None
                send(sys.stdout, {"ok": True, "closed": True})
                break
            send(sys.stdout, {"ok": True, "frame": coordinator.run(command)})
    except (Exception, SystemExit) as exc:
        # Do not attempt to continue after an uncertain/partial handoff.
        send(sys.stdout, {"ok": False, "error": str(exc)})
        return 1
    finally:
        coordinator.close(graceful)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
