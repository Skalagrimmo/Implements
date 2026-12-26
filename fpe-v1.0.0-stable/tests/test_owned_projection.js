'use strict';
// Runtime-private immutable ownership, portable/native digest and plan cache.
const A=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const C=require('../web/fpe_core'),H=require('../web/fpe_handoff'),F=require('../web/fpe');
const raw=require('../data/projections/canonical_initial.json'),after=require('../data/projections/canonical_after.json');
const copy=x=>JSON.parse(JSON.stringify(x));
const browser=vm.createContext({});
for(const file of ['fpe_core.js','fpe_handoff.js','fpe_scheduler.js','fpe.js'])
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../web',file),'utf8'),browser,{filename:file});
const portable=vm.runInContext('FPE06',browser);
for(const v of ['', 'abc', 'Привіт 🌍', 'a'.repeat(55),'b'.repeat(56),'c'.repeat(63),'d'.repeat(64),'e'.repeat(65),'⚙️'.repeat(500)]){
  const expected=require('node:crypto').createHash('sha256').update(v,'utf8').digest('hex');
  A.equal(C.sha256(v),expected);
  A.equal(portable.sha256(v),expected);
}
for(const bad of ['\ud800','\udfff','abc\ud800x','\ud800\ud800']){
  A.throws(()=>C.sha256(bad),/surrogate/);
  A.throws(()=>portable.sha256(bad),/surrogate/);
}
const original=copy(raw),owned=C.ownProjection(original);
A.notEqual(owned,original);A.equal(C.ownProjection(owned),owned);
A(Object.isFrozen(owned.clusters[0].projection));A(!Object.isFrozen(original));
A.equal(owned.projection_fingerprint,raw.projection_fingerprint);
original.clusters[0].state.alert=original.clusters[0].state.alert===0.9?0.1:0.9;
A.notEqual(original.clusters[0].state.alert,owned.clusters[0].state.alert);
A.throws(()=>C.ownProjection(original),/fingerprint/);
const frozen=C.deepFreeze(copy(raw));
A.notEqual(C.ownProjection(frozen),frozen); // externally frozen is not ours
const detached=H.prepare(null,raw,{}).projection;
A(!Object.isFrozen(detached)); A.notEqual(detached,raw);
const bad=copy(raw);Object.defineProperty(bad.clusters[0].projection,'agitation',{enumerable:true,get(){throw Error('accessed');}});
A.throws(()=>C.ownProjection(bad),/accessor/);
const rehashed=copy(raw);rehashed.summary.cluster_count++;
rehashed.projection_fingerprint=C.projectionFingerprint(rehashed);
A.throws(()=>C.ownProjection(rehashed),/summary/);

function trace(F,p,q){
  const r=F.create(p,{budget:3}),records=[];
  const c=p.clusters[0],b=c.buds[0];
  const capture=()=>records.push(JSON.stringify([r.getPlan(),r.getView(),r.serialize()]));
  capture();
  const exposed=r.getPlan();
  exposed.items[0].cluster.state.alert=99;
  exposed.items.length=0;
  capture(); // no mutability leak
  r.toggleCluster(c.id);capture();
  r.toggleBud(b.id);capture();
  r.step(0);capture();
  r.accept(q);capture();
  r.step(1);capture();
  r.accept(q);capture();
  r.setView({expandedClusters:[],expandedBuds:[]});capture();
  const restored=F.restore(r.serialize());records.push(JSON.stringify([restored.getPlan(),restored.getView(),restored.serialize()]));
  return records;
}
const n=trace(F,copy(raw),copy(after));
A.equal(n[0],n[1]); // modifying the returned plan cannot affect cached plan
A.notEqual(n[1],n[2]); A.notEqual(n[2],n[3]);
A.equal(n[n.length-1],n[n.length-2]);
browser.rawJSON=JSON.stringify(raw);browser.afterJSON=JSON.stringify(after);
const b=vm.runInContext('JSON.stringify(('+trace.toString()+')(FPE,JSON.parse(rawJSON),JSON.parse(afterJSON)))',browser);
A.deepEqual(JSON.parse(b),n);
console.log('Owned projection PASS: detached validated sharing, native/browser SHA parity, cache invalidation, restore and plan isolation');
