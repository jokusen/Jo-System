// SPDX-License-Identifier: EUPL-1.2
"use strict";
/* Original JoEnergy vehicle comparison/reminder, historical local-copy only. */
(() => {
const element=id=>document.getElementById(id);
const money=new Intl.NumberFormat("de-DE",{minimumFractionDigits:2,maximumFractionDigits:2});
const number=new Intl.NumberFormat("de-DE",{maximumFractionDigits:2});
const kmPrice=new Intl.NumberFormat("de-DE",{minimumFractionDigits:3,maximumFractionDigits:4});
const valid=v=>typeof v==="number"&&Number.isFinite(v)&&v>=0;
const integer=v=>Number.isSafeInteger(v)&&v>=0;
const euros=v=>valid(v)?money.format(v)+" €":"—";
const kmText=v=>valid(v)?number.format(v)+" km":"—";
const fmt=(v,unit,formatter=number)=>valid(v)?formatter.format(v)+" "+unit:"—";
const rateText=v=>valid(v)?money.format(v)+" €/100 km":"— €/100 km";
const label=(v,fallback,max=240)=>typeof v==="string"&&v.length&&v.length<=max?v:fallback;
let generation=0;
function partDate(d,zone){const parts=new Intl.DateTimeFormat("en-CA",{year:"numeric",month:"2-digit",day:"2-digit",timeZone:zone}).formatToParts(d);return Object.fromEntries(parts.map(p=>[p.type,p.value]));}
function validDate(v){if(typeof v!=="string"||!/^\d{4}-\d\d-\d\d$/.test(v))return false;const d=new Date(v+"T00:00:00Z");return Number.isFinite(d.getTime())&&d.toISOString().slice(0,10)===v;}
function dateText(v){return validDate(v)?v.split("-").reverse().join("."):"—";}
function validate(d){
  const r=d.report,at=JoSnapshot.date(d.as_of);
  if(!JoSnapshot.object(r)||r.read_only_meter!==true||r.manual_records_local!==true||!JoSnapshot.object(r.ev)||!JoSnapshot.object(r.clio)||typeof d.timezone!=="string"||d.timezone.length>100)throw new Error("Unbekannte Fahrzeugauswertung.");
  const local=partDate(at,d.timezone),month=local.year+"-"+local.month,day=month+"-"+local.day;
  const ev=r.ev,clio=r.clio,es=JoSnapshot.rows(ev.entries,3000),fs=JoSnapshot.rows(clio.entries,3000);
  let prev=-Infinity,kilometers=-1;
  for(const row of es){const t=JoSnapshot.date(row.timestamp_utc);if(!t||t>at||+t<=prev||!valid(row.odometer_km)||row.odometer_km<=kilometers)throw new Error("Ungültiger historischer Kilometerstand.");prev=+t;kilometers=row.odometer_km;}
  let lastDate="",lastKm=-1;
  for(const row of fs){if(!validDate(row.date)||row.date>day||row.date<lastDate||!valid(row.odometer_km)||row.odometer_km<=lastKm||!valid(row.liters)||row.liters<=0||!valid(row.price_eur_l)||row.price_eur_l<=0||typeof row.full_tank!=="boolean")throw new Error("Ungültiger historischer Tankvorgang.");lastDate=row.date;lastKm=row.odometer_km;}
  const intervals=JoSnapshot.rows(ev.intervals,3000);if(intervals.length!==Math.max(0,es.length-1))throw new Error("Ladeintervall-Zuordnung fehlt.");
  let rated=0,gapped=0;
  for(let i=0;i<intervals.length;i++){const x=intervals[i],start=JoSnapshot.date(x.start),end=JoSnapshot.date(x.end);if(!start||!end||+start!==+JoSnapshot.date(es[i].timestamp_utc)||+end!==+JoSnapshot.date(es[i+1].timestamp_utc)||x.distance_km!==es[i+1].odometer_km-es[i].odometer_km)throw new Error("Ladeintervall-Zuordnung ungültig.");
    if(x.charged_kwh===null){if(x.quality!=="unknown")throw new Error("Unbewertetes Intervall widersprüchlich.");}
    else{if(!valid(x.charged_kwh)||!["complete","has_gaps"].includes(x.quality))throw new Error("Ladequalität fehlt.");rated++;if(x.quality==="has_gaps")gapped++;}}
  if(ev.rated_intervals!==rated||ev.gapped_intervals!==gapped||ev.unrated_intervals!==intervals.length-rated||ev.all_recorded_intervals_rated!==(rated>0&&rated===intervals.length)||!integer(clio.full_tank_periods)||clio.full_tank_periods!==Math.max(0,fs.filter(x=>x.full_tank===true).length-1))throw new Error("Bewertungsumfang widersprüchlich.");
  const rem=ev.odometer_reminder;
  if(!JoSnapshot.object(rem)||rem.current_month!==month||typeof rem.due!=="boolean"||!['complete','due','first_entry'].includes(rem.status)||rem.due!==(rem.status!=="complete"))throw new Error("Monatserinnerung nicht an Kopierzeit gebunden.");
  if(es.length){const latest=JoSnapshot.date(rem.last_recorded_at);if(!latest||+latest!==+JoSnapshot.date(es[es.length-1].timestamp_utc)||rem.status==="first_entry")throw new Error("Monatserinnerung und Einträge widersprüchlich.");
    const last=partDate(latest,d.timezone),elapsed=(Number(local.year)-Number(last.year))*12+Number(local.month)-Number(last.month);
    if(elapsed<0||rem.months_since_last!==elapsed||rem.status!==(elapsed===0?"complete":"due"))throw new Error("Monatsstatus widerspricht dem Kopierzeitpunkt.");}
  else if(rem.status!=="first_entry"||rem.last_recorded_at!==null||rem.months_since_last!==null)throw new Error("Erster Kilometerstand widersprüchlich.");
  return d;
}
function recordList(place,rows,labelFn){
  const parent=element(place);parent.replaceChildren();if(!rows.length){const p=document.createElement("p");p.className="hint";p.textContent="Keine Einträge in der Kopie";parent.append(p);return;}
  for(const entry of [...rows].reverse()){const div=document.createElement("div");div.className="vehicle-record";const title=document.createElement("span");title.textContent=labelFn(entry);div.append(title);parent.append(div);}
}
function showOdometerReminder(d,displayTime){
  const reminder=d.report.ev.odometer_reminder,banner=element("vehicle-odo-reminder"),status=element("vehicle-odo-month-status");
  const monthName=new Intl.DateTimeFormat("de-DE",{month:"long",year:"numeric",timeZone:d.timezone}).format(JoSnapshot.date(d.as_of));
  if(reminder.status==="complete"){banner.hidden=true;status.textContent="Kilometerstand für "+monthName+" zum Kopierstand bereits erfasst.";return;}
  banner.hidden=false;element("vehicle-odo-reminder-title").textContent=reminder.status==="first_entry"?"Erster E-Auto-Kilometerstand fehlt":"Kilometerstand für "+monthName+" stand aus";
  element("vehicle-odo-reminder-info").textContent="Historischer Erinnerungsstatus. Keine Nachricht oder Eingabe ausgelöst."+(reminder.last_recorded_at?" Letzter Eintrag: "+displayTime(reminder.last_recorded_at)+".":"");
  status.textContent="Monat zum Kopierstand: "+monthName+" · noch offen.";
}
function draw(d){
  const ev=d.report.ev,clio=d.report.clio,dateTime=new Intl.DateTimeFormat("de-DE",{day:"2-digit",month:"2-digit",year:"numeric",hour:"2-digit",minute:"2-digit",timeZone:d.timezone});
  const displayTime=v=>JoSnapshot.date(v)?dateTime.format(JoSnapshot.date(v)):"—";
  element("vehicle-message").textContent="Kopierstand: "+JoSnapshot.date(d.as_of).toISOString()+" · Zone "+d.timezone+" · kein Live-Zugriff";
  showOdometerReminder(d,displayTime);
  const er=ev.rated_intervals>0?ev.eur_per_100km:null,fr=clio.full_tank_periods>0?clio.eur_per_100km:null;
  element("vehicle-ev-price").textContent=rateText(er);element("vehicle-clio-price").textContent=rateText(fr);
  element("vehicle-ev-details").textContent=valid(ev.charged_kwh)&&ev.rated_intervals>0?kmText(ev.distance_km)+" · "+fmt(ev.charged_kwh," kWh Heimladung")+" · "+fmt(ev.kwh_per_100km," kWh/100 km")+" · "+euros(ev.cost_eur)+" insgesamt · "+fmt(ev.eur_per_km," €/km",kmPrice):"Keine bewertbare Ladezählerdifferenz zwischen zwei Kilometerständen.";
  element("vehicle-ev-coverage").textContent=ev.rated_intervals+" bewertete · "+ev.unrated_intervals+" nicht bewertete Intervalle · "+ev.gapped_intervals+" mit Lücken."+(ev.gapped_intervals||ev.unrated_intervals?" Nur Teilnachweis; Ausfall/Reset zwischen Beobachtungen nicht auszuschließen.":" Kein unabhängiger Verbrauchsnachweis.");
  element("vehicle-clio-details").textContent=valid(clio.liters_used)&&clio.full_tank_periods>0?kmText(clio.distance_km)+" · "+fmt(clio.liters_used," Liter")+" · "+fmt(clio.liters_per_100km," l/100 km")+" · "+euros(clio.cost_eur)+" insgesamt · "+fmt(clio.eur_per_km," €/km",kmPrice):"Mindestens zwei Volltank-Einträge für ein bewertbares Intervall erforderlich.";
  element("vehicle-clio-coverage").textContent=clio.full_tank_periods+" bewertete Volltankintervalle; Teilbetankungen nur in abgeschlossenen Abschnitten berücksichtigt.";
  const delta=element("vehicle-difference");if(valid(er)&&valid(fr)){const saving=fr-er;delta.textContent=(saving===0?"Gleich gemeldete Energiekosten je 100 km.":"Energiekosten-Unterschied: "+euros(Math.abs(saving))+" je 100 km zugunsten "+(saving>0?"des E-Autos":"des Clio")+".")+" Berichte können verschiedene Zeiträume und Messlücken enthalten.";}else delta.textContent="Kostenvergleich nicht auswertbar: mindestens ein bewerteter Zeitraum fehlt.";
  element("vehicle-tariff").textContent="Im Bericht verwendeter konstanter Lade-Arbeitspreis: "+fmt(ev.tariff_eur_kwh," €/kWh",new Intl.NumberFormat("de-DE",{maximumFractionDigits:4}))+". Keine Stromabrechnung.";
  const parent=element("vehicle-intervals");parent.replaceChildren();
  for(const x of ev.intervals){const div=document.createElement("div");div.className="vehicle-record"+(x.quality!=="complete"?" warn":"");const span=document.createElement("span");span.textContent=displayTime(x.start)+" → "+displayTime(x.end)+" · "+kmText(x.distance_km)+" · "+fmt(x.charged_kwh," kWh")+" · "+(x.quality==="has_gaps"?"Lücken im Zählerverlauf":x.quality==="complete"?"Zeitabstände im Grenzwert":"Nicht bewertbar: "+label(x.reason,"Grund unbekannt"));div.append(span);parent.append(div);}
  if(!parent.children.length){const p=document.createElement("p");p.className="hint";p.textContent="Keine Ladeintervalle in der Kopie";parent.append(p);}
  recordList("ev-odo-list",ev.entries,x=>displayTime(x.timestamp_utc)+" · "+kmText(x.odometer_km));
  recordList("clio-fuel-list",clio.entries,x=>dateText(x.date)+" · "+kmText(x.odometer_km)+" · "+fmt(x.liters," l")+" × "+fmt(x.price_eur_l," €/l",new Intl.NumberFormat("de-DE",{maximumFractionDigits:3}))+" · "+(x.full_tank?"Volltank":"Teilbetankung"));
}
function clear(error=""){element("dashboard").classList.add("hidden");element("login-error").textContent=error;}
async function load(){const own=++generation;clear();try{const d=validate(await JoSnapshot.read(element("key").files[0],"joenergy.vehicle-copy/v1"));if(own!==generation)return;draw(d);element("dashboard").classList.remove("hidden");}catch(e){if(own===generation)clear("Kopie nicht lesbar: "+String(e.message));}}
element("key").addEventListener("change",()=>{generation++;clear();});element("login-button").addEventListener("click",load);clear();
})();
