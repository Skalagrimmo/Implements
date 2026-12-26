#!/usr/bin/env python3
"""Private process coordinator: all engine calls occur outside the UI process."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from bench_runtime import ROOT, EBE, FPE, resolve_lua
from host_checkpoint import CONFIG_KEYS, MAX_BYTES, decode, read_checkpoint, write_checkpoint
from pixelgen.runtime_api import (apply_event, ebe_runtime_bundle, export_lua,
                                  generate_semantic_world, initialize_state,
                                  load_runtime_profile, replay_events, world_fingerprint)
from pixelgen.serialization import to_plain
from fpe.bridge import build_projection, _build_projection, pixelgen_world_fingerprint, write_json
from pixelgen.world_state import apply_world_event
from pixelgen.world_state_integrity import _validate_world_state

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

        self.pending = False

    def submit(self, message):
        if self.pending:
            raise RuntimeError("resident request already pending")
        send(self.proc.stdin, message)
        self.pending = True

    def receive(self):
        if not self.pending:
            raise RuntimeError("no pending resident request")
        line = self.proc.stdout.readline(MAX_LINE + 1)
        if not line.endswith("\n") or len(line) > MAX_LINE:
            raise RuntimeError("resident worker exited or returned an invalid frame")
        reply = json.loads(line)
        if not isinstance(reply, dict):
            raise RuntimeError("invalid resident reply")
        self.pending = False
        return reply

    def request(self, message):
        self.submit(message)
        return self.receive()

    def close(self, graceful=False):
        try:
            if self.proc.poll() is None:
                if self.pending:
                    # A partial handoff must not wait on a potentially full
                    # stdout pipe; discard the private resident immediately.
                    self.proc.kill()
                elif graceful:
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
        self.ebe_save = directory / "ebe-snapshot.json"
        self.fpe_save = directory / "fpe-snapshot.json"
        self.ebe = self.fpe = None
        self.world = None
        self.sequence = 0

    def prepare_bundle(self, state, since):
        export_lua(ebe_runtime_bundle(self.world, state, since_revision=since),
                   self.bundle_path)

    def prepare_projection(self, state):
        plain = to_plain(state)
        projection = (build_projection(self.plain_world, plain) if self.reference
                      else _build_projection(self.plain_world, plain, self.world_fp))
        write_json(projection, self.projection_path)

    def prepare(self, state, since):
        self.prepare_bundle(state, since)
        self.prepare_projection(state)

    def pair(self, ebe_command, fpe_command):
        if self.reference:
            return self.ebe.request(ebe_command), self.fpe.request(fpe_command)
        self.ebe.submit(ebe_command)
        self.fpe.submit(fpe_command)
        return self.ebe.receive(), self.fpe.receive()

    def apply(self, event):
        if self.reference:
            return apply_event(self.world, self.state, event)
        # Static world is generated here, kept private and never mutated by
        # the host. Hash the two representations once, verify equality on init.
        candidate = apply_world_event(self.world, self.state, event,
                                      source_fingerprint=self.world_fp)
        errors = _validate_world_state(self.world, candidate, self.world_fp)
        if errors:
            raise RuntimeError("runtime event produced invalid state: " + "; ".join(errors[:20]))
        return candidate

    def event(self, event):
        start = time.perf_counter()
        prior = self.state["clock"]["revision"]
        candidate = self.apply(event)
        applied = time.perf_counter()
        self.prepare_bundle(candidate, prior)
        bundled = time.perf_counter()
        ebe_cmd = {"op": "event", "path": self.bundle_path}
        fpe_cmd = {"op": "event", "path": self.projection_path}
        # EBE can start while Python builds the independent FPE projection.
        # No next command or new frame is allowed before BOTH acknowledgements.
        if not self.reference:
            self.ebe.submit(ebe_cmd)
        self.prepare_projection(candidate)
        projected = time.perf_counter()
        if self.reference:
            self.ep, self.fp = self.pair(ebe_cmd, fpe_cmd)
        else:
            self.fpe.submit(fpe_cmd)
            self.ep, self.fp = self.ebe.receive(), self.fpe.receive()
        if self.ep["revision"] != prior+1 or self.fp["revision"] != prior+1:
            raise RuntimeError("inconsistent engine revisions")
        self.state = candidate
        done = time.perf_counter()
        self.event_timing_ms = {
            "apply": (applied-start)*1000,
            "bundle": (bundled-applied)*1000,
            "projection": (projected-bundled)*1000,
            "handoff_wait": (done-projected)*1000,
            "total": (done-start)*1000,
            **self.ep["event_timing_ms"],
            **self.fp["event_timing_ms"],
        }

    def frame(self, include_plan=False):
        revision = self.state["clock"]["revision"]
        if not (self.ep["revision"] == self.fp["revision"] == revision):
            raise RuntimeError("inconsistent engine revisions")
        return {"sequence": self.sequence, "revision": revision,
                "world_fingerprint": self.world_fp,
                "ebe_tick": self.ep["tick"], "ebe_delivered": self.ep["delivered"],
                "ebe_memories": self.ep["memories"], "fpe_tick": self.fp["tick"],
                "fpe_updates": self.fp["updates"],
                **({"plan_json": self.fp["plan_json"]} if include_plan else {}),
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
        self.config = {k: c[k] for k in CONFIG_KEYS}
        self.reference = c.get("execution", "pipeline") == "reference"
        saved = read_checkpoint(c["restore_from"]) if c.get("restore_from") else None
        if saved is not None and saved["config"] != self.config:
            raise ValueError("checkpoint config does not match host configuration")
        self.world = generate_semantic_world(load_runtime_profile(), c["seed"], c["cols"], c["rows"])
        self.plain_world = to_plain(self.world)
        self.world_fp = world_fingerprint(self.world)
        if pixelgen_world_fingerprint(self.plain_world) != self.world_fp:
            raise RuntimeError("PixelGen/FPE world identity mismatch")
        if saved is None:
            self.state = initialize_state(self.world)
        else:
            if saved["world_fingerprint"] != self.world_fp:
                raise ValueError("checkpoint world fingerprint mismatch")
            self.state = replay_events(self.world, saved["state"]["event_log"])
            if to_plain(self.state) != saved["state"] or self.state["clock"]["revision"] != saved["revision"]:
                raise ValueError("checkpoint PixelGen replay mismatch")
            self.sequence = saved["sequence"]
        self.prepare(self.state, 0)
        self.ebe = Resident([lua, str(ROOT / "tools/host_ebe.lua"), str(EBE)])
        self.fpe = Resident([node, str(ROOT / "tools/host_fpe.js"), str(FPE)])
        if saved is None:
            self.ep, self.fp = self.pair(
                {"op": "init", "path": self.bundle_path,
                 **{k: c[k] for k in ("cols", "rows", "agents", "seed")}},
                {"op": "init", "path": self.projection_path,
                 **{k: c[k] for k in ("budget", "expanded")}})
        else:
            self.ebe_save.write_text(saved["ebe_snapshot"],encoding="utf-8")
            write_json(saved["fpe_snapshot"],self.fpe_save)
            self.ep, self.fp = self.pair(
                {"op": "restore", "path": str(self.ebe_save),
                 "bundle": self.bundle_path, "revision": saved["revision"],
                 "delivered": saved["ebe_delivered"], "seed": c["seed"],
                 "agents": c["agents"]},
                {"op": "restore", "path": str(self.fpe_save),
                 "projection": self.projection_path, "budget": c["budget"],
                 "updates": saved["fpe_updates"]})
        return self.frame(include_plan=True)

    @staticmethod
    def read_snapshot(path):
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES+1)
        if len(data) > MAX_BYTES:
            raise ValueError("engine snapshot is too large")
        return data.decode("utf-8")

    def checkpoint(self, path):
        # The FIFO is at a complete command boundary and only this process can
        # mutate any runtime. All three snapshots refer to the same revision.
        self.ep, self.fp = self.pair({"op":"checkpoint","path":str(self.ebe_save)},
                                     {"op":"checkpoint","path":str(self.fpe_save)})
        self.frame()  # verify revision agreement before replacing the save
        payload = {"config":self.config,"world_fingerprint":self.world_fp,
                   "sequence":self.sequence+1,"revision":self.state["clock"]["revision"],
                   "state":to_plain(self.state),"ebe_snapshot":self.read_snapshot(self.ebe_save),
                   "fpe_snapshot":decode(self.read_snapshot(self.fpe_save)),
                   "ebe_delivered":self.ep["delivered"],"fpe_updates":self.fp["updates"]}
        write_checkpoint(path,payload)

    def run(self, c):
        op = c["op"]
        if op == "init":
            return self.initialize(c)
        if self.world is None:
            raise RuntimeError("host is not initialized")
        if op == "event":
            self.event(c["event"])
        elif op == "cognition":
            self.ep = self.ebe.request({"op": op, "hours": c["hours"]})
        elif op == "plan":
            self.fp = self.fpe.request({"op": op})
        elif op == "checkpoint":
            self.checkpoint(c["path"])
        else:
            raise RuntimeError("unknown host command")
        self.sequence += 1
        return self.frame(include_plan=op=="event")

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
            frame = coordinator.run(command)
            reply = {"ok": True, "frame": frame}
            if command["op"] == "event":
                reply["event_timing_ms"] = coordinator.event_timing_ms
            send(sys.stdout, reply)
    except (Exception, SystemExit) as exc:
        # Do not attempt to continue after an uncertain/partial handoff.
        send(sys.stdout, {"ok": False, "error": str(exc)})
        return 1
    finally:
        coordinator.close(graceful)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
