// SPDX-License-Identifier: EUPL-1.2
"use strict";
/* Original JoEnergy PC view, local-copy only. No token, API, or timer. */
(() => {
const pcEl=id=>document.getElementById(id);
let generation=0;
const finite=(v,min=0,max=Number.MAX_SAFE_INTEGER)=>typeof v==="number"&&Number.isFinite(v)&&v>=min&&v<=max;
const pcNumber=(n,digits=1,unit="",min=0,max=Number.MAX_SAFE_INTEGER)=>finite(n,min,max)
  ? new Intl.NumberFormat("de-DE",{maximumFractionDigits:digits}).format(n)+unit : "—";
const pcSize=v=>Number.isSafeInteger(v)&&v>=0?pcNumber(v/(1024**3),1," GiB"):"—";
const pcAgo=s=>finite(s)?Math.floor(s/86400)+" Tage · "+Math.floor(s%86400/3600)+" Std.":"—";
const label=(v,fallback)=>typeof v==="string"&&v.length>0&&v.length<=160?v:fallback;
const flag=(v,yes,no)=>v===true?yes:v===false?no:"Unbekannt";
function stamp(v){
  if(typeof v!=="string"||!/^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$/.test(v))return "Unbekannt";
  const iso=v.replace(" ","T"),d=new Date(iso+"Z");
  return Number.isFinite(d.getTime())&&d.toISOString().slice(0,19)===iso?v+" (Protokollzeit)":"Unbekannt";
}
function pcItem(parent,title,main,subtitle="",ratio=null,warning=false){
  const root=document.createElement("div");root.className="pc-row";
  const top=document.createElement("div");top.className="pc-row-top";
  const titleEl=document.createElement("strong");titleEl.textContent=title;
  const valueEl=document.createElement("strong");valueEl.textContent=main;valueEl.className=warning?"pc-warn":"";
  top.append(titleEl,valueEl);root.append(top);
  if(finite(ratio,0,100)){
    const track=document.createElement("progress");track.max=100;track.value=ratio;
    if(ratio>=90)track.classList.add("pc-progress-high");
    track.setAttribute("aria-label",title+" Auslastung");root.append(track);
  }
  if(subtitle){const note=document.createElement("small");note.textContent=subtitle;root.append(note);}
  parent.append(root);
}
function validate(d){
  if(!JoSnapshot.object(d.pc))throw new Error("PC-Daten fehlen.");
  const p=d.pc;
  for(const k of ["memory","temperatures","updates"])if(p[k]!==undefined&&!JoSnapshot.object(p[k]))throw new Error("Ungültiger PC-Datensatz.");
  for(const k of ["volumes","interfaces","services"])if(p[k]!==undefined)JoSnapshot.rows(p[k],128);
  if(p.alerts!==undefined&&(!Array.isArray(p.alerts)||p.alerts.length>400||!p.alerts.every(x=>typeof x==="string"&&x.length<=220)))throw new Error("Ungültige Hinweise.");
  return d;
}
function drawPc(d){
  const data=d.pc,m=data.memory||{},t=data.temperatures||{};
  pcEl("pc-live").textContent="Lokale Kopie · kein Live-Zugriff";
  pcEl("pc-updated").textContent="Kopierstand: "+JoSnapshot.date(d.as_of).toISOString();
  pcEl("pc-cpu").textContent=pcNumber(data.cpu_percent,1," %",0,100);
  pcEl("pc-load").textContent="Last 1/5/15 Min.: "+(Array.isArray(data.load_average)&&data.load_average.length===3?data.load_average.map(v=>pcNumber(v,2)).join(" / "):"—")+" · "+pcNumber(data.cpu_cores,0)+" Kerne";
  pcEl("pc-temp").textContent=pcNumber(t.cpu_c,1," °C",-20,130);
  pcEl("pc-ssd-temp").textContent="SSD: "+pcNumber(t.disk_c,1," °C",-20,130);
  pcEl("pc-mem").textContent=pcNumber(m.used_percent,1," %",0,100);
  pcEl("pc-mem-detail").textContent=pcSize(m.used_bytes)+" / "+pcSize(m.total_bytes)+" · Swap "+pcSize(m.swap_used_bytes)+" / "+pcSize(m.swap_total_bytes);
  pcEl("pc-uptime").textContent=pcAgo(data.uptime_seconds);
  const alerts=data.alerts||[];
  pcEl("pc-alerts").textContent=alerts.length?"Gemeldete Hinweise: "+alerts.join(" · "):"Keine Hinweise in dieser Kopie; fehlende Werte bleiben unbekannt.";
  pcEl("pc-alerts").className=alerts.length?"pc-warn":"hint";
  const disks=pcEl("pc-volumes");disks.replaceChildren();
  for(const drive of data.volumes||[]){
    const mounted=drive.mounted;
    pcItem(disks,label(drive.name,"Dateisystem"),mounted===true?pcNumber(drive.used_percent,1," % belegt",0,100):flag(mounted,"Eingebunden","Nicht eingebunden"),
      mounted===true?pcSize(drive.available_bytes)+" frei von "+pcSize(drive.total_bytes):"Einbindung zum Kopierstand",
      mounted===true?drive.used_percent:null,mounted!==true||!finite(drive.used_percent,0,100)||drive.used_percent>=90);
  }
  if(!disks.children.length)pcItem(disks,"Dateisysteme","Unbekannt");
  const network=pcEl("pc-network");network.replaceChildren();
  for(const net of data.interfaces||[]){
    pcItem(network,"Netzwerk "+label(net.name,"Schnittstelle"),net.state==="up"?"Verbunden":net.state==="down"?"Getrennt":"Unbekannt",
      "Empfangen "+pcSize(net.rx_bytes)+" · Gesendet "+pcSize(net.tx_bytes),null,net.state!=="up");
  }
  if(!network.children.length)pcItem(network,"Netzwerkschnittstellen","Unbekannt");
  const services=pcEl("pc-services");services.replaceChildren();
  const serviceLabels={active:"Lief zum Stand",inactive:"Inaktiv",failed:"Fehler",activating:"Startet",deactivating:"Stoppt",reloading:"Lädt neu","not-configured":"Nicht eingerichtet"};
  for(const svc of data.services||[]){
    const state=typeof svc.state==="string"&&Object.hasOwn(serviceLabels,svc.state)?serviceLabels[svc.state]:"Unbekannt";
    pcItem(services,label(svc.name,"Dienst"),state,"Gemeldeter Dienstzustand",null,!["active","not-configured"].includes(svc.state));
  }
  if(!services.children.length)pcItem(services,"Dienste","Unbekannt");
  const updates=data.updates||{},box=pcEl("pc-updates");box.replaceChildren();
  pcEl("pc-update-source").textContent=updates.evidence==="copied_config"?"Aus bereitgestellten Konfigurations-/Logkopien; ohne Zeitbindung an PC-Messung.":updates.evidence==="legacy_report"?"Vom früheren PC-Bericht gemeldet; Konfiguration nicht unabhängig bestätigt.":"Konfigurationsbelege fehlen.";
  pcItem(box,"Automatische Paketupdates",flag(updates.enabled,"Aktiv gemeldet","Inaktiv gemeldet"));
  pcItem(box,"Letzter dokumentierter Start",stamp(updates.last_start));
  pcItem(box,"Letztes dokumentiertes Ergebnis",stamp(updates.last_result),flag(updates.result_since_start,"Ergebnis im Protokoll nach letztem Start","Kein Ergebnis nach letztem Start belegt"));
  pcItem(box,"Automatischer Neustart",flag(updates.automatic_reboot,"Aktiv gemeldet","Ausgeschaltet gemeldet"),"Keine Neustartsteuerung",null,updates.automatic_reboot===true);
  pcItem(box,"Neustartbedarf",flag(updates.reboot_required,"Gemeldet","Nicht gemeldet"),"Keine Aktion möglich",null,updates.reboot_required===true);
}
function clear(error=""){
  pcEl("dashboard").classList.add("hidden");pcEl("login-error").textContent=error;
}
async function load(){
  const own=++generation;clear();
  try{const d=validate(await JoSnapshot.read(pcEl("key").files[0],"joenergy.pc-copy/v1"));
      if(own!==generation)return;drawPc(d);pcEl("dashboard").classList.remove("hidden");}
  catch(e){if(own===generation)clear("Kopie nicht lesbar: "+String(e.message));}
}
pcEl("key").addEventListener("change",()=>{generation++;clear();});
pcEl("login-button").addEventListener("click",load);
clear();
})();
