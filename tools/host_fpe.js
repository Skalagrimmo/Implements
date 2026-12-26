'use strict';
// Resident FPE worker; the Python host owns objective state, FPE owns the plan.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const readline=require('node:readline');
const {performance}=require('node:perf_hooks');
const FPE=require(path.resolve(process.argv[2],'web/fpe.js'));
let rt, revision=0, tick=-1, updates=0, budget;
const read=p=>JSON.parse(fs.readFileSync(p,'utf8'));
function result(includePlan){
  return {revision,tick,updates,...(includePlan?{plan_json:JSON.stringify(rt.getPlan())}:{})};
}
function run(c){
  if(c.op==='init'){
    assert(!rt);
    budget=c.budget;
    const p=read(c.path);
    assert.equal(p.source.state_revision,0);
    rt=FPE.create(p,{budget});
    for(const cluster of p.clusters.slice(0,c.expanded)){
      rt.toggleCluster(cluster.id);
      rt.toggleBud(cluster.buds[0].id);
    }
  }else if(c.op==='restore'){
    assert(!rt);
    const snap=read(c.path);
    assert.deepEqual(snap.projection,read(c.projection));
    assert.equal(snap.options.budget,c.budget);
    rt=FPE.restore(snap);
    assert.deepEqual(rt.serialize(),snap);
    revision=snap.projection.source.state_revision;
    tick=snap.clock.last_tick;
    budget=snap.options.budget;
    updates=c.updates;
    assert(Number.isSafeInteger(updates)&&updates>=0&&updates<=(tick+1)*budget);
  }else if(c.op==='checkpoint'){
    fs.writeFileSync(c.path,JSON.stringify(rt.serialize()),'utf8');
  }else if(c.op==='event'){
    const t0=performance.now();
    const p=read(c.path);
    assert.equal(p.source.state_revision,revision+1);
    const view=rt.getView(), t1=performance.now();
    assert.deepEqual(rt.accept(p),{changed:true,revision:revision+1});
    assert.deepEqual(rt.getView(),view);
    revision++;
    const t2=performance.now(), reply=result(true), t3=performance.now();
    reply.event_timing_ms={fpe_read:t1-t0,fpe_accept:t2-t1,fpe_plan:t3-t2};
    return reply;
  }else if(c.op==='plan'){
    const step=rt.step(++tick);
    assert(step.updates.length<=budget);
    updates+=step.updates.length;
  }else if(c.op==='close'){
    return {closed:true};
  }else throw Error('unknown FPE command');
  // getPlan depends only on the accepted projection and view, not step's clock.
  return result(c.op==='init'||c.op==='restore');
}
(async()=>{
  const input=readline.createInterface({input:process.stdin,crlfDelay:Infinity});
  for await(const line of input){
    const c=JSON.parse(line);
    process.stdout.write(JSON.stringify(run(c))+'\n');
    if(c.op==='close'){input.close();break;}
  }
})().catch(error=>{console.error(error);process.exit(1);});
