"""Small local asynchronous client for the Implements reference host.

Use from one asyncio event loop. Submit never waits for an engine; read latest
to draw the last coherent frame. Accepted commands are FIFO and never dropped.
"""
from __future__ import annotations
import asyncio
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import signal
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MAX_LINE = 8 * 1024 * 1024


class HostError(RuntimeError):
    pass


@dataclass(frozen=True)
class Frame:
    sequence: int
    revision: int
    world_fingerprint: str
    ebe_tick: float
    ebe_delivered: int
    ebe_memories: int
    fpe_tick: int
    fpe_updates: int
    plan_json: str
    coordinator_rss_kib: int | None
    ebe_rss_kib: int | None
    fpe_rss_kib: int | None
    fronts: tuple[str, ...]
    territories: tuple[str, ...]

    @classmethod
    def from_reply(cls, reply, previous=None):
        data = dict(reply)
        if "plan_json" not in data and previous is not None:
            data["plan_json"] = previous.plan_json
        data["fronts"] = tuple(data["fronts"])
        data["territories"] = tuple(data["territories"])
        return cls(**data)


class AsyncHost:
    def __init__(self, *, cols=6, rows=5, seed=7301, agents=30, budget=3,
                 expanded=2, capacity=4, timeout=120, lua=None, node="node", restore_from=None, execution="pipeline"):
        for name, value, lo, hi in (
            ("cols", cols, 2, 12), ("rows", rows, 2, 12),
            ("seed", seed, 0, 2**31-1), ("agents", agents, 1, 256),
            ("budget", budget, 1, 144), ("expanded", expanded, 0, cols*rows),
            ("capacity", capacity, 1, 64), ("timeout", timeout, 1, 3600),
        ):
            if type(value) is not int or not lo <= value <= hi:
                raise ValueError(f"{name} must be in {lo}..{hi}")
        if execution not in ("pipeline", "reference"):
            raise ValueError("execution must be pipeline or reference")
        self.config = dict(op="init", cols=cols, rows=rows, seed=seed, agents=agents,
                           budget=budget, expanded=expanded, lua=lua, node=node, execution=execution)
        if restore_from is not None:
            self.config["restore_from"] = os.path.abspath(os.fspath(restore_from))
        self.capacity = capacity
        self.timeout = timeout
        self.latest: Frame | None = None
        self.failure: HostError | None = None
        self.pending = 0
        self.max_pending = 0
        self.last_event_timing = None
        self.plan_transfers = 0
        self.plan_payload_bytes = 0
        self._queue = asyncio.Queue(maxsize=capacity)
        self._process = None
        self._task = None
        self._temp = None
        self._closed = False

    async def _exchange(self, payload):
        async def exchange():
            self._process.stdin.write(payload)
            await self._process.stdin.drain()
            line = await self._process.stdout.readline()
            if not line.endswith(b"\n"):
                raise HostError("coordinator exited or sent a partial reply")
            result = json.loads(line)
            if not result.get("ok"):
                raise HostError(result.get("error", "coordinator failed"))
            return result
        return await asyncio.wait_for(exchange(), self.timeout)

    @staticmethod
    def _encode(value):
        return (json.dumps(value, ensure_ascii=False, allow_nan=False,
                           separators=(",", ":")) + "\n").encode("utf-8")

    async def start(self):
        if self._process is not None or self._closed:
            raise HostError("host may only be started once")
        self._temp = tempfile.TemporaryDirectory(prefix="implements-host-")
        try:
            self._process = await asyncio.create_subprocess_exec(
                sys.executable, "-u", str(ROOT / "tools/host_worker.py"), self._temp.name,
                cwd=ROOT, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                limit=MAX_LINE, start_new_session=os.name == "posix",
                env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
            result = await self._exchange(self._encode(self.config))
            self.latest = Frame.from_reply(result["frame"])
            self.plan_transfers = 1
            self.plan_payload_bytes = len(self.latest.plan_json.encode("utf-8"))
            if self.config.get("restore_from") is None and (self.latest.revision != 0 or self.latest.sequence != 0):
                raise HostError("invalid initial revision")
            if not (0 <= self.latest.revision <= self.latest.sequence):
                raise HostError("invalid restored revision")
            self._task = asyncio.create_task(self._dispatch())
            return self.latest
        except BaseException:
            await self._terminate()
            self._closed = True
            self._cleanup_temp()
            raise

    def _submit(self, command):
        if self.failure:
            raise self.failure
        if self._task is None or self._closed:
            raise HostError("host is not running")
        if self.pending >= self.capacity:
            raise asyncio.QueueFull("host queue is full; retry later")
        payload = self._encode(command)
        if len(payload) > 16384:
            raise ValueError("command exceeds 16 KiB")
        future = asyncio.get_running_loop().create_future()
        self._queue.put_nowait((command["op"], payload, future))
        self.pending += 1
        self.max_pending = max(self.pending, self.max_pending)
        return future

    def event(self, event):
        if not isinstance(event, dict):
            raise TypeError("event must be a dictionary")
        return self._submit({"op": "event", "event": event})

    def cognition(self, hours=.25):
        if isinstance(hours, bool) or not isinstance(hours, (int, float)) or not math.isfinite(hours) or not 0 < hours <= 24:
            raise ValueError("cognition hours must be finite and in (0, 24]")
        return self._submit({"op": "cognition", "hours": hours})

    def plan(self):
        return self._submit({"op": "plan"})

    def checkpoint(self, path):
        """Atomically save after prior accepted commands; returns a frame Future."""
        return self._submit({"op": "checkpoint", "path": os.path.abspath(os.fspath(path))})

    async def _dispatch(self):
        while True:
            op, payload, future = await self._queue.get()
            try:
                result = await self._exchange(payload)
                previous = self.latest
                if op == "event" and "plan_json" not in result["frame"]:
                    raise HostError("authoritative event lacks its new plan")
                frame = Frame.from_reply(result["frame"], previous)
                if (frame.sequence != previous.sequence + 1 or
                    frame.revision != previous.revision + int(op == "event") or
                    frame.world_fingerprint != previous.world_fingerprint or
                    frame.fpe_tick != previous.fpe_tick + int(op == "plan") or
                    (op != "cognition" and frame.ebe_tick != previous.ebe_tick) or
                    (op == "cognition" and frame.ebe_tick <= previous.ebe_tick)):
                    raise HostError("incoherent frame from coordinator")
                if "plan_json" in result["frame"]:
                    self.plan_transfers += 1
                    self.plan_payload_bytes += len(frame.plan_json.encode("utf-8"))
                if op == "event":
                    self.last_event_timing = (frame.revision, tuple(sorted(result["event_timing_ms"].items())))
                self.latest = frame
                if not future.done():
                    future.set_result(frame)
            except Exception as exc:
                self.failure = HostError(str(exc) or type(exc).__name__)
                if not future.done():
                    future.set_exception(self.failure)
                # Keep the last valid frame. Uncertain commands are not retried.
                while not self._queue.empty():
                    _, _, queued = self._queue.get_nowait()
                    if not queued.done():
                        queued.set_exception(self.failure)
                    self.pending -= 1
                    self._queue.task_done()
                await self._terminate()
                return
            finally:
                self.pending -= 1
                self._queue.task_done()

    async def _terminate(self):
        p = self._process
        if p is None:
            return
        # On Termux/Linux the coordinator and both residents share a private
        # process group. Kill the entire group on a timeout/uncertain handoff.
        try:
            if os.name == "posix":
                os.killpg(p.pid, signal.SIGKILL)
            elif p.returncode is None:
                p.kill()
        except ProcessLookupError:
            pass
        await p.wait()

    def _cleanup_temp(self):
        if self._temp is not None:
            self._temp.cleanup()
            self._temp = None

    async def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            if self._task is not None:
                await self._queue.join()
                if not self._task.done():
                    self._task.cancel()
                try:
                    await self._task
                except asyncio.CancelledError:
                    pass
            if self._process is not None and self.failure is None and self._process.returncode is None:
                await self._exchange(self._encode({"op": "close"}))
                await asyncio.wait_for(self._process.wait(), self.timeout)
        finally:
            if self._process is not None and self._process.returncode is None:
                await self._terminate()
            self._cleanup_temp()

    async def __aenter__(self):
        await self.start()
        return self

    async def __aexit__(self, *_):
        await self.close()
