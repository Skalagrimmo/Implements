local root=arg[1] or "."
package.path=root.."/?.lua;"..root.."/?/init.lua;"..package.path

local Runtime=require("ebe.runtime")
local PixelGen=require("ebe.integrations.pixelgen_v080")
local NetworkSynth=require("ebe.integrations.pixelgen_network_synth")
local Util=require("ebe.util")

local function truth(v,msg) if not v then error(msg or "expected truthy") end end
local function eq(a,b,msg)
  if a~=b then error((msg or "values differ")..": "..tostring(a).." ~= "..tostring(b)) end
end

local bundle=PixelGen.load_file(root.."/demo/pixelgen_v100_runtime.lua")
eq(bundle.version,"0.8.0","PixelGen 1.0 changed frozen EBE bundle schema unexpectedly")
eq((((bundle.source or {}).world or {}).generator or {}).version,"1.0.0",
   "fixture is not from PixelGen 1.0")

local validation=PixelGen.validate(bundle)
eq(validation.dynamic_entities,11,"unexpected PixelGen 1.0 dynamic entity count")
eq(validation.events,3,"unexpected PixelGen 1.0 event count")
eq(validation.observations,13,"unexpected PixelGen 1.0 observation count")

local rt=Runtime.new({seed=1000})
rt:add_agent({id="mara",sector={0,2},faction="watch"})
rt:add_agent({id="iva",sector={0,3},faction="watch"})
local imported=rt:ingest_pixelgen(bundle)
eq(imported.entities,11,"PixelGen 1.0 entity ingestion changed")
eq(imported.events,3,"PixelGen 1.0 event ingestion changed")
eq(imported.observations,13,"PixelGen 1.0 observation ingestion changed")
truth(rt:assign_local_observations()>=2,"PixelGen 1.0 local evidence assignment failed")

local key="front:front_0:status"
truth(rt.agents.mara.beliefs[key],"PixelGen 1.0 evidence did not form Mara belief")
truth(rt.agents.iva.beliefs[key],"PixelGen 1.0 evidence did not form Iva belief")

-- Real PixelGen runtime snapshots contain a non-array revision set. Keep its
-- numeric keys exact across JSON, including zero, gaps and duplicate ingestion.
local Snapshot=require("ebe.persistence.snapshot")
local pr=Runtime.new({seed=1000})
pr:add_agent({id="mara",sector={0,2},faction="watch"})
local initial=Util.deepcopy(bundle)
initial.source.state_revision=0
initial.source.since_revision=0
initial.events={}
initial.observations={}
pr:ingest_pixelgen(initial)
pr:ingest_pixelgen(bundle)
pr:assign_local_observations()
local live=pr:snapshot()
local revisions=live.integration_state.pixelgen.revisions
truth(revisions[0] and revisions[bundle.source.state_revision],"missing imported revisions")
local payload=Snapshot.to_json(live)
local restored=Runtime.restore(Snapshot.from_json(payload))
eq(Util.canonical(restored:snapshot()),Util.canonical(live),"PixelGen JSON restore changed snapshot")
eq(Snapshot.to_json(restored:snapshot()),payload,"PixelGen JSON replay changed bytes")
truth(revisions[0] and revisions["0"]==nil,"JSON encoding mutated snapshot")
eq(restored:ingest_pixelgen(bundle).events,0,"restored bridge lost event deduplication")
eq(restored:assign_local_observations(),0,"restored bridge lost observation deduplication")
local path=os.tmpname()
Snapshot.write_runtime_json_atomic(path,live)
local disk=Snapshot.read_runtime_json(path)
os.remove(path)
eq(Util.canonical(disk),Util.canonical(live),"atomic JSON changed revision set")
-- Backward-compatible dense array representation and strict generic JSON keys.
local dense=Util.deepcopy(live)
dense.integration_state.pixelgen.revisions={true,true}
eq(Util.canonical(Snapshot.from_json(Snapshot.to_json(dense))),Util.canonical(dense),"dense revision set changed")
local collision=Util.deepcopy(live)
collision.integration_state.pixelgen.revisions["0"]=true
truth(not pcall(Snapshot.to_json,collision),"duplicate numeric/string revision key accepted")
truth(not pcall(require("ebe.persistence.json").encode,{[0]=true}),"generic JSON accepted numeric object key")
 
-- The full PixelGen 1.0 world remains valid input for the v0.5 network layer.
local world=dofile(root.."/demo/pixelgen_v100_network.lua")
local plan1=NetworkSynth.synthesize(world,{allow_gated=true,allow_secret=false})
local plan2=NetworkSynth.synthesize(world,{allow_gated=true,allow_secret=false})
local errors=NetworkSynth.validate_plan(plan1,world)
eq(#errors,0,"PixelGen 1.0 network plan invalid")
eq(plan1.fingerprint,plan2.fingerprint,"PixelGen 1.0 network synthesis lost determinism")
eq(plan1.summary.institution_count,14,"PixelGen 1.0 canonical institution count changed")
eq(plan1.summary.route_count,16,"PixelGen 1.0 canonical route count changed")
eq(plan1.summary.component_count,1,"PixelGen 1.0 canonical network disconnected")
eq(plan1.summary.accessible_sector_count,30,"PixelGen 1.0 network access incomplete")
eq((world.cols or 0)*(world.rows or 0),30,"PixelGen 1.0 network sector count wrong")

-- v0.6 collective layer consumes the same evidence without changing ownership.
rt:add_collective({
  id="watch_council",
  faction="watch",
  members={"mara","iva"},
  policy={acceptance_min=.2,consensus_min=.55,confidence_min=.45,min_independent_roots=2},
})
rt:submit_to_collective("mara","watch_council",key)
rt:submit_to_collective("iva","watch_council",key)
local c=rt:get_collective_consensus("watch_council",key)
truth(c and c.source_count>=2,"PixelGen 1.0 evidence roots were lost in collective layer")
eq(c.state,"consensus","PixelGen 1.0 independent roots failed collective consensus")

-- Frozen bridge version is explicit: a future bundle version must not be guessed compatible.
local future=Util.deepcopy(bundle)
future.version="0.9.0"
local ok=pcall(function() PixelGen.validate(future) end)
truth(not ok,"future PixelGen bridge schema was silently accepted")

print("EBE v0.6.0 PixelGen 1.0 stable-contract compatibility test passed")
