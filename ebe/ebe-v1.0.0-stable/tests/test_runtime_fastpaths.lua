-- Lossless fast paths: compare the native path to the original copying/scanning
-- protocol and exercise callback-driven membership changes.
local root=arg[1] or "."
package.path=root.."/?.lua;"..root.."/?/init.lua;"..package.path
local EBE=require("ebe")
local Util=require("ebe.util")
local Memory=EBE.Memory
local Belief=EBE.Belief
local Runtime=EBE.Runtime

local function exact(a,b,msg)
  assert(EBE.Json.encode(a)==EBE.Json.encode(b),msg or "JSON differs")
end

-- Mixed keys retain lexical order, not numeric sorting.
local mixed={[2]=true,[10]=true,["b"]=true,["a"]=true,[false]=true}
local keys=Util.sorted_keys(mixed)
assert(keys[1]==false and keys[2]==10 and keys[3]==2 and keys[4]=="a" and keys[5]=="b")
local strings=Util.sorted_keys({b=true,["2"]=true,["10"]=true,a=true})
assert(table.concat(strings,",")=="10,2,a,b")

local m=Memory.new({capacity=16})
local a={id="a",trust={reporter=0.81},biases={}}
for i=1,10 do
  local obs=EBE.Observation.normalize({
    id="o"..i,
    observer_id="a",
    subject_type="test",
    subject_id="one",
    sector={0,0},
    source_agent_id=i%2==0 and "reporter" or nil,
    evidence=i%2==0 and "transmitted" or "direct_local",
    provenance={origin_observation_ids={"root"..(i%3)}},
    fact={claims={
      {key="test:status",value=i%2==0 and "tense" or "quiet"},
      {key="test:payload",value={nested={level=i%3}}},
    }},
  })
  assert(m:add(obs,i*.25))
end
m:advance(.5,3)
local before=m:snapshot()
-- A custom memory-like object exercises the historical all() copy protocol.
local oracle={all=function() return m:all() end}
local expected=Belief.rebuild(oracle,a)
local actual=Belief.rebuild(m,a)
exact(actual,expected,"belief fast path differs")
exact(m:snapshot(),before,"belief rebuild mutated memory")
actual["test:payload"].value.nested.level=999
for _,alt in pairs(actual["test:payload"].alternatives) do
  alt.value.nested.level=999
end
exact(m:snapshot(),before,"belief values alias memory")
local detached=m:all()
detached[1].observation.fact.claims[2].value.nested.level=999
exact(m:snapshot(),before,"Memory:all no longer detached")
-- A conversion hook must receive copies, as it did before the optimization.
local native=EBE.Observation.claims
EBE.Observation.claims=function(obs)
  obs.fact.claims[2].value.nested.level=555
  return native(obs)
end
local hooked=Belief.rebuild(m,a)
local oracle_hooked=Belief.rebuild(oracle,a)
EBE.Observation.claims=native
exact(hooked,oracle_hooked,"overridden observation claims path differs")
exact(m:snapshot(),before,"overridden observation claim mutated memory")

local function old_assign(self)
  local delivered=0
  for _,obs_id in ipairs(Util.sorted_keys(self.available_observations)) do
    local obs=self.available_observations[obs_id]
    for _,agent_id in ipairs(Util.sorted_keys(self.agents)) do
      if Util.same_sector(self.agents[agent_id].sector,obs.sector) then
        if self:_deliver_observation(agent_id,obs) then delivered=delivered+1 end
      end
    end
  end
  return delivered
end
local function make_runtime(legacy)
  local rt=Runtime.new({seed=94,reaction={defaults=false},actions={default_reaction_intents=false}})
  rt:add_agent({id="a",sector={0,0}})
  rt:add_agent({id="b",sector={0,0}})
  rt:add_agent({id="c",sector={1,0}})
  for i=1,4 do
    local id="obs_"..i
    rt.available_observations[id]=EBE.Observation.normalize({
      id=id,sector={i<=2 and 0 or 1,0},subject_type="test",subject_id="one",
      fact={claims={{key="test:flag",value=i}}}
    })
  end
  rt.bus:subscribe("observation.delivered",function(event)
    if event.agent_id=="a" and event.observation.id=="obs_1" then
      rt:move_agent("b",{1,0})
      rt:add_agent({id="z",sector={0,0}})
    end
  end)
  if legacy then rt.assign_local_observations=old_assign end
  return rt
end
local ref,fast=make_runtime(true),make_runtime(false)
assert(ref:assign_local_observations()==fast:assign_local_observations())
assert(not fast.agents.z.received_observations.obs_1,"new agent was incorrectly added to the current observation iteration")
assert(fast.agents.z.received_observations.obs_2,"new agent was not added to the next observation")
assert(fast:assign_local_observations()==ref:assign_local_observations())
fast:move_agent("c",{0,0}); ref:move_agent("c",{0,0})
assert(fast:assign_local_observations()==ref:assign_local_observations())
fast:advance(.25); ref:advance(.25)
exact(fast:snapshot(),ref:snapshot(),"delivery order or cognitive state changed")
local saved=EBE.Snapshot.to_json(fast:snapshot())
assert(EBE.Snapshot.to_json(Runtime.restore(EBE.Snapshot.from_json(saved)):snapshot())==saved)
print("EBE fast paths PASS: exact beliefs, detached memory, custom claims, callback order, replay/restore")
