// SPDX-License-Identifier: EUPL-1.2
"use strict";
/* Original month/week/load cards, using only existing evaluated historical reports. */
(()=>{
const el=id=>document.getElementById(id);
const text=(id,value)=>{el(id).textContent=value;};
const fmt=new Intl.NumberFormat("de-DE",{maximumFractionDigits:1});
const kfmt=new Intl.NumberFormat("de-DE",{minimumFractionDigits:2,maximumFractionDigits:3});
const money=new Intl.NumberFormat("de-DE",{minimumFractionDigits:2,maximumFractionDigits:2});
const nonnegative=v=>JoSnapshot.number(v)&&v>=0;
const nullable=v=>v===null||nonnegative(v);
const percent=v=>nonnegative(v)&&v<=100;
const count=v=>Number.isSafeInteger(v)&&v>=0;
const kwh=v=>nonnegative(v)?kfmt.format(v)+" kWh":"—";
const watts=v=>JoSnapshot.number(v)?fmt.format(v)+" W":"—";
const coverage=v=>percent(v)?fmt.format(v)+" %":"—";
const near=(a,b,tol)=>JoSnapshot.number(a)&&JoSnapshot.number(b)&&Math.abs(a-b)<=tol+1e-8;
const fail=()=>{throw new Error("Widersprüchliche historische Auswertung.");};
function localDay(at,zone){
  const parts=new Intl.DateTimeFormat("en-CA",{year:"numeric",month:"2-digit",day:"2-digit",timeZone:zone}).formatToParts(at);
  const fields=Object.fromEntries(parts.map(p=>[p.type,p.value]));
  return fields.year+"-"+fields.month+"-"+fields.day;
}
function previousDays(day,length){
  const at=new Date(day+"T00:00:00Z");
  return Array.from({length},(_,i)=>new Date(+at-(length-1-i)*86400000).toISOString().slice(0,10));
}
function validateCalendar(report,period,now,zone,expected){
  if(!JoSnapshot.object(report)||report.schema!=="joenergy.grid-calendar/v1"||report.period!==period||
     !JoSnapshot.date(report.as_of)||+JoSnapshot.date(report.as_of)!==+now||report.timezone!==zone||report.billing_grade!==false||
     report.controls_affected!==false||report.method!=="sampled_phase_netted_power"||typeof report.complete!=="boolean"||
     !nullable(report.tariff_eur_per_kwh)||(report.tariff_eur_per_kwh!==null&&report.tariff_eur_per_kwh>1000))fail();
  const days=JoSnapshot.rows(report.days,31);
  if(days.length!==expected.length)fail();
  let measured=0,eligible=0,complete=true,imported=0,exported=0,covered=0,elapsed=0,priorEnd=null;
  const counts=["gap_count","invalid_sample_count","out_of_order_count"];
  const sums=Object.fromEntries(counts.map(k=>[k,0]));
  for(let i=0;i<days.length;i++){
    const d=days[i],start=JoSnapshot.date(d.start_utc),end=JoSnapshot.date(d.end_utc);
    if(d.date!==expected[i]||!start||!end||end>now||end<start|| (priorEnd!==null&&+start!==priorEnd)||
       (+start!==+end&&(localDay(start,zone)!==d.date||localDay(new Date(+start-1000),zone)===d.date))||
       !nonnegative(d.elapsed_minutes)||!near(d.elapsed_minutes,(end-start)/60000,.051)||
       !nonnegative(d.covered_minutes)||d.covered_minutes>d.elapsed_minutes+.051||!percent(d.coverage_percent)||
       !nullable(d.import_kwh)||!nullable(d.export_kwh)||(d.import_kwh===null)!==(d.export_kwh===null)||
       !nullable(d.tariff_cost_eur)||typeof d.complete!=="boolean"||d.billing_grade!==false||
       d.method!=="sampled_phase_netted_power"||!count(d.sample_count)||!counts.every(k=>count(d[k])))fail();
    const has=d.import_kwh!==null;
    const status=+start===+end?"not_started":has?(d.complete?"mostly_complete":"partial"):"no_intervals";
    if(d.status!==status||(!has&&(d.covered_minutes!==0||d.complete||d.tariff_cost_eur!==null))||
       (status==="not_started"&&(has||d.sample_count!==0))||
       (has&&(!JoSnapshot.date(d.from)||!JoSnapshot.date(d.to)||+JoSnapshot.date(d.from)<+start||+JoSnapshot.date(d.to)>+end||
         +JoSnapshot.date(d.from)>=+JoSnapshot.date(d.to)||d.sample_count<2))||
       ((report.tariff_eur_per_kwh===null||!has)?d.tariff_cost_eur!==null:
          !near(d.tariff_cost_eur,d.import_kwh*report.tariff_eur_per_kwh,.0051)))fail();
    if(has){measured++;imported+=d.import_kwh;exported+=d.export_kwh;}
    if(status!=="not_started"){eligible++;complete=complete&&d.complete;}
    for(const k of counts)sums[k]+=d[k];
    covered+=d.covered_minutes;elapsed+=d.elapsed_minutes;priorEnd=+end;
  }
  if(priorEnd!==+now||report.days_with_data!==measured||report.complete!==(eligible>0&&complete)||
    !counts.every(k=>report[k]===sums[k])||!near(report.covered_minutes,covered,.051)||!near(report.elapsed_minutes,elapsed,.051)||
    !percent(report.coverage_percent)||!near(report.coverage_percent,days.length===1?days[0].coverage_percent:(elapsed?Math.min(100,100*covered/elapsed):0),.051)||
    (measured?(!near(report.import_kwh,imported,.00051)||!near(report.export_kwh,exported,.00051)):
       (report.import_kwh!==null||report.export_kwh!==null))||
    ((report.tariff_eur_per_kwh===null||!measured)?report.estimated_import_cost_eur!==null:
       !near(report.estimated_import_cost_eur,report.import_kwh*report.tariff_eur_per_kwh,.0051)))fail();
  return days;
}
function validateLoad(r,now){
  if(!JoSnapshot.object(r)||r.read_only!==true||r.billing_grade!==false||r.method!=="observed_grid_net_power_5min"||
    !JoSnapshot.date(r.to)||!JoSnapshot.date(r.from)||+JoSnapshot.date(r.to)!==+now||+JoSnapshot.date(r.from)!==+now-86400000||
    !count(r.valid_5min_buckets)||!count(r.possible_5min_buckets)||r.valid_5min_buckets>r.possible_5min_buckets||
    r.possible_5min_buckets!==Math.floor((+now-300000)/300000)-Math.ceil((+now-86400000)/300000)+1||
    !percent(r.coverage_percent)||!nonnegative(r.observed_minutes)||r.observed_minutes>1440||
    !count(r.invalid_sample_count)||!count(r.gap_count))fail();
  const peaks=JoSnapshot.rows(r.peak_events,3),values=[r.min_5min_w,r.median_5min_w,r.max_5min_w];
  if(r.valid_5min_buckets?(!values.every(JoSnapshot.number)||values[0]>values[1]||values[1]>values[2]):!values.every(v=>v===null))fail();
  if(r.valid_5min_buckets<6&&peaks.length)fail();
  const starts=[];
  let last=Infinity;
  for(const p of peaks){
    const t=JoSnapshot.date(p.start);
    if(!t||+t%300000!==0||+t<+now-86400000||+t+300000>+now||!JoSnapshot.number(p.power_w)||
       p.power_w<1500||p.power_w>r.max_5min_w||p.power_w>last||
       starts.some(v=>Math.abs(v-+t)<900000))fail();
    starts.push(+t);last=p.power_w;
  }
}
function validate(data){
  const now=JoSnapshot.date(data.as_of),zone=data.timezone;
  if(data.provenance_verified!==false||data.live_verified!==false||data.control_enabled!==false||
    typeof zone!=="string"||zone.length>128||!JoSnapshot.number(data.max_gap_seconds)||data.max_gap_seconds<1||data.max_gap_seconds>300||
    !["explicit_local_samples","explicit_unverified_legacy_house_copy","hash_checked_house_main","empty_selected_house_archive"].includes(data.source_selection))fail();
  const day=localDay(now,zone);
  const month=validateCalendar(data.month,"month",now,zone,previousDays(day,Number(day.slice(-2))));
  const week=validateCalendar(data.week,"week",now,zone,previousDays(day,7));
  if(data.month.tariff_eur_per_kwh!==data.week.tariff_eur_per_kwh)fail();
  // Same source, same interval: overlapping day reports must agree regardless of object key order.
  for(const d of week){const other=month.find(x=>x.date===d.date);
    if(other&&["import_kwh","export_kwh","coverage_percent","covered_minutes","elapsed_minutes","gap_count",
      "invalid_sample_count","out_of_order_count","complete","status","sample_count","from","to","start_utc","end_utc","tariff_cost_eur"].some(k=>d[k]!==other[k]))fail();
  }
  validateLoad(data.load,now);return data;
}
function drawMonth(report,day){
  text("month-title","Monatsübersicht "+day.slice(0,7));
  text("month-import",kwh(report.import_kwh));
  text("month-export",kwh(report.export_kwh));
  text("month-cost",nonnegative(report.estimated_import_cost_eur)?"≈ "+money.format(report.estimated_import_cost_eur)+" €":"—");
  text("month-coverage",report.days.some(d=>+JoSnapshot.date(d.end_utc)>+JoSnapshot.date(d.start_utc))?coverage(report.coverage_percent):"Noch keine Berichtszeit");
  const observed=report.days_with_data,gaps=report.gap_count,invalid=report.invalid_sample_count,timeErrors=report.out_of_order_count;
  const note=observed?observed+" Tage mit Daten · "+gaps+" Messlücken. "+
    (report.complete?"Weitgehend vollständige Aufzeichnung bis zum Kopierstand.":"Nur Teilaufzeichnung: Nicht erfasste Zeiten und Kosten fehlen in der Summe."):
    "Noch keine Messintervalle im ausgewählten Monat. Fehlende Daten werden nicht als Nullverbrauch gewertet.";
  text("month-note",note+" Fehlerhafte Messungen: "+invalid+", Zeitfehler: "+timeErrors+".");
  text("month-tariff",report.tariff_eur_per_kwh===null?"Kein Tarif angegeben; keine Kostenschätzung.":
    "Expliziter konstanter Tarif: "+new Intl.NumberFormat("de-DE",{maximumFractionDigits:4}).format(report.tariff_eur_per_kwh)+" €/kWh. Keine Grundkosten oder Abrechnung.");
}
function drawWeek(data){
  const container=el("week-days");container.replaceChildren();
  for(const day of data.days){
    const row=document.createElement("div");row.className="week-day";
    const title=document.createElement("div");title.className="week-date";title.textContent=day.date.split("-").reverse().join(".");
    const values=document.createElement("div");values.className="week-values";const has=day.import_kwh!==null;
    values.textContent=has?"Bezug "+kwh(day.import_kwh)+" · Einspeisung "+kwh(day.export_kwh):
      day.status==="not_started"?"Noch keine Berichtszeit":"Keine Messintervalle";
    const c=document.createElement("span");c.className="week-coverage"+(day.complete?" good":has?" partial":"");
    c.textContent=has?coverage(day.coverage_percent)+" erfasst":"Keine Daten";
    row.append(title,values,c);container.append(row);
  }
}
function drawLoadProfile(result,zone){
  text("load-max",watts(result.max_5min_w));text("load-min",watts(result.min_5min_w));
  text("load-median",watts(result.median_5min_w));text("load-coverage",coverage(result.coverage_percent));
  const container=el("load-peaks");container.replaceChildren();
  const peaks=result.peak_events;
  const heading=document.createElement("p");heading.className="hint";
  heading.textContent=peaks.length?"Höhere Lastphasen (5-Minuten-Mittel, nicht Einzelgerät):":
    result.valid_5min_buckets<6?"Noch zu wenig zusammenhängende Messdaten für eine belastbare Spitzen-Erkennung.":
      "Keine auffälligen Lastspitzen in den auswertbaren 5-Minuten-Blöcken nach dem aktuellen Vergleichsmaßstab erkannt.";
  container.append(heading);
  const dtfmt=new Intl.DateTimeFormat("de-DE",{dateStyle:"short",timeStyle:"short",timeZone:zone});
  for(const event of peaks){
    const row=document.createElement("div");row.className="load-peak";
    const date=document.createElement("span");date.textContent=dtfmt.format(JoSnapshot.date(event.start))+" Uhr";
    const power=document.createElement("strong");power.textContent=watts(event.power_w);
    row.append(date,power);container.append(row);
  }
  text("load-note","Erfasste 5-Minuten-Blöcke: "+result.valid_5min_buckets+" von "+result.possible_5min_buckets+
    " · "+result.invalid_sample_count+" ungültige Messpunkte · "+result.gap_count+" unterbrochene Intervalle. "+
    "Einzelne Geräte lassen sich aus dem Netzsaldo nicht identifizieren.");
}
let generation=0;
function clear(error=""){el("dashboard").classList.add("hidden");text("login-error",error);}
function draw(d){
  const now=JoSnapshot.date(d.as_of);
  text("copy-time","Kopierstand: "+now.toISOString()+" · Zone "+d.timezone+" · kein Live-Zugriff");
  const label={explicit_local_samples:"Explizite lokale Messreihe",explicit_unverified_legacy_house_copy:"Explizite historische Hauskopie ohne Herkunftsnachweis",
    hash_checked_house_main:"Ausgewählte Hausmessreihe mit geprüften Datensatz-Hashes",empty_selected_house_archive:"Ausgewähltes Hausarchiv leer"}[d.source_selection];
  text("copy-source",label+" · Herkunft und Messung nicht unabhängig bestätigt · Lückengrenze "+fmt.format(d.max_gap_seconds)+" s.");
  drawMonth(d.month,localDay(now,d.timezone));drawWeek(d.week);drawLoadProfile(d.load,d.timezone);
}
async function load(){const own=++generation;clear();try{const d=validate(await JoSnapshot.read(el("key").files[0],"joenergy.analytics-copy/v1"));if(own!==generation)return;draw(d);el("dashboard").classList.remove("hidden");}catch(e){if(own===generation)clear("Kopie nicht lesbar: "+String(e.message));}}
el("key").addEventListener("change",()=>{generation++;clear();});el("login-button").addEventListener("click",load);clear();
})();
