"""Envelope hardening and atomic replacement regression."""
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
import host_checkpoint as ck


def reject(path):
    try:
        ck.read_checkpoint(path)
    except (ValueError, TypeError):
        return
    raise AssertionError("invalid envelope accepted")


def main():
    payload={"config":dict(cols=6,rows=5,seed=7301,agents=30,budget=3,expanded=2),
             "world_fingerprint":"a"*64,"sequence":4,"revision":1,"state":{},
             "ebe_snapshot":"{}","fpe_snapshot":{},"ebe_delivered":4,"fpe_updates":3}
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"save.json"
        ck.write_checkpoint(path,payload)
        original=path.read_bytes()
        assert ck.read_checkpoint(path)==payload
        updated={**payload,"sequence":5}
        # A failed replace leaves the old checkpoint untouched and cleans the temp.
        with patch.object(ck.os,"replace",side_effect=OSError("simulated I/O failure")):
            try:
                ck.write_checkpoint(path,updated)
            except OSError:
                pass
            else:
                raise AssertionError("failed write accepted")
        assert path.read_bytes()==original and list(Path(tmp).iterdir())==[path]
        ck.write_checkpoint(path,updated)
        assert ck.read_checkpoint(path)==updated and list(Path(tmp).iterdir())==[path]
        obj=ck.envelope(payload)
        obj["payload"]={**payload,"sequence":6}
        path.write_text(json.dumps(obj))
        reject(path)
        for data in ('{"schema":1,"schema":2}', '{"bad":NaN}', '{"bad":Infinity}', '{}'):
            path.write_text(data)
            reject(path)
        for bad in ({**payload,"sequence":0},{**payload,"revision":True},
                    {**payload,"fpe_updates":-1},{**payload,"state":[]},
                    {**payload,"config":{"cols":6}}):
            ck.write_checkpoint(path,bad)
            reject(path)
        with patch.object(ck,"MAX_BYTES",8):
            reject(path)
    print("Checkpoint envelope PASS: atomic replacement, preserved old save, corrupt and malformed rejection")


if __name__=="__main__":
    main()
