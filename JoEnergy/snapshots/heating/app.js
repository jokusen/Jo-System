// SPDX-License-Identifier: EUPL-1.2
"use strict";
/* Original JoEnergy technical heating tab, evaluated local copies only. */
(() => {
const hEl=id=>document.getElementById(id);
let generation=0, data=null, end=null;
const finite=v=>typeof v==="number"&&Number.isFinite(v);
const int=(v,lo,hi)=>Number.isSafeInteger(v)&&v>=lo&&v<=hi;
const text=(v,fallback="—",max=180)=>typeof v==="string"&&v.length&&v.length<=max?v:fallback;
const fcText=fc=>"FC"+String(fc).padStart(2,"0");
function heatingValue(v,units=""){
  const unit=text(units,"",20);if(typeof v==="boolean")return v?"Ein":"Aus";
  if(finite(v))return new Intl.NumberFormat("de-DE",{maximumFractionDigits:3}).format(v)+(unit?" "+unit:"");
  return text(v);
}
function observed(row){
  const time=JoSnapshot.date(row&&row.observed_at);return time&&time<=end?time:null;
}
function fresh(row,metric=false){
  return !!(row&&row.fresh===true&&observed(row)&&(metric?row.confirmed===false:row.quality==="current"&&(row.capture_state===undefined||row.capture_state==="current")));
}
function heatingAge(row,metric=false){
  const stamp=observed(row);if(!stamp)return "Beobachtung nicht belegbar";
  const age=Math.floor((end-stamp)/1000);
  const reason=metric?"":text(row.capture_state||row.quality,"",128);
  const label=fresh(row,metric)?(metric?"Zum Kopierstand gültig gemeldet, unbestätigt":"Zum Kopierstand gültig gemeldet"):"Historisch / nicht verlässlich";
  return label+" · "+age+" s vor Kopierstand"+(reason&&reason!=="current"?" · "+reason:"")+" · "+stamp.toISOString();
}
const rowValue=row=>row?heatingValue(row.value,row.units):"—";
function heatingMetric(parent,item,label,metric=false){
  const outer=document.createElement("div");outer.className="heating-reading"+(!fresh(item,metric)?" stale":"");
  const heading=document.createElement("div");heading.className="small-label";heading.textContent=label;
  const value=document.createElement("strong");value.textContent=fresh(item,metric)?rowValue(item):"—";
  const note=document.createElement("span");note.className="heat-metric-age";note.textContent=heatingAge(item,metric);
  outer.append(heading,value,note);parent.append(outer);
}
function heatingTile(rows,key,unit,fc,addr){
  const row=rows.find(r=>r.unit===unit&&r.fc===fc&&r.address0===addr);
  hEl(key).textContent=fresh(row)?rowValue(row):"—";hEl(key+"-age").textContent=heatingAge(row);
}
function heatRow(cells,parent,stale=false,source=""){
  const tr=document.createElement("tr");if(stale)tr.className="stale";
  cells.forEach((v,i)=>{const td=document.createElement("td");td.textContent=String(v);
    if(i===1&&source){const hint=document.createElement("small");hint.textContent=source;td.append(hint);}tr.append(td);});parent.append(tr);
}
function validate(d){
  if(!JoSnapshot.object(d.roles)||!JoSnapshot.object(d.report))throw new Error("Rollen oder Bericht fehlen.");
  const r=d.report,roles=d.roles,s=JoSnapshot.date(d.as_of),rs=JoSnapshot.date(r.as_of);
  if(!int(roles.heating_unit,1,247)||!int(roles.meter_unit,1,247)||roles.heating_unit===roles.meter_unit||!rs||+rs!==+s||r.control_enabled!==false||r.provenance_verified!==false||!JoSnapshot.object(r.cop)||r.cop.confirmed!==false)throw new Error("Berichtsrollen, Zeit oder Unbestätigt-Kennzeichnung ungültig.");
  if(!["register_copy","passive_capture_copy"].includes(d.source_kind))throw new Error("Unbekannte Berichtsart.");
  const units=new Set([roles.heating_unit,roles.meter_unit]),seen=new Set();
  for(const row of JoSnapshot.rows(r.registers)){
    const t=JoSnapshot.date(row.observed_at),key=[row.unit,row.fc,row.address0].join(":");
    if(!units.has(row.unit)||!int(row.fc,1,4)||!int(row.address0,0,65535)||!int(row.raw,0,row.fc<=2?1:65535)||!t||t>s||seen.has(key))throw new Error("Ungültiger Registerbeleg.");seen.add(key);
  }
  for(const name of ["metrics","meter"]){
    if(!JoSnapshot.object(r[name]))throw new Error("Ungültige Auswertung.");
    for(const row of Object.values(r[name]))if(row!==null&&(!JoSnapshot.object(row)||row.confirmed!==false||!JoSnapshot.date(row.observed_at)||JoSnapshot.date(row.observed_at)>s))throw new Error("Ungültiger unbestätigter Messwert.");
  }
  if(d.source_kind==="passive_capture_copy"){
    if(!JoSnapshot.object(r.capture_quality)||!["no_capture_frames","no_matched_reads","provisional_read_pairs"].includes(r.capture_status))throw new Error("Mitschnittstatus fehlt.");
    for(const q of JoSnapshot.rows(r.queries))if(!units.has(q.unit)||!int(q.fc,1,4)||!int(q.address0,0,65535)||!int(q.quantity,1,2000)||!int(q.count,1,Number.MAX_SAFE_INTEGER)||!JoSnapshot.date(q.last_observed)||JoSnapshot.date(q.last_observed)>s)throw new Error("Ungültige Anfragedaten.");
  }
  return d;
}
function refreshHeatingRegisterTable(){
  if(!data)return;
  const r=data.report,roles=data.roles,selection=hEl("heating-filter").value,all=r.registers;
  const rows=all.filter(x=>selection==="all"||(selection==="lg"&&x.unit===roles.heating_unit)||(selection==="meter"&&x.unit===roles.meter_unit)||(selection.startsWith("fc")&&x.fc===Number(selection.slice(2))));
  const tbody=hEl("heating-register-rows");tbody.replaceChildren();
  for(const x of rows)heatRow([(x.unit===roles.heating_unit?"LG":"Eastron")+" · Unit "+x.unit+" · "+fcText(x.fc),text(x.reference)+" · "+text(x.label),rowValue(x),x.raw,heatingAge(x)],tbody,!fresh(x),text(x.source,""));
  const q=r.capture_quality;
  const count=v=>int(v,0,Number.MAX_SAFE_INTEGER)?String(v):"—";
  hEl("heating-register-summary").textContent=rows.length+" / "+all.length+" Register angezeigt · "+(data.source_kind==="passive_capture_copy"?
    count(q.frames)+" Rahmen · "+count(q.timeouts)+" Antwort-Timeouts · "+count(q.exceptions)+" Modbus-Fehler · "+count(q.unmatched_responses)+" unzugeordnete Antworten.":"Keine Mitschnitt-Qualitätszähler in dieser Registerkopie.");
}
function drawHeating(d){
  data=d;end=JoSnapshot.date(d.as_of);const r=d.report,rows=r.registers,u=d.roles.heating_unit,m=d.roles.meter_unit;
  hEl("heating-live").textContent="Lokale Kopie · kein Live-Zugriff";
  const captureLabels={no_capture_frames:"keine Rahmen",no_matched_reads:"keine zugeordneten Antworten",provisional_read_pairs:"vorläufig zugeordnete Lesepaare"};
  hEl("heating-source").textContent="Kopierstand: "+end.toISOString()+" · LG Unit "+u+" · Eastron Unit "+m+" · "+(d.source_kind==="passive_capture_copy"?"historischer passiver Mitschnitt ("+captureLabels[r.capture_status]+")":"historische Registerauswertung ohne Anfragedaten");
  for(const [key,addr] of [["heat-mode",1],["heat-flow",3],["heat-return",2],["heat-outside",12],["heat-dhw",5],["heat-volume",8]])heatingTile(rows,key,u,4,addr);
  const statuses=hEl("heating-statuses");statuses.replaceChildren();
  for(const [fc,addr] of [[4,0],[4,13],[3,0],[3,1],[3,2],[3,8],[4,7],[4,4],[1,0],[1,1],[2,1],[2,3],[2,4],[2,5],[2,10],[2,11],[2,12]]){
    const x=rows.find(v=>v.unit===u&&v.fc===fc&&v.address0===addr);if(x)heatingMetric(statuses,x,text(x.label));
  }
  if(!statuses.children.length)heatingMetric(statuses,null,"Betriebsdaten nicht vorhanden");
  const sections=[[
    "heating-energy",r.metrics,[["electric_total","Verbrauch gesamt (intern)"],["electric_heating","Verbrauch Heizen (intern)"],["electric_dhw","Verbrauch Warmwasser (intern)"],["electric_cooling","Verbrauch Kühlen (intern)"],["electrical_power_candidate","Elektrische Momentanleistung (prüfen)"]]],
    ["heating-meter",r.meter,[["active_power_w","Gesamtwirkleistung"],["import_kwh","Strombezug"],["export_kwh","Stromeinspeisung"]]],
    ["heating-thermal",r.metrics,[["thermal_power_candidate","Mögliche thermische Momentanleistung"],["thermal_total_candidate","Mögliche kumulierte Wärmeenergie"]]]];
  for(const [id,group,keys] of sections){const box=hEl(id);box.replaceChildren();for(const [key,label] of keys)heatingMetric(box,group[key],label,true);}
  const cop=r.cop;
  hEl("heating-cop-heat").textContent=finite(cop.heat_output_estimate_w)?heatingValue(cop.heat_output_estimate_w,"W"):"—";
  hEl("heating-cop-value").textContent=finite(cop.cop_estimate)?heatingValue(cop.cop_estimate):"—";
  hEl("heating-cop-lg").textContent=finite(cop.lg_heat_register_w)?heatingValue(cop.lg_heat_register_w,"W"):"—";
  hEl("heating-cop-lg-compare").textContent=finite(cop.lg_difference_percent)?heatingValue(cop.lg_difference_percent,"%")+" Abweichung zur Näherung":"Register nicht synchron bestätigt";
  hEl("heating-cop-status").textContent=finite(cop.cop_estimate)?"Unbestätigte Schätzung":"Nicht auswertbar";
  hEl("heating-cop-note").textContent=text(cop.reason,"Keine auswertbare Schätzung.",500);
  refreshHeatingRegisterTable();const tbody=hEl("heating-query-rows");tbody.replaceChildren();
  const capture=d.source_kind==="passive_capture_copy";hEl("heating-query-note").textContent=capture?"Nur im ausgewählten Mitschnitt beobachtete Abfragegruppen.":"Keine Anfragemetadaten in dieser Registerkopie.";
  if(capture)for(const q of r.queries)heatRow([(q.unit===u?"LG":"Eastron")+" · Unit "+q.unit,fcText(q.fc),q.address0,q.quantity,q.count+" ×"],tbody);
}
function clear(error=""){data=null;end=null;hEl("dashboard").classList.add("hidden");hEl("login-error").textContent=error;}
async function load(){const own=++generation;clear();try{const d=validate(await JoSnapshot.read(hEl("key").files[0],"joenergy.heating-copy/v1"));if(own!==generation)return;drawHeating(d);hEl("dashboard").classList.remove("hidden");}catch(e){if(own===generation)clear("Kopie nicht lesbar: "+String(e.message));}}
hEl("key").addEventListener("change",()=>{generation++;clear();});hEl("login-button").addEventListener("click",load);hEl("heating-filter").addEventListener("change",refreshHeatingRegisterTable);clear();
})();
