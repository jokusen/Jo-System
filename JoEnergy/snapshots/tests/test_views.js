// SPDX-License-Identifier: EUPL-1.2
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const base=path.join(__dirname,"..");
function view(name){
 const html=fs.readFileSync(path.join(base,name,"index.html"),"utf8");
 const ids=[...html.matchAll(/\bid="([^"]+)"/g)].map(m=>m[1]);
 assert.equal(new Set(ids).size,ids.length);
 const operations=[];
 class Element{
   constructor(){this.textContent="";this.className="";this.style={};this.children=[];this.lastChild={textContent:""};this.handlers={};this.classes=new Set();
     this.classList={add:(k)=>this.classes.add(k),remove:(k)=>this.classes.delete(k),toggle:(k,on)=>on?this.classes.add(k):this.classes.delete(k)};
   }
   append(...items){this.children.push(...items);}
   replaceChildren(...items){this.children=items;}
   addEventListener(name,fn){this.handlers[name]=fn;}
   getBoundingClientRect(){return {width:650,height:250};}
   getContext(){return new Proxy({}, {get(_,key){return (...args)=>operations.push([key,...args]);}});}
   setAttribute(){}
   querySelectorAll(){return [];}
 }
 const nodes=Object.fromEntries(ids.map(id=>[id,new Element()]));
 const document={getElementById(id){assert.ok(nodes[id],id);return nodes[id];},querySelector(){return new Element();},createElement(){return new Element();}};
 const context={document,window:{addEventListener(){},devicePixelRatio:1},devicePixelRatio:1,Intl,Date,console,
   fetch(){throw new Error("network forbidden");},localStorage:{getItem(){throw new Error("storage forbidden");}}};
 vm.createContext(context);
 vm.runInContext(fs.readFileSync(path.join(base,"snapshot.js"),"utf8"),context);
 vm.runInContext(fs.readFileSync(path.join(base,name,"app.js"),"utf8"),context);
 const submit=name==="display"?nodes["login-form"].handlers.submit:nodes["login-button"].handlers.click;
 return {nodes,operations,load:async (data)=>{
   nodes.key.files=[{size:JSON.stringify(data).length,text:async()=>JSON.stringify(data)}];
   await submit({preventDefault(){}});
 }};
}
const fixture=name=>JSON.parse(fs.readFileSync(path.join(base,"examples",name)));
(async()=>{
 const d=view("display");
 await d.load(fixture("energy-copy.json"));
 assert.equal(d.nodes.dashboard.classes.has("hidden"),false);
 assert.equal(d.nodes["grid-state"].textContent,"Netzeinspeisung");
 assert.equal(d.nodes["ev-power"].textContent,"0 W");
 assert.equal(d.nodes["home-power"].textContent,"—");
 assert.equal(d.nodes["cost-today"].textContent,"1,00 €");
 assert.ok(d.nodes.connection.textContent.includes("kein Live-Zugriff"));
 const wrong=fixture("energy-copy.json");
 delete wrong.status.tariff_eur_per_kwh;wrong.status.solar.ac_power_w=null;
 await d.load(wrong);
 assert.equal(d.nodes["cost-today"].textContent,"—");
 assert.equal(d.nodes["solar-power"].textContent,"—");
 wrong.history.history.reverse();
 await d.load(wrong);
 assert.ok(d.nodes.dashboard.classes.has("hidden"));
 assert.ok(d.nodes["login-error"].textContent);
 const m=view("monitor");
 await m.load(fixture("monitor-copy.json"));
 assert.equal(m.nodes.dashboard.classes.has("hidden"),false);
 assert.equal(m.nodes["critical-count"].textContent,1);
 assert.equal(m.nodes["gpu-temp"].textContent,"—");
 assert.ok(m.nodes["connect-state"].lastChild.textContent.includes("kein Live-Zugriff"));
 await m.load({schema:"jostage.monitor-copy/v1",as_of:"2026-01-01T10:00:00Z",health:{available:true}});
 assert.equal(m.nodes.overall.textContent,"Unvollständige Zustandskopie");
 assert.equal(m.nodes.cpu.textContent,"—");
 const storageUnknown=fixture("monitor-copy.json");
 storageUnknown.health.alerts=[];storageUnknown.health.storage=[{name:"Example volume",used_pct:null,free_bytes:null}];
 await m.load(storageUnknown);
 assert.equal(m.nodes.overall.textContent,"Unvollständige Zustandskopie");
 storageUnknown.health.storage=[{name:"Example volume",used_pct:99,free_bytes:100}];
 await m.load(storageUnknown);
 assert.equal(m.nodes.overall.textContent,"Hinweise erkannt");
 storageUnknown.health.storage[0].used_pct=45;
 delete storageUnknown.health.drives[0].failing;
 await m.load(storageUnknown);
 assert.equal(m.nodes.drives.children[0].children[0].children[1].textContent,"SMART unbekannt");
 assert.ok(m.nodes.drives.children[0].children[0].children[1].className.includes("warn"));
 const stale=fixture("monitor-copy.json");
 stale.health.alerts=[];stale.health.drives[0].smart_quality="stale";
 await m.load(stale);
 assert.equal(m.nodes.overall.textContent,"Unvollständige Zustandskopie");
 assert.equal(m.nodes.drives.children[0].children[0].children[1].textContent,"SMART unbekannt");
 assert.ok(m.nodes.drives.children[0].children[1].textContent.includes("SMART-Cache veraltet"));
 await m.load({schema:"wrong"});
 assert.ok(m.nodes.dashboard.classes.has("hidden"));
 assert.ok(m.nodes["login-error"].textContent);
 const hd=fixture("monitor-detail-copy.json");
 await m.load(hd);assert.equal(m.nodes.dashboard.classes.has("hidden"),false);
 const details=m.nodes["hardware-details"].children;
 const detailText=details.map(x=>[...x.children[0].children.map(y=>y.textContent),x.children[1]?.textContent||""].join(" ")).join(" ");
 assert.ok(detailText.includes("3.200 MHz"));assert.ok(detailText.includes("C0: 0 %"));
 assert.ok(detailText.includes("0 W · 0 % Lüfter"));assert.ok(detailText.includes("RX 0 B/s"));
 assert.ok(detailText.includes("Fehler RX/TX 0/2"));assert.ok(detailText.includes("Unbekannt"));
 assert.ok(!detailText.includes("private-path"));
 const wrongDetails=JSON.parse(JSON.stringify(hd));wrongDetails.health.details.observed_ts-=1;
 await m.load(wrongDetails);assert.ok(m.nodes.dashboard.classes.has("hidden"));
 const wrongPoint=JSON.parse(JSON.stringify(hd));wrongPoint.health.points[0].quality="invalid_snapshot";
 await m.load(wrongPoint);assert.ok(m.nodes.dashboard.classes.has("hidden"));
 const staleAge=JSON.parse(JSON.stringify(hd));staleAge.as_of="2026-01-01T10:05:00Z";
 await m.load(staleAge);assert.ok(m.nodes["hardware-detail-status"].textContent.includes("veraltet"));
 const staleDetails=JSON.parse(JSON.stringify(hd));staleDetails.health.stale=true;
 await m.load(staleDetails);assert.ok(m.nodes["hardware-detail-status"].textContent.includes("veraltet"));
 await m.load(fixture("monitor-copy.json"));assert.ok(m.nodes["hardware-detail-status"].textContent.includes("Keine Hardwaredetails"));
 const pc=view("pc");
 await pc.load(fixture("pc-copy.json"));
 assert.equal(pc.nodes.dashboard.classes.has("hidden"),false);
 assert.equal(pc.nodes["pc-cpu"].textContent,"0 %");
 assert.ok(pc.nodes["pc-live"].textContent.includes("kein Live-Zugriff"));
 assert.equal(pc.nodes["pc-updates"].children[0].children[0].children[1].textContent,"Aktiv gemeldet");
 assert.ok(pc.nodes["pc-update-source"].textContent.includes("ohne Zeitbindung"));
 const unknown={schema:"joenergy.pc-copy/v1",as_of:"2026-01-01T10:00:00Z",pc:{updates:{},volumes:[{name:"Example volume",mounted:null}]}};
 await pc.load(unknown);
 assert.equal(pc.nodes["pc-cpu"].textContent,"—");
 assert.equal(pc.nodes["pc-volumes"].children[0].children[0].children[1].textContent,"Unbekannt");
 assert.equal(pc.nodes["pc-updates"].children[0].children[0].children[1].textContent,"Unbekannt");
 assert.ok(!pc.nodes["pc-alerts"].textContent.includes("gesund"));
 await pc.load({...unknown,pc:{volumes:[null]}});
 assert.equal(pc.nodes.dashboard.classes.has("hidden"),true);
 assert.ok(pc.nodes["login-error"].textContent);
 const hv=view("heating");hv.nodes["heating-filter"].value="all";
 const hc=fixture("heating-copy.json");await hv.load(hc);
 assert.equal(hv.nodes.dashboard.classes.has("hidden"),false);
 assert.equal(hv.nodes["heat-flow"].textContent,"35 °C");
 assert.equal(hv.nodes["heat-outside"].textContent,"—");
 assert.ok(hv.nodes["heat-outside-age"].textContent.includes("response_timeout"));
 assert.equal(hv.nodes["heating-cop-value"].textContent,"2,32");
 assert.equal(hv.nodes["heating-cop-status"].textContent,"Unbestätigte Schätzung");
 assert.equal(hv.nodes["heating-query-rows"].children.length,4);
 assert.equal(hv.nodes["heating-register-rows"].children.length,hc.report.registers.length);
 hv.nodes["heating-filter"].value="meter";hv.nodes["heating-filter"].handlers.change();
 assert.equal(hv.nodes["heating-register-rows"].children.length,2);
 const badHeating=JSON.parse(JSON.stringify(hc));badHeating.report.provenance_verified=true;
 await hv.load(badHeating);assert.ok(hv.nodes.dashboard.classes.has("hidden"));assert.ok(hv.nodes["login-error"].textContent);
 const vv=view("vehicles"),vc=fixture("vehicle-copy.json");
 await vv.load(vc);assert.equal(vv.nodes.dashboard.classes.has("hidden"),false);
 assert.equal(vv.nodes["vehicle-ev-price"].textContent,"1,25 €/100 km");
 assert.equal(vv.nodes["vehicle-clio-price"].textContent,"11,25 €/100 km");
 assert.ok(vv.nodes["vehicle-ev-coverage"].textContent.includes("1 mit Lücken"));
 assert.ok(vv.nodes["vehicle-difference"].textContent.includes("10,00 €"));
 assert.ok(vv.nodes["vehicle-odo-reminder-title"].textContent.includes("Februar 2026"));
 assert.equal(vv.nodes["ev-odo-list"].children.length,2);
 const empty={schema:"joenergy.vehicle-copy/v1",as_of:"2026-02-01T00:00:00Z",timezone:"Europe/Berlin",report:{read_only_meter:true,manual_records_local:true,ev:{entries:[],intervals:[],rated_intervals:0,unrated_intervals:0,gapped_intervals:0,all_recorded_intervals_rated:false,odometer_reminder:{due:true,status:"first_entry",current_month:"2026-02",last_recorded_at:null,months_since_last:null}},clio:{entries:[],full_tank_periods:0}}};
 await vv.load(empty);assert.equal(vv.nodes["vehicle-ev-price"].textContent,"— €/100 km");assert.equal(vv.nodes["vehicle-clio-price"].textContent,"— €/100 km");
 const badVehicle=JSON.parse(JSON.stringify(vc));badVehicle.report.ev.odometer_reminder.status="complete";badVehicle.report.ev.odometer_reminder.due=false;
 await vv.load(badVehicle);assert.ok(vv.nodes.dashboard.classes.has("hidden"));assert.ok(vv.nodes["login-error"].textContent);
 const av=view("analytics"),ac=fixture("analytics-copy.json");
 await av.load(ac);assert.equal(av.nodes.dashboard.classes.has("hidden"),false);
 assert.equal(av.nodes["month-title"].textContent,"Monatsübersicht 2026-02");
 assert.equal(av.nodes["month-import"].textContent,"0,427 kWh");
 assert.equal(av.nodes["month-export"].textContent,"0,00 kWh");
 assert.equal(av.nodes["month-cost"].textContent,"≈ 0,11 €");
 assert.equal(av.nodes["week-days"].children.length,7);
 assert.equal(av.nodes["week-days"].children[0].children[1].textContent,"Keine Messintervalle");
 assert.equal(av.nodes["load-max"].textContent,"2.800 W");
 assert.equal(av.nodes["load-peaks"].children.length,2);
 const badAnalytics=JSON.parse(JSON.stringify(ac));badAnalytics.week.days[6].import_kwh=0;
 await av.load(badAnalytics);assert.ok(av.nodes.dashboard.classes.has("hidden"));assert.ok(av.nodes["login-error"].textContent);
 const badTime=JSON.parse(JSON.stringify(ac));badTime.load.to="2026-01-31T23:49:00Z";
 await av.load(badTime);assert.ok(av.nodes.dashboard.classes.has("hidden"));
 const zeroTariff=JSON.parse(JSON.stringify(ac));for(const c of [zeroTariff.month,zeroTariff.week]){c.tariff_eur_per_kwh=0;c.estimated_import_cost_eur=0;for(const d of c.days)if(d.import_kwh!==null)d.tariff_cost_eur=0;}
 await av.load(zeroTariff);assert.equal(av.nodes["month-cost"].textContent,"≈ 0,00 €");
 console.log("Original local-copy views, valid/unknown/error paths and no network/storage: PASS");
})().catch(err=>{console.error(err);process.exitCode=1;});
