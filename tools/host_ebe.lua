-- Resident EBE worker for the local Implements host. Private JSONL protocol.
local root=assert(arg[1])
package.path=root.."/?.lua;"..root.."/?/init.lua;"..package.path
local EBE=require("ebe")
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
  elseif c.op=="event" then
    local bundle=EBE.PixelGenV080.load_file(c.path)
    assert(bundle.source.state_revision==revision+1 and bundle.source.since_revision==revision)
    assert(rt:ingest_pixelgen(bundle).events==1,"expected one new event")
    delivered=delivered+rt:assign_local_observations()
    revision=revision+1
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
