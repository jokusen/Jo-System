// SPDX-License-Identifier: EUPL-1.2
// Exercise original dashboard render/refresh logic with an isolated DOM fixture.
// Not a replacement for a real browser or phone acceptance test.
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const root=process.env.JOHOME_WEB_TEST_ROOT || path.join(__dirname,"../JoHome/web/static");
const html=fs.readFileSync(path.join(root,"index.html"),"utf8");
const ids=[...html.matchAll(/\bid="([^"]+)"/g)].map(m=>m[1]);
assert.equal(new Set(ids).size,ids.length);
class Element {
  constructor() {this.textContent="";this.hidden=false;this.children=[];this.style={};this.attributes={};this.parentElement={setAttribute(){},removeAttribute(){}};this.classList={add(){}};this.value="";this.disabled=false;}
  setAttribute(k,v){this.attributes[k]=v;}
  removeAttribute(k){delete this.attributes[k];}
  append(...args){this.children.push(...args);}
  appendChild(x){this.children.push(x);}
  replaceChildren(...args){this.children=args;}
}
const elements=Object.fromEntries(ids.map(id=>[id,new Element()]));
elements["workspace-data"].hidden=true;
elements["workspace-heating"].hidden=true;
let failing=false;
const data={
 "/api/overview":{readings:{house:{online:true,fresh:true,available:true,calibration_valid:true,power_w:123}},pv:{online:true,fresh:true,available:true,ac_power_w:0}},
 "/api/solar":{generation_kwh:0,sample_count:1,coverage_percent:100},
 "/api/heating":{fresh:true,temperatures:[{label:"Vorlauf",value:31}],electrical_power_w:400},
 "/api/climate":{state:"ok",readings:[]},
 "/api/system":{cpu_percent:25,alerts:[]},
 "/api/recovery":{verified_bytes:123,percent_sha:30},
 "/api/pc-power":{meters:[{label:"Test",online:true,power_w:10}]},
};
const sandbox={document:{getElementById(id){assert.ok(elements[id],id);return elements[id];},createElement(){return new Element();},hidden:false},window:{},fetch:async endpoint=>({status:failing?503:200,ok:!failing,json:async()=>data[endpoint]}),console,Intl,Date};
vm.createContext(sandbox);
const script=fs.readFileSync(path.join(root,"app.js"),"utf8").replace(/\bmain\(\);\s*$/,"");
vm.runInContext(script,sandbox);
(async()=>{
 await vm.runInContext("refresh()",sandbox);
 assert.equal(elements.house.textContent,"123 W");
 assert.equal(elements.pv.textContent,"0 W");
 assert.equal(elements["solar-day"].textContent,"0,00 kWh");
 assert.equal(elements["system-status"].children.length,3);
 assert.equal(elements["recovery-percent"].textContent,"30,00 %");
 failing=true;
 await vm.runInContext("refresh()",sandbox);
 assert.equal(elements.house.textContent,"–","Failed refresh must not retain previous power as current");
 assert.equal(elements["solar-day"].textContent,"–");
 assert.equal(elements["system-status"].children.length,0);
 assert.equal(elements["recovery-percent"].textContent,"–");
 assert.equal(elements["shelly-meters"].children.length,0);
 failing=false;
 await vm.runInContext("refresh()",sandbox);
 vm.runInContext("showLogin()",sandbox);
 assert.equal(elements.house.textContent,"–","logout clears previous energy data");
 assert.equal(elements["dashboard"].hidden,true);
 // New workspace must be loaded immediately even if an old tab still has requests.
 sandbox.location={hash:""};
 vm.runInContext("showDashboard()",sandbox);
 const requested=[];let release;
 const blocked=new Promise(resolve=>{release=resolve;});
 sandbox.location={hash:""};
 sandbox.fetch=async endpoint=>{
  requested.push(endpoint);
  if(endpoint!=="/api/jodata") await blocked;
  return {status:200,ok:true,json:async()=>endpoint==="/api/jodata"?{queue_source:{state:"fresh"}}:data[endpoint]};
 };
 const pending=vm.runInContext("refresh()",sandbox);
 vm.runInContext('selectWorkspace("data")',sandbox);
 release();
 await pending;
 assert.ok(requested.includes("/api/jodata"),"switch while pending must fetch newly visible JoData");
 // Service worker must not delete unrelated apps' caches or cache private API data.
 let listeners={},deleted=[];
 const sw={self:{addEventListener:(name,fn)=>listeners[name]=fn,location:{origin:"http://localhost:8780"},clients:{claim(){}}},caches:{keys:async()=>["unrelated-app","johome-shell-v10","johome-shell-v11"],delete:async key=>deleted.push(key)},URL,Promise};
 vm.runInNewContext(fs.readFileSync(path.join(root,"sw.js"),"utf8"),sw);
 let work;listeners.activate({waitUntil:p=>work=p});await work;
 assert.deepEqual(deleted,["johome-shell-v10"]);
 for(const url of ["http://localhost:8780/api/overview","http://localhost:8780/api/jodata","http://localhost:8780/api/temperature-history?range=24h"]){
  listeners.fetch({request:{method:"GET",url},respondWith(){assert.fail("private API must not be cached");}});
 }
 console.log("JoHome dashboard refresh, missing data, logout and static-only cache tests passed");
})().catch(err=>{console.error(err);process.exitCode=1;});
