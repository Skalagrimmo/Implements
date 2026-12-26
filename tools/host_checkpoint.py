"""Bounded, checksummed, atomic host checkpoint envelope (local files only)."""
from __future__ import annotations
import hashlib
import hmac
import json
import os
from pathlib import Path
import tempfile

SCHEMA = "implements.host_checkpoint/1"
MAX_BYTES = 32 * 1024 * 1024
CONFIG_KEYS = ("cols", "rows", "seed", "agents", "budget", "expanded")


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def _reject_constant(value):
    raise ValueError("non-finite JSON constant: " + value)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key: " + key)
        result[key] = value
    return result


def decode(data):
    return json.loads(data, parse_constant=_reject_constant,
                      object_pairs_hook=_unique_object)


def envelope(payload):
    return {"schema": SCHEMA, "sha256": hashlib.sha256(canonical(payload)).hexdigest(),
            "payload": payload}


def read_checkpoint(path):
    with Path(path).open("rb") as stream:
        data = stream.read(MAX_BYTES+1)
    if len(data) > MAX_BYTES:
        raise ValueError("checkpoint exceeds 32 MiB")
    obj = decode(data)
    if not isinstance(obj, dict) or set(obj) != {"schema", "sha256", "payload"} or obj["schema"] != SCHEMA:
        raise ValueError("unsupported checkpoint envelope")
    payload = obj["payload"]
    if not isinstance(payload, dict) or not isinstance(obj["sha256"], str):
        raise ValueError("invalid checkpoint payload")
    if not hmac.compare_digest(obj["sha256"], hashlib.sha256(canonical(payload)).hexdigest()):
        raise ValueError("checkpoint checksum mismatch")
    required = {"config", "world_fingerprint", "sequence", "revision", "state",
                "ebe_snapshot", "fpe_snapshot", "ebe_delivered", "fpe_updates"}
    if set(payload) != required:
        raise ValueError("invalid checkpoint payload fields")
    if not isinstance(payload["config"], dict) or set(payload["config"]) != set(CONFIG_KEYS):
        raise ValueError("invalid checkpoint config")
    for key in CONFIG_KEYS:
        if type(payload["config"][key]) is not int:
            raise ValueError("invalid configuration value " + key)
    fp=payload["world_fingerprint"]
    if not isinstance(fp,str) or len(fp)!=64 or any(c not in "0123456789abcdef" for c in fp):
        raise ValueError("invalid world fingerprint")
    for key in ("sequence", "revision", "ebe_delivered", "fpe_updates"):
        if type(payload[key]) is not int or not 0 <= payload[key] <= 2**53-1:
            raise ValueError("invalid checkpoint counter " + key)
    if payload["sequence"] < payload["revision"]:
        raise ValueError("impossible checkpoint sequence")
    if not isinstance(payload["state"], dict) or not isinstance(payload["fpe_snapshot"], dict) or not isinstance(payload["ebe_snapshot"], str):
        raise ValueError("invalid engine snapshot types")
    return payload


def write_checkpoint(path, payload):
    """Replace a prior save only after all data has been written and synced."""
    path = Path(path)
    data = canonical(envelope(payload)) + b"\n"
    if len(data) > MAX_BYTES:
        raise ValueError("checkpoint exceeds 32 MiB")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix="."+path.name+".",
                                         suffix=".tmp", delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        if os.name == "posix":
            # Persist the rename on filesystems supporting directory fsync.
            fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
