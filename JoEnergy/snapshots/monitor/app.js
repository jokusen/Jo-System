// SPDX-License-Identifier: EUPL-1.2
"use strict";
/* Original JoStage monitor adapted for local historical copies; no network. */
(() => {
  const $ = (id) => document.getElementById(id);
  let current = null, period = 24, generation = 0, asOf = null;
  const colors = {"cpu_pct":"#55b5ff","mem_pct":"#b9a0ff","cpu_temp_c":"#f6ae6b","gpu_temp_c":"#f48ca9","nvme_temp_c":"#6cddc6"};
  const number = (v, unit = "", decimals = 1) =>
    typeof v === "number" && Number.isFinite(v)
      ? v.toLocaleString("de-DE",{maximumFractionDigits:decimals}) + unit : "—";
  function setState(kind, message) {
    $("connect-state").className = "state " + kind;
    $("connect-state").lastChild.textContent = message;
    $("health-light").style.color = kind === "good" ? "#6cddc6" : kind === "warn" ? "#f8c579" : "#ff8c86";
  }
  function loginMode(error = "") {
    current=null;asOf=null;
    $("login").classList.remove("hidden");
    $("dashboard").classList.add("hidden");
    $("login-error").textContent = error;
    setState("idle","Keine lokale Kopie");
  }
  function dashboardMode() {
    $("dashboard").classList.remove("hidden");
  }
  function row(parent,head,value,sub = "",type = "") {
    const item=document.createElement("div");item.className="item";
    const top=document.createElement("div");top.className="item-head";
    const label=document.createElement("strong");label.textContent=head;
    const val=document.createElement("span");val.className="item-value " + type;val.textContent=value;
    top.append(label,val);item.append(top);
    if(sub){const note=document.createElement("p");note.className="item-sub";note.textContent=sub;item.append(note);}
    parent.append(item);
  }
  const dtime = (ts) => Number.isFinite(ts) && Number.isFinite(new Date(ts*1000).getTime()) ? new Date(ts*1000).toLocaleString("de-DE",{day:"2-digit",month:"2-digit",hour:"2-digit",minute:"2-digit"}) : "Unbekannt";
  const validSectors = v => Number.isSafeInteger(v) && v >= 0;
  const knownSmartCache = x => x.smart_quality===undefined || x.smart_quality==="reported_cache";
  const validStorage = x => Number.isFinite(x.used_pct) && x.used_pct >= 0 && x.used_pct <= 100 &&
    Number.isFinite(x.free_bytes) && x.free_bytes >= 0;
  function metrics(d) {
    const x=d.latest||{};
    $("cpu").textContent=number(x.cpu_pct," %");
    $("ram").textContent=number(x.mem_pct," %");
    $("cpu-temp").textContent=number(x.cpu_temp_c," °C");
    $("gpu-temp").textContent=number(x.gpu_temp_c," °C");
    $("nvme-temp").textContent=number(x.nvme_temp_c," °C");
    $("gpu-watts").textContent=number(x.gpu_power_w," W");
    $("gpu-power").textContent="Auslastung "+number(x.gpu_pct," %");
    $("cpu-bar").style.width=Number.isFinite(x.cpu_pct)?Math.min(100,Math.max(0,x.cpu_pct))+"%":"0%";
    $("ram-bar").style.width=Number.isFinite(x.mem_pct)?Math.min(100,Math.max(0,x.mem_pct))+"%":"0%";
    $("age").textContent="Kopierstand "+asOf.toISOString()+" · letzte Messung "+dtime(d.last_sample_ts);
    const problemDisks=(d.drives||[]).filter(x=>x.failing===true || (validSectors(x.bad_sectors)&&x.bad_sectors>0));
    const activeServices=(d.services||[]).filter(x=>x.state!=="active");
    const recent=(d.alerts||[]).filter(x=>Number.isFinite(x.ts)&&x.ts >= asOf.getTime()/1000-86400 && x.ts <= asOf.getTime()/1000);
    const count=recent.length;
    const storageWarning=(d.storage||[]).some(x=>validStorage(x)&&x.used_pct>=90);
    const missing=d.stale!==false||!Number.isFinite(d.last_sample_ts)||!Number.isFinite(x.cpu_pct)||!Number.isFinite(x.mem_pct)||
      !(d.drives||[]).length||!(d.services||[]).length||!(d.storage||[]).length||!Array.isArray(d.alerts)||
      (d.drives||[]).some(x=>!knownSmartCache(x)||typeof x.failing!=="boolean"||!validSectors(x.bad_sectors))||
      (d.storage||[]).some(x=>!validStorage(x));
    const level=d.stale===true || problemDisks.some(x=>x.failing===true) ? "bad"
      : missing || storageWarning || problemDisks.length || activeServices.length || count ? "warn":"good";
    $("critical-count").textContent=Array.isArray(d.alerts)?count:"—";
    $("overall").textContent=level==="good"?"Keine Auffälligkeiten im Kopierstand":level==="bad"?"Prüfung erforderlich":missing?"Unvollständige Zustandskopie":"Hinweise erkannt";
    $("overall-marker").className="status-dot "+level;
    $("health-summary").textContent=d.stale===true?"Messdaten waren zum Kopierstand bereits veraltet."
      :problemDisks.length?problemDisks.length+" Laufwerk(e) mit gemeldeten Problemsektoren oder SMART-Fehlern."
       :storageWarning?"Mindestens ein Speicherbereich war zu 90 % oder mehr belegt."
      :count?count+" protokollierte Warnungen innerhalb der letzten 24 Stunden.":missing?"Mindestens ein Zustandsbereich ist unbekannt.":"Keine gemeldeten SMART-Probleme im vorliegenden Kopierstand.";
    setState("idle","LOKALE KOPIE · kein Live-Zugriff");
  }
  function renderDrives(d) {
    const root=$("drives");root.replaceChildren();
    for(const item of d.drives||[]){
      const bad=item.bad_sectors;
      const known=knownSmartCache(item)&&item.failing===false&&validSectors(bad);
      const severity=item.failing===true||(validSectors(bad)&&bad>0)?"bad":!known?"warn":"good";
      const cache=item.smart_quality==="stale"?"SMART-Cache veraltet":item.smart_quality==="invalid_time"?"SMART-Zeitstempel widersprüchlich":item.smart_quality==="unknown"?"SMART-Cache unbekannt":"SMART-Cache";
      row(root,item.model||item.device,
        item.failing===true?"SMART Fehler":validSectors(bad)&&bad>0?number(bad," Problemsektoren",0):!known?"SMART unbekannt":"Kein Problem gemeldet",
        item.device+" · "+(item.temperature_c==null?"Temperatur unbekannt":number(item.temperature_c," °C"))
          +" · "+(item.smart_updated?cache+" "+dtime(item.smart_updated):item.smart_quality?cache:"kein SMART-Zeitstempel"),
        severity);
    }
    if(!root.children.length)row(root,"Keine Laufwerksdaten","—");
  }
  function renderStorage(d){
    const root=$("storage");root.replaceChildren();
    for(const x of d.storage||[]){
      const pct=x.used_pct;
      const free=x.free_bytes;
      row(root,x.name,!Number.isFinite(pct)||pct<0||pct>100?"Unbekannt":number(pct," % belegt"),
        Number.isFinite(free)&&free>=0?"Noch "+number(free/1073741824," GiB")+" frei":"Keine Messung",!validStorage(x)||pct>=90?"warn":"");
    }
    if(!root.children.length)row(root,"Keine Messdaten","—");
  }
  function renderServices(d){
    const root=$("services");root.replaceChildren();
    for(const x of d.services||[])
      row(root,String(x.name||"Unbekannter Dienst").replace(/\.service$/,""),x.state==="active"?"Lief zum Stand":(x.state||"Unbekannt"),"Benutzerdienst im Kopierstand",
        x.state==="active"?"good":"warn");
    if(!root.children.length)row(root,"Dienste derzeit nicht auslesbar","—");
  }
  function renderAlerts(d){
    const root=$("alerts");root.replaceChildren();
    const alerts=d.alerts||[];
    for(const x of alerts.slice(0,35)){
      row(root,x.level==="CRITICAL"?"Kritische Meldung":"Warnung",dtime(x.ts),x.message,
        x.level==="CRITICAL"?"bad":"warn");
    }
    if(!alerts.length)row(root,"Keine Warnungen in der Kopie","—",Array.isArray(d.alerts)?"Die Kopie enthält keine Warnmeldungen.":"Warnungsdaten fehlen.");
  }
  function chart(data) {
    const c=$("history");if(!c)return;
    const bounds=c.getBoundingClientRect(),w=Math.max(280,bounds.width),h=Math.max(180,bounds.height);
    const dpr=Math.min(2,window.devicePixelRatio||1);
    c.width=Math.round(w*dpr);c.height=Math.round(h*dpr);
    const ctx=c.getContext("2d");ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,w,h);
    const pad={l:34,r:12,t:10,b:26},cw=w-pad.l-pad.r,ch=h-pad.t-pad.b;
    ctx.font="11px system-ui";ctx.strokeStyle="#324257";ctx.fillStyle="#8ca1b9";ctx.lineWidth=1;
    for(let n=0;n<=4;n++){
      const y=pad.t+ch*n/4,val=100-n*25;
      ctx.beginPath();ctx.moveTo(pad.l,y);ctx.lineTo(w-pad.r,y);ctx.stroke();
      ctx.fillText(String(val),4,y+4);
    }
    const points=(data.points||[]).filter(x=>Number.isFinite(x.ts)&&x.ts>=asOf.getTime()/1000-period*3600&&x.ts<=asOf.getTime()/1000);
    if(points.length<2){ctx.fillText("Noch keine Messreihe vorhanden",pad.l+15,pad.t+ch/2);return;}
    const t0=points[0].ts,t1=points[points.length-1].ts||t0+1;
    const toX=ts=>pad.l+(ts-t0)/Math.max(1,t1-t0)*cw;
    const toY=v=>pad.t+(1-Math.min(100,Math.max(0,v))/100)*ch;
    for(const [key,color] of Object.entries(colors)){
      ctx.strokeStyle=color;ctx.lineWidth=2;ctx.beginPath();
      let last=null;
      for(const point of points){
        const v=point[key],ts=point.ts;
        if(typeof v!=="number" || !Number.isFinite(v) || v<0 || v>100){last=null;continue;}
        if(last===null||ts-last>1800)ctx.moveTo(toX(ts),toY(v));
        else ctx.lineTo(toX(ts),toY(v));
        last=ts;
      }
      ctx.stroke();
    }
    ctx.fillStyle="#8ca1b9";ctx.font="10px system-ui";
    ctx.textAlign="left";ctx.fillText(new Date(t0*1000).toLocaleString("de-DE",{hour:"2-digit",minute:"2-digit"}),pad.l,h-7);
    ctx.textAlign="right";ctx.fillText(new Date(t1*1000).toLocaleString("de-DE",{hour:"2-digit",minute:"2-digit"}),w-pad.r,h-7);
  }
  function validate(d){
    if(!JoSnapshot.object(d.health)||d.health.available!==true)throw new Error("Keine lesbare Zustandskopie.");
    for(const key of ["drives","storage","services","alerts","points"]){
      if(d.health[key]!==undefined)JoSnapshot.rows(d.health[key]);
    }
    JoSnapshot.ordered(d.health.points||[],p=>p.ts);
    const end=JoSnapshot.date(d.as_of).getTime()/1000;
    if((d.health.points||[]).some(p=>p.ts>end)||(Number.isFinite(d.health.last_sample_ts)&&d.health.last_sample_ts>end))throw new Error("Messwerte nach Kopierstand.");
    return d;
  }
  async function load(){
    const own=++generation;loginMode();
    try{
      const d=validate(await JoSnapshot.read($("key").files[0],"jostage.monitor-copy/v1"));
      if(own!==generation)return;
      current=d.health;asOf=JoSnapshot.date(d.as_of);
      dashboardMode();metrics(current);renderDrives(current);renderStorage(current);renderServices(current);renderAlerts(current);chart(current);
    }catch(e){if(own===generation)loginMode("Kopie nicht lesbar: "+String(e.message));}
  }
  $("login-button").addEventListener("click",load);
  $("refresh").addEventListener("click",()=>{$("key").click();});
  for(const b of $("periods").querySelectorAll("button")){
    b.addEventListener("click",()=>{period=Number(b.dataset.hours);
      for(const q of $("periods").querySelectorAll("button"))q.classList.toggle("active",q===b);
      if(current)chart(current);});
  }
  window.addEventListener("resize",()=>{if(current)chart(current);});
  loginMode();
})();
