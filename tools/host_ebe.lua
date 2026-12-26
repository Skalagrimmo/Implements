-- Resident EBE worker for the local Implements host. Private JSONL protocol.
local root=assert(arg[1])
package.path=root.."/?.lua;"..root.."/?/init.lua;"..package.path
local EBE=require("ebe")
local Util=require("ebe.util")
local rt,revision,delivered
local function result()
  local s=rt:summary()
  assert(s.external_events==revision,"EBE revision mismatch")
  return {revision=revision,tick=s.tick,delivered=delivered,agents=s.agents,memories=s.memory_entries}
end
local function run(c)
  if c.op=="init" then
    assert(not rt)
    rt=EBE.Runtime.new({seed=c.seed,actions={default_reaction_intents=false}})
    for i=1,c.agents do
      local k=(i-1)%(c.cols*c.rows)
      rt:add_agent({id=string.format("npc_%03d",i),sector={k%c.cols,math.floor(k/c.cols)}})
    end
    local bundle=EBE.PixelGenV080.load_file(c.path)
    assert(bundle.source.state_revision==0)
    rt:ingest_pixelgen(bundle)
    revision,delivered=0,0
  elseif c.op=="restore" then
    assert(not rt)
    local file=assert(io.open(c.path,"rb"))
    local encoded=file:read("*a"); file:close()
    rt=EBE.Runtime.restore(EBE.Snapshot.from_json(encoded))
    assert(EBE.Snapshot.to_json(rt:snapshot())==encoded,"EBE snapshot restore is not exact")
    local bundle=EBE.PixelGenV080.load_file(c.bundle)
    revision=c.revision
    delivered=c.delivered
    assert(rt.seed==c.seed and rt:summary().agents==c.agents,"EBE config mismatch")
    assert(bundle.source.state_revision==revision and bundle.source.since_revision==0)
    assert(Util.canonical(rt.external_events)==Util.canonical(bundle.events),"EBE event provenance mismatch")
    assert(#rt.delivery_log==delivered,"EBE delivery counter mismatch")
    local expected={}
    for _,obs in ipairs(bundle.observations) do expected[obs.id]=true end
    for id in pairs(rt.available_observations) do assert(expected[id],"unexpected EBE observation"); expected[id]=nil end
    assert(next(expected)==nil,"missing EBE observation")
  elseif c.op=="checkpoint" then
    local snapshot=rt:snapshot()
    EBE.PersistenceContract.assert_snapshot(snapshot)
    local file=assert(io.open(c.path,"wb"))
    assert(file:write(EBE.Snapshot.to_json(snapshot))); assert(file:close())
  elseif c.op=="event" then
    local t0=os.clock()
    local bundle=EBE.PixelGenV080.load_file(c.path)
    assert(bundle.source.state_revision==revision+1 and bundle.source.since_revision==revision)
    local t1=os.clock()
    assert(rt:ingest_pixelgen(bundle).events==1,"expected one new event")
    local t2=os.clock()
    delivered=delivered+rt:assign_local_observations()
    local t3=os.clock()
    revision=revision+1
    local reply=result()
    reply.event_timing_ms={ebe_load_cpu=(t1-t0)*1000,ebe_ingest_cpu=(t2-t1)*1000,
                           ebe_assign_cpu=(t3-t2)*1000}
    return reply
  elseif c.op=="cognition" then
    rt:advance(c.hours)
  elseif c.op=="close" then
    return {closed=true}
  else
    error("unknown EBE command")
  end
  return result()
end
for line in io.lines() do
  local ok,c=pcall(EBE.Json.decode,line)
  if not ok then io.stderr:write(tostring(c).."\n"); os.exit(1) end
  local success,value=pcall(run,c)
  if not success then io.stderr:write(tostring(value).."\n"); os.exit(1) end
  io.write(EBE.Json.encode(value),"\n"); io.flush()
  if c.op=="close" then break end
end
