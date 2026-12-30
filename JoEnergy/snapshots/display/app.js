// SPDX-License-Identifier: EUPL-1.2
"use strict";
/* Original JoEnergy display, adapted to operator-selected historical copies only. */
const $=id=>document.getElementById(id);
const fmt=new Intl.NumberFormat("de-DE",{maximumFractionDigits:0});
const decimal=new Intl.NumberFormat("de-DE",{minimumFractionDigits:2,maximumFractionDigits:2});
const shortTime=new Intl.DateTimeFormat("de-DE",{hour:"2-digit",minute:"2-digit",timeZone:"Europe/Berlin"});
const dateFormat=new Intl.DateTimeFormat("de-DE",{weekday:"long",day:"2-digit",month:"long",year:"numeric",timeZone:"Europe/Berlin"});
const ENERGY_BALANCE_VERIFIED=false; // Release gate: only after metering/topology cross-check.
let status=null, solarDay=null, historyDay=null, heating=null, selected=null, generation=0;
function set(id,value){$(id).textContent=value;}
function numeric(v){return typeof v==="number"&&Number.isFinite(v);}
function power(v){return numeric(v)?(Math.abs(v)>=1000?decimal.format(v/1000)+" kW":fmt.format(v)+" W"):"—";}
function energy(v){return numeric(v)?decimal.format(v)+" kWh":"—";}
function available(r,field="power_w"){return r&&r.available===true&&r.online===true&&r.fresh===true&&numeric(r[field]);}
function srcLabel(r,field="power_w"){return available(r,field)?"Zum Stand gültig":r&&r.available&&r.online?"Veraltet":r&&r.available?"Offline":"Fehlt";}
function safeDate(v){return JoSnapshot.date(v);}
function ageLabel(r){return r&&numeric(r.age_seconds)?Math.round(r.age_seconds)+" Sek. vor Kopierstand":"kein aktueller Wert";}
function flag(id,ok){$(id).className=ok?"good":"off";}
function clock(at){set("greeting","Tag");set("date",dateFormat.format(at));set("clock",shortTime.format(at));}
function setLive(text,ok){set("connection",text);$("live-dot").className="live-dot "+(ok?"ok":"bad");}
function drawStatus(d){
 const readings=d.readings||{},grid=readings.house||{},ev=readings.ev||{},pv=d.solar||{};
 const goodGrid=available(grid),goodSolar=available(pv,"ac_power_w"),goodEV=available(ev);
 const exporting=goodGrid&&grid.power_w<0;
 set("grid-power",goodGrid?power(Math.abs(grid.power_w)):"—");
 set("grid-state",goodGrid?(exporting?"Netzeinspeisung":"Netzbezug"):"Netzsaldo nicht aktuell");
 set("grid-direction",goodGrid?(exporting?"Haus → Netz":"Netz → Haus"):"Netz ↔ Haus");
 $("grid-flow").className="flow-path "+(goodGrid?(exporting?"forward":"reverse"):"");
 set("solar-power",goodSolar?power(pv.ac_power_w):"—");
 set("solar-state",goodSolar?"PV · AC-Leistung":"Keine gültige PV-Messung");
 $("solar-flow").className="flow-path "+(goodSolar&&pv.ac_power_w>1?"forward":"");
 const timestamps=[safeDate(grid.observed_at),safeDate(pv.observed_at)];
 const aligned=timestamps[0]&&timestamps[1]&&Math.abs(timestamps[0].getTime()-timestamps[1].getTime())<=30000;
 const balance=goodGrid&&goodSolar&&aligned&&ENERGY_BALANCE_VERIFIED?grid.power_w+pv.ac_power_w:null;
 set("home-power",numeric(balance)&&balance>=0?power(balance):"—");
 set("home-state",numeric(balance)&&balance>=0?"Aus PV und Netz berechnet":"Nicht unabhängig validiert");
 set("ev-power",goodEV?power(ev.power_w):"—");
 set("ev-state",goodEV?"Zum Stand gültig · "+ageLabel(ev):srcLabel(ev));
 set("measure-age",goodGrid?"Netzzähler "+ageLabel(grid):"Kein aktueller Netzsaldo");
 set("pv-note",goodSolar?"PV zum Stand gültig · "+ageLabel(pv):pv.periodic===true&&numeric(pv.last_sample_ac_power_w)?"Letzte periodische PV-Messung: "+power(pv.last_sample_ac_power_w)+" · "+ageLabel(pv):(pv.reason||"Keine gültige aktuelle PV-AC-Messung"));
 $("pv-dot").className="status-point "+(goodSolar?"ok":"");
 set("flow-status",goodGrid?"Netz zum Stand gültig"+(goodSolar?" · PV gültig":" · PV fehlt"):"Messung prüfen");
 set("src-house",srcLabel(grid));set("src-solar",srcLabel(pv,"ac_power_w"));set("src-ev",srcLabel(ev));
 flag("src-house",goodGrid);flag("src-solar",goodSolar);flag("src-ev",goodEV);
 const quality=d.quality||{},bad=!goodGrid||(numeric(quality.warning_count)&&quality.warning_count>0);
 $("quality-led").className="quality-led "+(bad?"bad":"ok");
 set("quality-text",bad?"Mindestens eine Netz-Messquelle ist gestört oder veraltet. Fehlende Werte werden nicht ersetzt.":goodSolar?"Netz- und PV-Daten waren zum Kopierstand gültig.":"Netzmessung war zum Kopierstand gültig; PV-Wert fehlt.");
 setLive("LOKALE KOPIE · kein Live-Zugriff",false);
 set("last-update","Kopierstand "+safeDate(selected.as_of).toISOString());
}
function drawSolar(d){
 const fresh=status&&available(status.solar||{},"ac_power_w");
 const pv=status?.solar||{};
 const watt=fresh?pv.ac_power_w:null;
 set("pv-disc-number",power(watt));
 set("pv-today",energy(d.generation_kwh));
 set("pv-coverage",numeric(d.coverage_percent)?fmt.format(d.coverage_percent)+" %":"—");
 set("pv-quality",numeric(d.generation_kwh)?"Aus gemessenen AC-Intervallen, ohne Hochrechnung":"Keine nachgewiesene AC-Erzeugungszeitreihe");
 const rated=selected.pv_rated_w;
 set("pv-capacity",numeric(rated)&&rated>0?power(rated):"—");
 const ratio=numeric(watt)&&numeric(rated)&&rated>0?Math.min(1,Math.max(0,watt/rated)):0;
 document.querySelector(".disc-accent").setAttribute("stroke-dasharray",String((ratio*302).toFixed(1))+" 302");
}
function drawHistory(d){
 const today=d.today||{},house=today.house||{};
 set("import-today",energy(house.import_kwh));
 set("export-today",energy(house.export_kwh));
 const tariff=status&&numeric(status.tariff_eur_per_kwh)&&status.tariff_eur_per_kwh>=0?status.tariff_eur_per_kwh:null;
 set("cost-today",numeric(house.import_kwh)&&numeric(tariff)?decimal.format(house.import_kwh*tariff)+" €":"—");
 set("tariff",numeric(tariff)?decimal.format(tariff*100)+" ct/kWh":"Kein Tarif angegeben");
 set("import-note",numeric(house.coverage_percent)?"Abdeckung "+fmt.format(house.coverage_percent)+" % · keine Hochrechnung":"Keine vollständige Erfassung");
 drawChart(d);
}
function drawHeating(d){
 const v=d.meter&&d.meter.active_power_w;
 const trusted=v&&v.confirmed===true&&v.fresh===true&&numeric(v.value);
 set("heating-power",trusted?power(v.value):"—");
 set("heating-note",trusted?"Eastron-Wirkleistung · "+ageLabel(v):"Bestätigte Eastron-Messung zum Kopierstand fehlt. COP-Schätzung wird nicht als Messwert ausgegeben.");
}
function drawChart(d){
 const canvas=$("chart"),ctx=canvas.getContext("2d");
 const rect=canvas.getBoundingClientRect(),w=Math.max(rect.width||300,260),h=265,pr=Math.min(devicePixelRatio||1,2);
 canvas.width=Math.round(w*pr);canvas.height=Math.round(h*pr);ctx.setTransform(pr,0,0,pr,0,0);
 ctx.clearRect(0,0,w,h);
 const left=56,right=14,top=15,bottom=35,cw=w-left-right,ch=h-top-bottom;
 const end=safeDate(selected.as_of).getTime();const rows=(d.history||[]).filter(r=>safeDate(r.time)&&safeDate(r.time).getTime()>=end-86400000&&safeDate(r.time).getTime()<=end);const start=end-86400000;
 const values=[0];rows.forEach(r=>{if(numeric(r.house_w))values.push(r.house_w);if(numeric(r.ev_w))values.push(r.ev_w);});
 const extreme=Math.max(500,Math.ceil(Math.max(...values.map(Math.abs))/500)*500);
 const x=t=>left+(t-start)/86400000*cw, y=t=>top+(extreme-t)/(2*extreme)*ch;
 ctx.font="11px system-ui";ctx.fillStyle="#95a9bc";ctx.textAlign="right";
 for(let i=0;i<=4;i++){const val=extreme-i*extreme/2,yy=y(val);ctx.strokeStyle=val===0?"#60778b":"#2b4053";ctx.lineWidth=val===0?1.4:1;ctx.beginPath();ctx.moveTo(left,yy);ctx.lineTo(w-right,yy);ctx.stroke();ctx.fillText(Math.round(val/1000*10)/10+" kW",left-8,yy+4);}
 ctx.textAlign="center";for(let i=0;i<=4;i++){const t=start+i*86400000/4;ctx.fillText(shortTime.format(new Date(t)),x(t),h-10);}
 function line(key,color){let last=null;ctx.strokeStyle=color;ctx.lineWidth=2.5;ctx.lineJoin="round";ctx.lineCap="round";ctx.beginPath();for(const r of rows){const t=safeDate(r.time)?.getTime(),val=r[key];if(!numeric(val)||!numeric(t)||t<start||t>end){last=null;continue;}const xx=x(t),yy=y(val);if(last!==null&&t>last&&t-last<=(6*60*1000))ctx.lineTo(xx,yy);else ctx.moveTo(xx,yy);last=t;}ctx.stroke();}
 line("house_w","#71cafa");line("ev_w","#bcafff");
 if(!rows.length){ctx.fillStyle="#90a9bb";ctx.textAlign="center";ctx.fillText("Noch keine historischen Messdaten",w/2,h/2);}
}
function validate(d){
 for(const key of ["status","solar","history","heating"])if(!JoSnapshot.object(d[key]))throw new Error("Nicht alle vier Ansichtsbereiche vorhanden.");
 const readings=d.status.readings;
 if(readings!==undefined&&!JoSnapshot.object(readings))throw new Error("Messwerte ungültig.");
 if(d.history.today!==undefined&&!JoSnapshot.object(d.history.today))throw new Error("Tagesbericht ungültig.");
 JoSnapshot.ordered(JoSnapshot.rows(d.history.history||[]),r=>safeDate(r.time)?.getTime());
 if(d.history.history?.some(r=>safeDate(r.time).getTime()>safeDate(d.as_of).getTime()))throw new Error("Messwerte nach Kopierstand.");
 return d;
}
function clear(){
 selected=status=solarDay=historyDay=heating=null;
 $("dashboard").classList.add("hidden");setLive("Keine lokale Kopie",false);
}
$("login-form").addEventListener("submit",async e=>{
 e.preventDefault();const own=++generation;clear();set("login-error","");
 try{
   const d=validate(await JoSnapshot.read($("key").files[0],"joenergy.display-copy/v1"));
   if(own!==generation)return;
   selected=d;status=d.status;solarDay=d.solar;historyDay=d.history;heating=d.heating;
   $("dashboard").classList.remove("hidden");
   clock(safeDate(d.as_of));drawStatus(status);drawSolar(solarDay);drawHistory(historyDay);drawHeating(heating);
 }catch(e){if(own===generation){clear();set("login-error","Kopie nicht lesbar: "+String(e.message));}}
});
$("fullscreen").addEventListener("click",()=>{if(document.fullscreenElement)document.exitFullscreen?.();else document.documentElement.requestFullscreen?.();});
window.addEventListener("resize",()=>{if(historyDay)drawChart(historyDay);});
$("login").classList.remove("hidden");clear();
