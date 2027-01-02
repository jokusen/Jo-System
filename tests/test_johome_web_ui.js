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
// The enrollment JS is a changed asset: the HTML and pre-cache list must
// address a new URL, not reuse HTTP-cached v18 from the prior release.
const appAsset=html.match(/<script src="(\/app\.js\?v=\d+)"/)?.[1];
assert.ok(appAsset && Number(appAsset.split("=")[1])>=22,"LED settings script must have a fresh asset URL");
assert.ok(fs.readFileSync(path.join(root,"sw.js"),"utf8").includes('"'+appAsset+'"'),"worker and HTML must pre-cache the same app URL");

class Element {
  constructor() {this.textContent="";this.hidden=false;this.children=[];this.style={};this.attributes={};this.parentElement={setAttribute(){},removeAttribute(){}};this.classList={add(){}};this.value="";this.disabled=false;}
  addEventListener(name,fn){this[name]=fn;}
  setAttribute(k,v){this.attributes[k]=v;}
  removeAttribute(k){delete this.attributes[k];}
  append(...args){this.children.push(...args);}
  appendChild(x){this.children.push(x);}
  replaceChildren(...args){this.children=args;}
}
const elements=Object.fromEntries(ids.map(id=>[id,new Element()]));
elements["workspace-data"].hidden=true;
elements["workspace-heating"].hidden=true;
assert.ok(elements["workspace-shelly"],"Shelly management has a dedicated workspace");
elements["workspace-shelly"].hidden=true;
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
 // The original local-climate card retains healthy readings with partial coverage.
 vm.runInContext('paintClimate({source:"shelly_local_ble_relay",state:"partial",last_local_poll:"2026-01-01T10:00:00Z",gateways_valid:1,gateway_count:2,readings:[{label:"Healthy sensor",online:true,status_recent:true,temperature_c:21,humidity_percent:42,battery_percent:90},{label:"Missing sensor",online:false,status_recent:false,status_quality:"decode_rejected"}]})',sandbox);
 assert.ok(elements["climate-status"].textContent.includes("Teilabdeckung"));
 assert.equal(elements["climate-readings"].children[0].children[1].textContent,"21,0 °C · 42 % rF · Batterie 90 %");
 assert.ok(elements["climate-readings"].children[2].children[1].textContent.includes("nicht dekodierbar"));
 // Read-only management renders only normalized inventory, and clears on logout.
 const enrollmentPosts=[]; const firmwarePosts=[]; const ledPosts=[]; const switchPosts=[]; const rolePosts=[]; const namePosts=[]; let roleCandidate=false; let switchCandidate=false; let manualCandidate=false;
 let fw={binding:"a".repeat(64),current_version:"1.0",reported_stable_version:"1.1",update_state:"reported",update_enabled:false,check_method_supported:true,
          active_firmware_schedule_ids:[1],manual_update_blockers:["protected_role","firmware_schedule_active"],
          backup_verified:false,backup_reported_created:1758267551,config_revision:0,schedule_revision:2,uptime_seconds:500,restart_required:false};
 let observed="2027-01-02T10:00:00Z";
 sandbox.fetch=async (endpoint,options)=>{
  if(endpoint==="/api/shelly-name-read"){namePosts.push([endpoint,JSON.parse(options.body)]);return {status:200,ok:true,json:async()=>({state:"read",registry_slot:1,label:"Example device",name:null,proof:"name-proof",control_enabled:false})};}
  if(endpoint==="/api/shelly-name-set"){namePosts.push([endpoint,JSON.parse(options.body)]);return {status:200,ok:true,json:async()=>({state:"verified",registry_slot:1,label:"Example device",name:"Haus",control_enabled:false,reboot_requested:false,retry_automatic:false})};}
  if(endpoint==="/api/shelly-role-preview"){rolePosts.push([endpoint,JSON.parse(options.body)]);return {status:200,ok:true,json:async()=>({state:"candidate",registry_slot:1,label:"Example device",role:"unassigned",proof:"role-proof",control_enabled:false})};}
  if(endpoint==="/api/shelly-role-general"){rolePosts.push([endpoint,JSON.parse(options.body)]);roleCandidate=false;switchCandidate=true;return {status:200,ok:true,json:async()=>({state:"classified",registry_slot:1,label:"Example device",role:"general",control_enabled:false})};}
  if(endpoint==="/api/shelly-switch-read"){switchPosts.push([endpoint,JSON.parse(options.body)]);return {status:200,ok:true,json:async()=>({state:"read",registry_slot:1,label:"Example device",output:false,proof:"switch-proof"})};}
  if(endpoint==="/api/shelly-switch-set"){switchPosts.push([endpoint,JSON.parse(options.body)]);return {status:200,ok:true,json:async()=>({state:"verified",registry_slot:1,label:"Example device",requested_output:true,output:true,retry_automatic:false})};}
  if(endpoint==="/api/shelly-led-read"){ledPosts.push([endpoint,JSON.parse(options.body)]);return {status:200,ok:true,json:async()=>({state:"read",registry_slot:1,label:"Example device",mode:"power",night_mode:{enable:false,brightness:10,active_between:["22:00","06:00"]},proof:"led-proof",control_enabled:false})};}
  if(endpoint==="/api/shelly-led-set"){ledPosts.push([endpoint,JSON.parse(options.body)]);return {status:200,ok:true,json:async()=>({state:"verified",registry_slot:1,label:"Example device",mode:"switch",night_mode:{enable:true,brightness:20,active_between:["21:00","07:00"]},control_enabled:false,reboot_requested:false})};}
  if(endpoint==="/api/shelly-firmware-check"){firmwarePosts.push([endpoint,JSON.parse(options.body)]);return {status:200,ok:true,json:async()=>({state:"checked",registry_slot:1,label:"Example device",current_version:"1.0",reported_stable_version:"1.1",manual_update_candidate:manualCandidate,proof:manualCandidate?"oneuse":null,blockers:manualCandidate?[]:["protected_role"],manufacturer_check:true})};}
  if(endpoint==="/api/shelly-firmware-update"){firmwarePosts.push([endpoint,JSON.parse(options.body)]);return {status:200,ok:true,json:async()=>({state:"outcome_unknown",registry_slot:1,label:"Example device",update_completion_verified:false})};}
  if(endpoint==="/api/shelly-enrollment-preview"){enrollmentPosts.push([endpoint,JSON.parse(options.body)]);return {status:200,ok:true,json:async()=>({state:"candidate",address:"192.168.10.23",model:"EXAMPLE",generation:3,firmware:"1.0",proof:"123.proof",role:"unassigned",control_enabled:false})};}
  if(endpoint==="/api/shelly-enroll"){enrollmentPosts.push([endpoint,JSON.parse(options.body)]);return {status:200,ok:true,json:async()=>({state:"registered",label:"New plug",role:"unassigned",control_enabled:false})};}
  if(endpoint==="/api/shelly-sensors") return {status:200,ok:true,json:async()=>({source:"shelly_local_ble_relay",state:"partial",readings:[{label:"Example BLU",online:true,status_recent:true,temperature_c:0,humidity_percent:50,battery_percent:90},{label:"Missing BLU",online:false,status_recent:false,temperature_c:88}]})};
  if(endpoint==="/api/shelly-device-settings?slot=1&label=Example%20device") return {status:200,ok:true,json:async()=>({registry_slot:1,label:"Example device",state:"ok",reported_identity_match:true,control_enabled:false,indicator_config_supported:true,name_config_supported:true,normal_switch_candidate:switchCandidate,role:switchCandidate?"general":roleCandidate?"unassigned":"ble_gateway",role_assignment_candidate:roleCandidate,observed_at:observed,firmware_maintenance:fw,cloud:{state:"ok",enabled:true,connected:true},network:{wifi_status:"got ip",wifi_rssi_dbm:-71,ethernet_address_present:false},switches:{state:"ok",channels:[{id:0,initial_state:"on",auto_on:false,auto_off:false}]},schedules:{state:"ok",jobs:[{id:1,enabled:true,timespec:"0 0 0 * * SUN,MON,TUE,WED,THU,FRI,SAT",actions:["firmware_stable"],call_count:1}]}})};
  if(endpoint==="/api/shelly-discovery") return {status:200,ok:true,json:async()=>({state:"ok",known:[{label:"Example device",advertised:true},{label:"Other device",advertised:false}],candidates:[{address:"192.168.10.23",state:"candidate",model:"EXAMPLE",generation:3,firmware:"1.0",control_enabled:false}],candidate_count:1,control_enabled:false})};
  if(endpoint==="/api/shelly-device-probe?address=192.168.10.24") return {status:200,ok:true,json:async()=>({state:"known_address_changed",address:"192.168.10.24",label:"Example device",model:"EXAMPLE",generation:3,control_enabled:false})};
  assert.equal(endpoint,"/api/shelly-devices");
  return {status:200,ok:true,json:async()=>({state:"partial",device_count:2,devices_valid:1,devices:[
   {registry_slot:1,label:"Example device",state:"ok",model:"EXAMPLE",generation:3,firmware:"1.0.0",stable_update_version:"1.1.0",cloud_connected:true,critical_role:false,components:["switch"],switch_channels:[{id:0,output:false}],capabilities:{firmware_update:true,switch:true},control_enabled:false},
   {label:"Other device",state:"unavailable",capabilities:{},control_enabled:false}
  ]})};
 };
 vm.runInContext('selectWorkspace("shelly")',sandbox);
 await vm.runInContext('refreshShellyDevices()',sandbox);
 assert.equal(elements["workspace-shelly"].hidden,false);
 assert.equal(elements["shelly-device-list"].children.length,2);
 assert.ok(elements["shelly-device-status"].textContent.includes("1 von 2"));
 assert.ok(elements["shelly-device-list"].children[0].children.some(c=>c.textContent.includes("1.1.0")));
 const detailsButton=elements["shelly-device-list"].children[0].children.find(c=>c.textContent==="Einstellungen anzeigen");
 assert.ok(detailsButton&&detailsButton.click,"settings can be read from selected device");
 await detailsButton.click();
 assert.equal(elements["shelly-settings-panel"].hidden,false);
 assert.ok(elements["shelly-settings-list"].children.some(c=>c.children[1]?.textContent.includes("Stabiles Firmware-Update")));
 const firmwareText=()=>elements["shelly-settings-list"].children.map(c=>[c.textContent,...c.children.map(x=>x.textContent)].join(" ")).join(" ");
 assert.ok(firmwareText().includes("Geschützte Zuordnung"));
 const remember=elements["shelly-settings-list"].children.find(c=>c.textContent==="Vorher-Stand merken");
 assert.ok(remember&&remember.click);
 remember.click();
 assert.ok(firmwareText().includes("Vorher-Stand 1.0"));
 fw={...fw,current_version:"1.1",reported_stable_version:null,update_state:"none_reported",uptime_seconds:30,config_revision:1};
 observed="2027-01-02T10:05:00Z";
 const recheck=elements["shelly-settings-list"].children.find(c=>c.textContent==="Erneut prüfen");
 assert.ok(recheck&&recheck.click);
 await recheck.click();
 assert.ok(firmwareText().includes("Zielversion beobachtet"));
 assert.ok(firmwareText().includes("Konfigurationsrevision verändert"));
 fw={...fw,binding:"b".repeat(64)};
 await elements["shelly-settings-list"].children.find(c=>c.textContent==="Erneut prüfen").click();
 assert.ok(firmwareText().includes("Zuordnung nicht mehr vergleichbar"));
 assert.ok(!firmwareText().includes("Zielversion beobachtet"));
 // The fresh manufacturer check is explicit, never automatically invoked.
 const getFresh=()=>elements["shelly-settings-list"].children.find(c=>c.textContent==="Jetzt Hersteller-Version prüfen");
 assert.equal(firmwarePosts.length,0);
 assert.ok(getFresh()&&getFresh().click);
 await getFresh().click();
 assert.deepEqual(firmwarePosts,[["/api/shelly-firmware-check",{slot:1,label:"Example device"}]]);
 const findDeep=(root,label)=>root.children.flatMap(c=>[c,...c.children]).find(c=>c.textContent===label);
 assert.equal(findDeep(elements["shelly-settings-list"],"Last abgetrennt – stabiles Update starten"),undefined);
 manualCandidate=true;
 await getFresh().click();
 const updateButton=findDeep(elements["shelly-settings-list"],"Last abgetrennt – stabiles Update starten");
 assert.ok(updateButton&&updateButton.click);
 await updateButton.click();
 assert.deepEqual(firmwarePosts[1],["/api/shelly-firmware-check",{slot:1,label:"Example device"}]);
 assert.deepEqual(firmwarePosts[2],["/api/shelly-firmware-update",{slot:1,label:"Example device",proof:"oneuse",load_disconnected:true}]);
 await updateButton.click();
 assert.equal(firmwarePosts.length,3,"a consumed button must never issue an automatic or duplicate request");
 // Device-indicator configuration is explicit and independent of power switching.
 assert.equal(ledPosts.length,0);
 const ledButton=elements["shelly-settings-list"].children.find(c=>c.textContent==="LED-Anzeige einrichten");
 assert.ok(ledButton&&ledButton.click);await ledButton.click();
 assert.deepEqual(ledPosts,[["/api/shelly-led-read",{slot:1,label:"Example device"}]]);
 const findLabel=(root,label)=>{for(const child of root.children){if(child.attributes["aria-label"]===label)return child;const found=findLabel(child,label);if(found)return found;}};
 const settingsRoot=elements["shelly-settings-list"];
 findLabel(settingsRoot,"LED-Modus").value="switch";findLabel(settingsRoot,"Nachtmodus").value="true";findLabel(settingsRoot,"Nacht-Helligkeit").value="20";findLabel(settingsRoot,"Nachtbeginn").value="21:00";findLabel(settingsRoot,"Nachtende").value="07:00";
 const applyLED=findDeep(settingsRoot,"Nur LED-Einstellungen übernehmen");assert.ok(applyLED&&applyLED.click);await applyLED.click();
 assert.deepEqual(ledPosts[1],["/api/shelly-led-set",{slot:1,label:"Example device",proof:"led-proof",mode:"switch",night_mode:{enable:true,brightness:20,active_between:["21:00","07:00"]}}]);
 await applyLED.click();assert.equal(ledPosts.length,2);
 assert.equal(namePosts.length,0);
 const readName=findDeep(settingsRoot,"Gerätenamen bearbeiten");assert.ok(readName&&readName.click);await readName.click();
 assert.deepEqual(namePosts,[["/api/shelly-name-read",{slot:1,label:"Example device"}]]);
 findLabel(settingsRoot,"Shelly-Gerätename").value="Haus";
 const setName=findDeep(settingsRoot,"Nur Gerätenamen speichern");assert.ok(setName&&setName.click);await setName.click();
 assert.deepEqual(namePosts[1],["/api/shelly-name-set",{slot:1,label:"Example device",proof:"name-proof",name:"Haus"}]);
 await setName.click();assert.equal(namePosts.length,2);

 // No switch on a protected device. General device: explicit read and set only.
 assert.equal(findDeep(settingsRoot,"Steckdose bedienen"),undefined);
 assert.equal(switchPosts.length,0);
 switchCandidate=true;await vm.runInContext('openShellySettings(1,"Example device")',sandbox);
 const readSwitch=findDeep(settingsRoot,"Steckdose bedienen");assert.ok(readSwitch&&readSwitch.click);await readSwitch.click();
 assert.deepEqual(switchPosts,[["/api/shelly-switch-read",{slot:1,label:"Example device"}]]);
 const setSwitch=findDeep(settingsRoot,"Last geeignet – einschalten");assert.ok(setSwitch&&setSwitch.click);await setSwitch.click();
 assert.deepEqual(switchPosts[1],["/api/shelly-switch-set",{slot:1,label:"Example device",proof:"switch-proof",on:true,load_safe:true}]);
 await setSwitch.click();assert.equal(switchPosts.length,2);
 assert.equal(findDeep(settingsRoot,"Als normale Steckdose einrichten"),undefined);
 switchCandidate=false;roleCandidate=true;await vm.runInContext('openShellySettings(1,"Example device")',sandbox);
 const readRole=findDeep(settingsRoot,"Als normale Steckdose einrichten");assert.ok(readRole&&readRole.click);await readRole.click();
 assert.deepEqual(rolePosts,[["/api/shelly-role-preview",{slot:1,label:"Example device"}]]);
 const setRole=findDeep(settingsRoot,"Nur gewöhnliche Last – Rolle speichern");
 assert.ok(setRole&&setRole.click);await setRole.click();
 assert.deepEqual(rolePosts[1],["/api/shelly-role-general",{slot:1,label:"Example device",proof:"role-proof",ordinary_load_only:true}]);
 await setRole.click();assert.equal(rolePosts.length,2);assert.equal(switchPosts.length,2);


 await vm.runInContext('runShellyDiscovery()',sandbox);
 assert.ok(elements["shelly-discovery-list"].children.some(c=>c.children[1]?.textContent.includes("Nicht angekündigt")));
 assert.ok(elements["shelly-discovery-list"].children.some(c=>c.children[1]?.textContent.includes("192.168.10.23")));
 const candidate=elements["shelly-discovery-list"].children.find(c=>c.children[1]?.textContent.includes("192.168.10.23"));
 const admission=candidate.children.find(c=>c.textContent==="Aufnahme vorbereiten");
 assert.ok(admission&&admission.click,"new candidate has explicit enrollment action");
 assert.equal(enrollmentPosts.length,0);
 await admission.click();
 assert.deepEqual(enrollmentPosts,[["/api/shelly-enrollment-preview",{address:"192.168.10.23"}]]);
 assert.equal(elements["shelly-enrollment-panel"].hidden,false);
 elements["shelly-enrollment-label"].value="New plug";
 await vm.runInContext("submitShellyEnrollment()",sandbox);
 assert.deepEqual(enrollmentPosts[1],["/api/shelly-enroll",{address:"192.168.10.23",label:"New plug",proof:"123.proof"}]);
 assert.equal(elements["shelly-enrollment-panel"].hidden,true);
 elements["shelly-probe-address"].value="192.168.10.24";await vm.runInContext('runShellyProbe()',sandbox);
 assert.ok(elements["shelly-probe-result"].textContent.includes("Andere Adresse"));
 assert.equal(elements["shelly-sensor-list"].children.length,3);
 assert.ok(elements["shelly-sensor-list"].children[0].children[1].textContent.includes("0,0 °C"));
 assert.ok(!elements["shelly-sensor-list"].children[1].children[1].textContent.includes("88"));
 vm.runInContext('paintShellySensors({source:"shelly_cloud",state:"ok",readings:[{label:"Cloud-only",online:true,status_recent:true,temperature_c:20}]})',sandbox);
 assert.equal(elements["shelly-sensor-list"].children.length,0,"Cloud must not substitute for local sensor inventory");
 vm.runInContext("showLogin()",sandbox);
 assert.equal(elements["shelly-device-list"].children.length,0);
 assert.equal(elements["shelly-settings-list"].children.length,0);
 assert.equal(elements["shelly-settings-panel"].hidden,true);
 assert.equal(vm.runInContext("shellyFirmwareBaseline",sandbox),null);
 assert.equal(elements["shelly-discovery-list"].children.length,0);
 assert.equal(elements["shelly-probe-address"].value,"");
 assert.equal(elements["shelly-sensor-list"].children.length,0);
 vm.runInContext("showDashboard()",sandbox);
 await vm.runInContext("shellyRequest || Promise.resolve()",sandbox);
 assert.equal(elements["shelly-device-list"].children.length,2,"reauthentication must reload the selected Shelly workspace without manual action");
 assert.equal(elements["shelly-sensor-list"].children.length,3);
 // Service worker must not delete unrelated apps' caches or cache private API data.
 let listeners={},deleted=[];
 const sw={self:{addEventListener:(name,fn)=>listeners[name]=fn,location:{origin:"http://localhost:8780"},clients:{claim(){}}},caches:{keys:async()=>["unrelated-app","johome-shell-v10","johome-shell-v12","johome-shell-v13","johome-shell-v14","johome-shell-v15","johome-shell-v16","johome-shell-v17"],delete:async key=>deleted.push(key)},URL,Promise};
 vm.runInNewContext(fs.readFileSync(path.join(root,"sw.js"),"utf8"),sw);
 let work;listeners.activate({waitUntil:p=>work=p});await work;
 assert.deepEqual(deleted,["johome-shell-v10","johome-shell-v12","johome-shell-v13","johome-shell-v14","johome-shell-v15","johome-shell-v16","johome-shell-v17"]);
 for(const url of ["http://localhost:8780/api/overview","http://localhost:8780/api/shelly-devices","http://localhost:8780/api/shelly-sensors","http://localhost:8780/api/shelly-device-settings?slot=1&label=Example%20device","http://localhost:8780/api/shelly-discovery","http://localhost:8780/api/shelly-device-probe?address=192.168.10.24","http://localhost:8780/api/jodata","http://localhost:8780/api/temperature-history?range=24h","http://localhost:8780/api/temperature-history?range=24h&source=local"]){
  listeners.fetch({request:{method:"GET",url},respondWith(){assert.fail("private API must not be cached");}});
 }
 console.log("JoHome dashboard refresh, missing data, logout and static-only cache tests passed");
})().catch(err=>{console.error(err);process.exitCode=1;});
