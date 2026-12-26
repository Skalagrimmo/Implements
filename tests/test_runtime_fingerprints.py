"""Regression checks for the lossless fingerprint/serialization fast paths."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "pixelgen/pixelgen-v1.0.0-stable"),
                str(ROOT / "fpe/fpe-v1.0.0-stable")]

from pixelgen.fingerprint import canonical_json_bytes, normalized_world, world_fingerprint
from pixelgen.runtime_api import (apply_event, generate_semantic_world, initialize_state,
                                  load_runtime_profile, replay_events)
from pixelgen.serialization import to_plain
from pixelgen.world_state import state_fingerprint
from fpe.bridge import (BridgeError, build_projection, pixelgen_world_fingerprint,
                        projection_fingerprint, validate_projection)


def old_plain(value):
    """Pre-fast-path conversion, kept independent as a parity oracle."""
    if hasattr(value, "to_dict"):
        return old_plain(value.to_dict())
    if isinstance(value, dict):
        return {k: old_plain(v) for k, v in value.items() if not str(k).startswith("_")}
    if isinstance(value, (list, tuple)):
        return [old_plain(v) for v in value]
    if isinstance(value, set):
        return [old_plain(v) for v in sorted(value)]
    return value


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def old_world_bytes(value, include_visual=False):
    data = deepcopy(old_plain(value))
    data.pop("progression_simulation", None)
    if not include_visual:
        data.pop("visual_quality", None)
    data.pop("generator", None)
    data.pop("schema_versions", None)
    if isinstance(data.get("gameplay"), dict):
        data["gameplay"].pop("generator_version", None)
    return canonical(data)


def rejects(fn, expected=(ValueError, TypeError)):
    try:
        fn()
    except expected:
        return
    raise AssertionError("unexpected acceptance")


class CustomInt(int):
    def to_dict(self):
        return {"converted": int(self)}


def main():
    mixed = {"unicode": "Київ", "custom": CustomInt(7), "tuple": (1, 2.5, None, True),
             "set": {3, 1}, "_private": "omit", "items": [{"a": False}]}
    assert to_plain(mixed) == old_plain(mixed)
    plain = to_plain(mixed)
    plain["items"][0]["a"] = True
    assert mixed["items"][0]["a"] is False

    profile = load_runtime_profile()
    world = generate_semantic_world(profile, 7301, 6, 5)
    original = old_plain(world)
    for visual in (False, True):
        expected = old_world_bytes(world, visual)
        assert canonical_json_bytes(world, visual) == expected
        assert world_fingerprint(world, visual) == hashlib.sha256(expected).hexdigest()
    detached = normalized_world(world)
    detached["gameplay"]["audit_probe"] = True
    assert old_plain(world) == original
    fp = world_fingerprint(world)
    assert pixelgen_world_fingerprint(original) == fp
    assert old_plain(world) == original

    # Metadata stays excluded, but nested semantic edits must never hit a stale cache.
    diagnostic = deepcopy(original)
    diagnostic["generator"] = {"version": "audit-label"}
    diagnostic["gameplay"]["generator_version"] = "audit-label"
    diagnostic["visual_quality"] = {"changed": True}
    assert world_fingerprint(diagnostic) == fp == pixelgen_world_fingerprint(diagnostic)
    assert world_fingerprint(diagnostic, True) != world_fingerprint(world, True)
    assert diagnostic["gameplay"]["generator_version"] == "audit-label"
    invalid = deepcopy(original)
    invalid["gameplay"]["audit_probe"] = float("nan")
    rejects(lambda: world_fingerprint(invalid))
    rejects(lambda: pixelgen_world_fingerprint(invalid))

    state = initialize_state(world)
    base = deepcopy(state)
    fronts = sorted(state["fronts"])
    assert fronts
    for rev in range(1, 13):
        old = deepcopy(state)
        event = {"id": f"audit_{rev}", "event_type":
                 "front_escalation" if rev % 2 else "front_deescalation",
                 "target_id": fronts[((rev - 1) // 2) % len(fronts)], "amount": 0.05}
        next_state = apply_event(world, state, event)
        assert state == old and next_state["clock"]["revision"] == rev
        assert state_fingerprint(next_state) == digest(deepcopy(old_plain(next_state)))
        projection = build_projection(original, to_plain(next_state))
        reference = deepcopy(projection)
        reference.pop("projection_fingerprint")
        assert projection_fingerprint(projection) == digest(reference)
        assert projection["projection_fingerprint"] == digest(reference)
        assert not validate_projection(projection)
        # Hashing must not remove the original self fingerprint or metadata.
        assert projection["projection_fingerprint"] and "generator_version" in original["gameplay"]
        state = next_state

    assert replay_events(world, state["event_log"]) == state
    assert old_plain(world) == original
    wrong = deepcopy(world)
    wrong["gameplay"]["audit_probe"] = 1
    assert world_fingerprint(wrong) != fp
    assert pixelgen_world_fingerprint(to_plain(wrong)) != fp
    event = {"event_type": "front_escalation", "target_id": fronts[0], "amount": .1}
    rejects(lambda: apply_event(wrong, base, event))
    rejects(lambda: build_projection(to_plain(wrong), base), (BridgeError,))
    tampered = deepcopy(projection)
    tampered["summary"]["cluster_count"] += 1
    assert validate_projection(tampered)
    print("Runtime fingerprint fast paths PASS: exact bytes, 12 revisions, no mutation, source guards, replay, NaN rejection")


if __name__ == "__main__":
    main()
