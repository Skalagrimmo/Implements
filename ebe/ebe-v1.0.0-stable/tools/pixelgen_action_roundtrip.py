#!/usr/bin/env python3
from __future__ import annotations
import argparse, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path


def parse_kv(text:str):
    out={}
    for line in text.splitlines():
        if "=" in line:
            k,v=line.strip().split("=",1)
            out[k]=v
    return out


def resolve_lua(explicit=None):
    """Probe the actual Lua runtime (including Termux versioned binaries)."""
    candidates = [explicit] if explicit else [
        os.environ.get("LUA"), "lua5.4", "lua54", "lua-5.4",
        "lua5.5", "lua55", "lua-5.5", "lua5.3", "lua53", "lua-5.3",
        "lua", "texlua",
    ]
    seen = set()
    rejected = []
    try:
        with tempfile.TemporaryDirectory(prefix="implements-lua-") as temp:
            script = Path(temp) / "probe.lua"
            script.write_text("print(_VERSION)\n", encoding="utf-8")
            for candidate in candidates:
                if not candidate:
                    continue
                exe = shutil.which(candidate)
                if not exe:
                    continue
                exe = os.path.abspath(exe)
                if exe in seen:
                    continue
                seen.add(exe)
                try:
                    probe = subprocess.run([exe, str(script)], capture_output=True, text=True, timeout=5)
                    match = re.search(r"^Lua (\d+)\.(\d+)\s*$", probe.stdout, re.MULTILINE)
                    if probe.returncode == 0 and match and tuple(map(int, match.groups())) >= (5, 3):
                        return exe
                    detail = (probe.stdout + " " + probe.stderr).strip().replace("\n", " ")[:160]
                    rejected.append(f"{candidate}: exit {probe.returncode}, {detail or 'no Lua version'}")
                except (OSError, subprocess.TimeoutExpired) as exc:
                    rejected.append(f"{candidate}: {exc}")
    except OSError as exc:
        raise SystemExit(f"Lua probe could not create a temporary file: {exc}") from exc
    tried = ", ".join(x for x in candidates if x)
    details = "; ".join(rejected) if rejected else "none of the candidates was found on PATH"
    raise SystemExit(
        f"Lua 5.3+ unavailable (tried: {tried}; {details}). "
        "Termux: pkg install lua54; or use --lua /path/to/lua"
    )


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--ebe-root",required=True)
    ap.add_argument("--pixelgen-root",required=True)
    ap.add_argument("--lua", help="Lua 5.3+ executable (defaults to native Lua; texlua fallback)")
    ap.add_argument("--projection-out", type=Path, help="optional directory for the exact before/after PixelGen artifacts")
    args=ap.parse_args()
    lua=resolve_lua(args.lua)
    ebe=Path(args.ebe_root).resolve(); px=Path(args.pixelgen_root).resolve()
    sys.path.insert(0,str(px))
    from pixelgen.runtime_api import load_runtime_profile, generate_semantic_world, initialize_state, apply_event, replay_events, world_fingerprint, ebe_runtime_bundle, export_lua
    from pixelgen.serialization import to_plain
    import json

    profile=load_runtime_profile()
    world=generate_semantic_world(profile,7301,6,5,4)
    state=initialize_state(world)
    fronts=sorted(state["fronts"])
    if not fronts:
        raise SystemExit("canonical PixelGen world has no front")
    # Create one real fact for EBE to observe.
    state=apply_event(world,state,{"id":"px_seed_event","event_type":"front_escalation","target_id":fronts[0],"amount":0.20,"source":"roundtrip_seed"})

    initial_world_fingerprint=world_fingerprint(world)
    initial_state=to_plain(state)
    with tempfile.TemporaryDirectory(prefix="ebe_v100_roundtrip_") as td:
        td=Path(td)
        first=td/"first.lua"; feedback=td/"feedback.lua"; snap=td/"ebe_snapshot.lua"
        export_lua(ebe_runtime_bundle(world,state,since_revision=0),first)
        p1=subprocess.run([lua,str(ebe/"demo/action_roundtrip_phase1.lua"),str(ebe),str(first),str(snap)],capture_output=True,text=True,check=True)
        event=parse_kv(p1.stdout)
        request={
            "id":event["id"],"event_type":event["event_type"],"target_type":event["target_type"],
            "target_id":event["target_id"],"amount":float(event["amount"]),"source":event["source"],
            "actor_id":event["actor_id"],"cause_id":event["cause_id"],
        }
        before=state["clock"]["revision"]
        state=apply_event(world,state,request)
        after=state["clock"]["revision"]
        if after != before+1: raise AssertionError("PixelGen authority did not advance one revision")
        assert world_fingerprint(world)==initial_world_fingerprint
        assert replay_events(world,state["event_log"])==state
        export_lua(ebe_runtime_bundle(world,state,since_revision=before),feedback)
        p2=subprocess.run([lua,str(ebe/"demo/action_roundtrip_phase2.lua"),str(ebe),str(snap),str(feedback)],capture_output=True,text=True,check=True)
        result=parse_kv(p2.stdout)
        if result.get("status")!="applied": raise AssertionError(result)
        assert result["action_id"]==event["id"], result
        assert int(result["revision"])==after, result
        if args.projection_out is not None:
            args.projection_out.mkdir(parents=True,exist_ok=True)
            for name, value in (("world",to_plain(world)),("before",initial_state),("after",to_plain(state))):
                (args.projection_out/(name+".json")).write_text(json.dumps(value,ensure_ascii=False,allow_nan=False),encoding="utf-8")
        print("EBE v1.0.0 <-> PixelGen 1.0 real action roundtrip: PASS")
        print(f"request={event['id']} {event['event_type']} {event['target_id']} amount={event['amount']}")
        print(f"pixelgen_revision={after} derived_event={result.get('derived_event_id')}")

if __name__=="__main__":
    main()
