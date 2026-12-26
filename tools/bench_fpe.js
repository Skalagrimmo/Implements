'use strict';
// Headless runtime only: timing includes validation, hierarchy planning and scheduling, no GPU draw.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {performance} = require('node:perf_hooks');
const [root,dir,eventsRaw,ticksRaw,budgetRaw,expandedRaw,output] = process.argv.slice(2);
const events=Number(eventsRaw), ticks=Number(ticksRaw), budget=Number(budgetRaw), expanded=Number(expandedRaw);
const FPE = require(path.resolve(root,'web/fpe.js'));
const raw={};
let sampledHeap=0;
function timed(name,fn) {
  const start=performance.now();
  const value=fn();
  (raw[name]??=[]).push(performance.now()-start);
  sampledHeap=Math.max(sampledHeap,process.memoryUsage().heapUsed);
  return value;
}
const read=i=>JSON.parse(fs.readFileSync(path.join(dir,'projection-'+String(i).padStart(3,'0')+'.json'),'utf8'));
const before=read(0);
const rt=timed('fpe.create',()=>FPE.create(before,{budget}));
timed('fpe.set_view',()=>{
  for (const c of before.clusters.slice(0,expanded)) {
    rt.toggleCluster(c.id);
    rt.toggleBud(c.buds[0].id);
  }
});
let updates=0;
const check=result=>{assert(result.updates.length<=budget);updates+=result.updates.length;};
for(let tick=0; tick<ticks; tick++) {
  check(timed('fpe.step_steady',()=>rt.step(tick)));
  timed('fpe.get_plan',()=>rt.getPlan());
}
for(let rev=1;rev<=events;rev++) {
  const projection=read(rev);
  const view=rt.getView();
  const accepted=timed('fpe.accept_revision',()=>rt.accept(projection));
  assert.deepEqual(accepted,{changed:true,revision:rev});
  assert.deepEqual(rt.getView(),view);
  check(timed('fpe.step_after_handoff',()=>rt.step(ticks+rev-1)));
}
const snapshot=timed('fpe.snapshot',()=>rt.serialize());
const text=timed('fpe.snapshot_encode',()=>JSON.stringify(snapshot));
const restored=timed('fpe.restore',()=>FPE.restore(JSON.parse(text)));
assert.deepEqual(restored.serialize(),snapshot);
assert.deepEqual(restored.step(ticks+events),rt.step(ticks+events));
assert.deepEqual(restored.serialize(),rt.serialize());
const used=process.memoryUsage();
const finalRevision=rt.getProjection().source.state_revision;
fs.writeFileSync(output,JSON.stringify({samples_ms:raw,node_version:process.version,
  final_revision:finalRevision,updates_total:updates,budget_respected:true,restore_exact:true,
  snapshot_bytes:Buffer.byteLength(text),memory:{rss_kib:used.rss/1024,
    peak_rss_kib:process.resourceUsage().maxRSS,heap_used_kib:used.heapUsed/1024,
    heap_peak_sampled_kib:Math.max(sampledHeap,used.heapUsed)/1024}}));
