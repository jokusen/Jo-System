// SPDX-License-Identifier: EUPL-1.2
"use strict";
const $ = id => document.getElementById(id);
const number = (v, max = 0) => typeof v === "number" && Number.isFinite(v)
  ? new Intl.NumberFormat("de-DE",{minimumFractionDigits:max,maximumFractionDigits:max}).format(v) : "–";
let installing = null;
let updating = false;
let refreshPending = false;
let sessionEpoch = 0;
let heatingRegisters = [];
let shellyRequest = null;
let shellySettingsRequest = null;
let shellySettingsGeneration = 0;
let shellyDiscoveryRequest = null;
let shellyDiscoveryGeneration = 0;
let shellyEnrollment = null;
let shellyFirmwareBaseline = null;
let shellyFirmwareView = 0;
let shellyLedView = 0;
let shellyNameView = 0;
let shellySwitchView = 0;
let shellyRoleView = 0;

function selectWorkspace(view) {
  const options = ["house","heating","data","shelly"];
  if(!options.includes(view)) return;
  $("workspace-house").hidden = view !== "house";
  $("workspace-heating").hidden = view !== "heating";
  $("tab-house").setAttribute("aria-selected",String(view === "house"));
  $("tab-heating").setAttribute("aria-selected",String(view === "heating"));
  $("workspace-data").hidden = view !== "data";
  $("tab-data").setAttribute("aria-selected",String(view === "data"));
  $("workspace-shelly").hidden = view !== "shelly";
  $("tab-shelly").setAttribute("aria-selected",String(view === "shelly"));
  if(view === "shelly") refreshShellyDevices();
  else {clearShellySettings();clearShellyDiscovery();}
  if(view === "data" || view === "house") refresh();
  if(view === "heating") {
    window.temperatureHistory?.refresh();
    refresh();
  }
}
function detail(label,value) {
  const box = document.createElement("div");
  box.className = "detail";
  const name = document.createElement("span");
  const val = document.createElement("b");
  name.textContent = label;
  val.textContent = value;
  box.append(name,val);
  return box;
}
function statusLabel(text, good) {
  $("connection").textContent = text;
  $("connection").style.background = good ? "#164737" : "#60422d";
}
async function get(path) {
  const epoch = sessionEpoch;
  const res = await fetch(path,{cache:"no-store",credentials:"same-origin"});
  if (res.status === 401) { if(epoch===sessionEpoch) showLogin(); throw Error("Anmeldung erforderlich"); }
  if (!res.ok) throw Error("Daten nicht erreichbar");
  return await res.json();
}
function showLogin() {
  sessionEpoch++;
  shellyFirmwareBaseline=null;
  refreshPending = false;
  shellyRequest = null;
  clearShellySettings();clearShellyDiscovery();
  $("shelly-device-refresh").disabled = false;
  window.temperatureHistory?.clear();
  for(const path of VIEW_ROUTES) clearFeed(path);
  $("dashboard").hidden = true;
  $("login").hidden = false;
  statusLabel("Anmeldung nötig", false);
}
function showDashboard() {
  $("login").hidden = true;
  $("dashboard").hidden = false;
  statusLabel("Verbunden", true);
  if(location.hash==="#jodata") selectWorkspace("data");
  else if(!$("workspace-shelly").hidden) refreshShellyDevices();
}
function setMeter(key,reading) {
  const fresh = reading?.available && reading?.online && reading?.fresh && reading?.calibration_valid;
  const watts = fresh && typeof reading.power_w === "number" ? reading.power_w : null;
  $(key).textContent = watts === null ? "–" : number(watts) + " W";
  $(key+"-info").textContent = !reading?.available ? "Keine Messdaten"
    : !reading.online ? "Messquelle offline"
    : !reading.fresh ? "Messwert nicht aktuell oder nicht bestätigt"
    : !reading.calibration_valid ? "Kalibrierung prüfen"
    : watts === null ? "Kein gültiger Wert" : "Aktueller Messwert";
}
function paintOverview(d) {
  for(const key of ["house","ev","lab"]) setMeter(key,d.readings?.[key]);
  const pv = d.pv || {};
  const sampleTime = Date.parse(pv.observed_at);
  const recent = pv.fresh === false && pv.online === true && pv.available === true && Number.isFinite(pv.last_sample_ac_power_w) && Number.isFinite(sampleTime);
  const live = pv.fresh === true && pv.online === true && pv.available === true && Number.isFinite(pv.ac_power_w);
  $("pv").textContent = live ? number(pv.ac_power_w)+" W"
    : recent ? number(pv.last_sample_ac_power_w, 1)+" W" : "–";
  $("pv-info").textContent = live ? "Separat gemessene AC-Leistung"
    : recent ? "Letzte PV-Stichprobe · "+new Intl.DateTimeFormat("de-DE",{hour:"2-digit",minute:"2-digit",timeZone:"Europe/Berlin"}).format(sampleTime)
    : pv.available ? "Keine aktuelle PV-Messung" : "Separate PV-Messquelle noch nicht verfügbar";
  const at = Date.parse(d.as_of);
  $("updated").textContent = Number.isNaN(at) ? "Messwerte geladen" :
    "Zuletzt abgefragt: " + new Intl.DateTimeFormat("de-DE",{hour:"2-digit",minute:"2-digit",second:"2-digit"}).format(at);
}
function paintSolar(d) {
  const hasData = typeof d.generation_kwh === "number" && d.sample_count > 0;
  $("solar-day").textContent = hasData ? number(d.generation_kwh,2)+" kWh" : "–";
  $("solar-info").textContent = hasData
    ? "Messabdeckung: " + number(d.coverage_percent,1)+" % · keine Hochrechnung"
    : "Keine separat gemessene AC-Erzeugung";
}
function paintHeating(d) {
  const panel = $("temperatures");
  panel.replaceChildren();
  if(!d.fresh) {
    $("heating-status").textContent = "Heizungs-Mitschnitt derzeit nicht aktuell";
    $("heating-power").textContent = "";
    return;
  }
  $("heating-status").textContent = "Passiv erfasste Werte";
  for(const t of d.temperatures || []) panel.appendChild(detail(t.label,number(t.value,1)+" °C"));
  $("heating-power").textContent = typeof d.electrical_power_w === "number"
    ? "Aktuelle elektrische Leistung (Eastron): " + number(d.electrical_power_w)+" W"
    : "Keine aktuelle bestätigte Heizungs-Strommessung";
}
function paintClimate(d) {
  const box = $("climate-readings");
  box.replaceChildren();
  const local = d?.source === "shelly_local_ble_relay";
  if(d?.state === "not_configured") {
    $("climate-status").textContent = "Shelly Cloud noch nicht lokal eingerichtet.";
    return;
  }
  if(d?.state !== "ok" && !(local && ["partial","gateways_unavailable"].includes(d?.state))) {
    $("climate-status").textContent = local ?
      "Lokaler Shelly-Bluetooth-Empfang nicht eingerichtet oder nicht verfügbar." :
      "Shelly Cloud nicht erreichbar – keine aktuellen Messwerte.";
    return;
  }
  const at = Date.parse(local ? d.last_local_poll : d.last_cloud_poll);
  $("climate-status").textContent = (local ?
    "Letzter Abruf der lokalen Shelly-Bluetooth-Gateways: " :
    "Letzte erfolgreiche Cloud-Abfrage: ") +
    (Number.isNaN(at) ? "Zeit unbekannt" :
     new Intl.DateTimeFormat("de-DE",{dateStyle:"short",timeStyle:"medium"}).format(at)) +
    (local ? " · Gateway-Empfangszeit; keine bestätigte Sensor-Abtastzeit." +
      (d.state==="partial" ? " · Teilabdeckung: "+number(d.gateways_valid)+" / "+number(d.gateway_count)+" Gateways.":
       d.state==="gateways_unavailable" ? " · Kein Gateway verfügbar.":"") :
    " · Online-Status laut Shelly Cloud; Sensor-Messzeitpunkt nicht bestätigt.");
  paintClimateReadings(box,d.readings,local);
}
function paintClimateReadings(box,readings,local) {
  for(const sensor of Array.isArray(readings)?readings:[]) {
    const label = sensor.label || "Sensor";
    const present = sensor.online === true && sensor.status_recent === true;
    const t = present && typeof sensor.temperature_c === "number" ?
      number(sensor.temperature_c,1) + " °C" : "–";
    const rh = present && typeof sensor.humidity_percent === "number" ?
      number(sensor.humidity_percent) + " %" : "–";
    const battery = present && typeof sensor.battery_percent === "number" ?
      number(sensor.battery_percent) + " %" : "–";
    box.appendChild(detail(label, t + " · " + rh + " rF · Batterie " + battery));
    if(!present) {
      const status = local ? (sensor.status_quality==="conflict" ? "Widersprüchliche Gateway-Empfänge" :
        sensor.status_quality==="decode_rejected" ? "Neuester Paketempfang nicht dekodierbar" :
        "Kein aktueller Bluetooth-Paketempfang am bekannten Gateway") :
        sensor.online === true ?
        "Cloud meldet online, aber letzte Statusmeldung veraltet oder nicht belegbar" :
        "Laut Cloud offline / nicht verfügbar";
      box.appendChild(detail("Messwertqualität", status));
    }
    const reported = Date.parse(local ? sensor.gateway_received_at :
      (sensor.cloud_status_updated_at || ""));
    if(Number.isFinite(reported)) {
      box.appendChild(detail(local ?
        "Letzter Gateway-Paketempfang (keine physische Abtastzeit)" :
        "Letztes Cloud-Statusupdate (keine physische Probenzeit)",
        new Intl.DateTimeFormat("de-DE", {dateStyle:"short",timeStyle:"medium"}).format(reported)));
    }
  }
}

function paintHeatingControl(d) {
  heatingRegisters = Array.isArray(d.registers) ? d.registers : [];
  const ok = d?.source?.fresh === true;
  $("heat-curve-title").textContent = d?.recommended_curve?.title || "Keine sichere Empfehlung verfügbar";
  $("heat-curve-reason").textContent = d?.recommended_curve?.reason || "Daten fehlen.";
  const lg = d.lg || {};
  $("heat-current").replaceChildren(
    detail("LG Betriebsart", lg.mode || "–"),
    detail("Heizkreis-Soll (LG)", ok ? number(lg.heating_target_c,1)+" °C" : "–"),
    detail("Aktuelle Auto-Verschiebung", ok ? number(lg.current_curve_shift_k,1)+" K" : "–"),
    detail("Vorlauf", ok ? number(lg.flow_c,1)+" °C" : "–"),
    detail("Rücklauf", ok ? number(lg.return_c,1)+" °C" : "–"),
    detail("LG Außentemperatur", ok ? number(lg.outdoor_c,1)+" °C" : "–"),
    detail("Shelly draußen", number(d.shelly_outdoor_c,1)+" °C"),
    detail("Außenfühler-Differenz (nicht zeitgleich)", number(d.outdoor_difference_k,1)+" K")
  );
  $("heat-source").textContent = (ok ? "Passiver LG-Mitschnitt aktuell" :
    "Heizungs-Mitschnitt nicht aktuell · Werte ggf. veraltet") +
    " · Aktive Steuerung gesperrt.";
  $("heat-rooms").replaceChildren();
  for(const room of d.rooms || []) {
    const card=document.createElement("article");
    card.className="heating-room";
    const heading=document.createElement("strong");
    heading.textContent=room.name;
    const value=document.createElement("div");
    value.className="heating-room-value";
    value.textContent=number(room.temperature_c,1)+" °C";
    const meta=document.createElement("p");
    meta.className="sub";
    const diff=typeof room.difference_k === "number" ?
       (room.difference_k>0 ? "+" : "")+number(room.difference_k,1)+" K zum Ziel" : "Messwert fehlt";
    meta.textContent="Ziel "+number(room.target_c,1)+" °C · "+diff +
       (d.room_source === "shelly_local_ble_relay" ?
         (room.local_gateway_received === true ?
           " · Gateway-Empfang aktuell, Abtastzeit unbekannt" :
           " · Gateway-Empfang veraltet / nicht belegbar") :
         (room.cloud_status_recent === true ?
           " · Cloudstatus aktuell, BLE-Probenzeit unbekannt" :
           " · Cloudstatus veraltet / nicht belegbar"));
    card.append(heading,value,meta);
    $("heat-rooms").append(card);
  }
  const localRooms = d.room_source === "shelly_local_ble_relay";
  const roomChecked = localRooms ? d.local_gateway_poll_at : d.cloud_poll_at;
  $("heat-room-note").textContent = (localRooms ?
    "Raumwerte aus lokalen Shelly-Bluetooth-Gateways · Abruf: " :
    "Raumwerte aus Shelly Cloud · Cloud-Abfrage: ") +
    (roomChecked ? new Date(roomChecked).toLocaleString("de-DE") : "unbekannt") +
    ". Sensor-Abtastzeit ungeprüft; keine Regelbefehle.";
  paintHeatingRegisters();
}
function paintHeatingRegisters() {
  const list=$("heat-registers");
  list.replaceChildren();
  const q=$("heat-search").value.trim().toLocaleLowerCase("de-DE");
  const device=$("heat-device").value;
  const filtered=heatingRegisters.filter(r=>
    (device==="all" || String(r.unit)===device) &&
    [r.reference,r.label,r.units,r.value].join(" ").toLocaleLowerCase("de-DE").includes(q));
  $("heat-register-count").textContent=filtered.length+" / "+heatingRegisters.length+
    " passiv erfasste Register";
  for(const reg of filtered) {
    const el=document.createElement("article");
    el.className="heating-register";
    const heading=document.createElement("strong");
    heading.textContent=("Gerät "+reg.unit)+
      " · "+(reg.reference||"Register")+" · "+(reg.label||"ohne Bezeichnung");
    const value=document.createElement("b");
    const num=typeof reg.value==="number" ? number(reg.value,2) : (reg.value||"–");
    value.textContent=num+" "+(reg.units||"");
    const meta=document.createElement("div");
    meta.className="sub";
    meta.textContent=(reg.fresh?"Aktuell":"Veraltet / ungeprüft")+
      " · FC"+reg.fc+
      (typeof reg.age_seconds==="number"?" · vor "+number(reg.age_seconds,0)+" s":"")+
      (reg.quality?" · "+reg.quality:"");
    if(!reg.fresh) el.classList.add("heating-register-stale");
    el.append(heading,value,meta);
    list.append(el);
  }
  if(!filtered.length){
    const message=document.createElement("p");
    message.className="sub";
    message.textContent="Keine Parameter für diesen Filter.";
    list.append(message);
  }
}

function paintSystem(d) {
  $("system-status").replaceChildren(
    detail("CPU",number(d.cpu_percent,1)+" %"),
    detail("RAM",number(d.memory_percent,1)+" %"),
    detail("CPU-Temperatur",number(d.cpu_c,1)+" °C")
  );
  $("system-alerts").textContent = d.alerts?.length ? "Warnungen: " + d.alerts.join("; ") :
    "Keine aktuellen Systemwarnungen laut JoEnergy";
}
function paintRecovery(d) {
  const states = {
    kopiert_und_prueft: "Rettung läuft · SHA-256-Prüfung",
    wartet_oder_pausiert: "Wartet / automatische Pause",
    fehlerstopp: "Rettung wegen Fehler angehalten",
    kein_kopiervorgang: "Zurzeit keine Kopie aktiv"
  };
  $("recovery-state").textContent = states[d.state] || "Status unklar";
  $("recovery-bytes").textContent = typeof d.verified_bytes === "number" ? number(d.verified_bytes / 1e9,2) + " GB" : "–";
  $("recovery-files").textContent = number(d.verified_files);
  $("recovery-area").textContent = d.last_area || "–";
  const pct = Number.isFinite(d.percent_sha) ? Math.max(0,Math.min(d.percent_sha,100)) : null;
  $("recovery-percent").textContent = pct===null ? "–" : number(pct,2) + " %";
  $("recovery-bar").style.width = (pct ?? 0) + "%";
  if(pct===null) $("recovery-bar").parentElement.removeAttribute("aria-valuenow");
  else $("recovery-bar").parentElement.setAttribute("aria-valuenow",String(pct));
  $("recovery-file").textContent = "Letzte SHA-verifizierte Datei: " + (d.last_file || "–");
  $("recovery-reason").textContent = d.state === "fehlerstopp" ? "Stoppgrund: " + (d.stop_reason || "Protokolle prüfen") :
    d.controller_at ? "Letztes Steuerungsereignis: " + d.controller_event + " · " + d.controller_at :
    "Noch keine aktuelle Steuerungsmeldung";
}
function paintShelly(d) {
  const box = $("shelly-meters");
  box.replaceChildren();
  for (const m of d.meters || []) {
    const value = m.online && typeof m.power_w === "number" ? number(m.power_w,1) + " W" : "–";
    box.appendChild(detail((m.label || "Shelly") + (typeof m.total_wh === "number" ? " · " + number(m.total_wh / 1000,3) + " kWh" : ""), value));
  }
  $("shelly-note").textContent = d.note || "Messwerte ohne Schaltfunktion.";
}
const dataStates={READY:"Bereit",RUNNING:"Läuft",CONTINUE:"Wird fortgesetzt",DONE:"Etappe fertig",WAIT_MEDIA:"Wartet auf Medium",WAIT_APPROVAL:"Wartet auf Freigabe",WAIT_PROOF:"Wartet auf Nachweis",WAIT_RESOURCES:"Wartet auf Ressourcen",RETRY:"Neuer Versuch geplant"};
const gib=v=>Number.isFinite(v)?number(v/1073741824,2)+" GiB":"–";
function clearData() {
  for(const id of ["free","reserve","removed","reclaimed","interrupted","photos","audio","photo-state","audio-state","cloud","cloud-info","files","catalog-info"]) $("data-"+id).textContent="–";
  for(const id of ["capacity","photo-bar","audio-bar"]) $("data-"+id).hidden=true;
  $("data-jobs").replaceChildren();
  $("data-job-note").textContent="–";
  $("data-fresh").textContent="Keine aktuellen Daten";
  $("data-warning").textContent="JoData-Daten momentan nicht verfügbar.";
}
function paintData(d) {
  clearData();
  const q=d.queue_source||{}, c=d.catalog_source||{};
  const fmt=t=>Number.isFinite(Date.parse(t))?new Intl.DateTimeFormat("de-DE",{dateStyle:"short",timeStyle:"short",timeZone:"Europe/Berlin"}).format(Date.parse(t)):"unbekannt";
  $("data-fresh").textContent=q.state==="fresh"?"Bericht aktuell":q.state==="stale"?"Bericht veraltet":"Nicht erreichbar";
  $("data-warning").textContent="Warteschlange: "+fmt(q.as_of)+(q.state==="stale"?" · Historische Werte, nicht live.":"");
  $("data-free").textContent=gib(d.storage?.free_bytes);
  $("data-reserve").textContent=(Number.isFinite(d.storage?.normal_gib)?"Normalreserve: "+number(d.storage.normal_gib)+" GiB":"Keine Reserveangabe")+(d.storage?.fresh===true?"":" · Speicherwert nicht aktuell");
  if(Number.isFinite(d.storage?.free_bytes)&&d.storage?.normal_gib>0){const m=$("data-capacity");m.max=d.storage.normal_gib;m.value=Math.min(m.max,d.storage.free_bytes/1073741824);m.hidden=false;}
  $("data-removed").textContent=number(d.cleanup?.removed);
  $("data-reclaimed").textContent="Bereinigt: "+gib(d.cleanup?.bytes);
  $("data-interrupted").textContent=Number.isFinite(d.cleanup?.interrupted)?number(d.cleanup.interrupted)+" gesperrte Sonderfälle":(dataStates[d.cleanup?.state]||"–");
  for(const [key,bar,state,field] of [["photos","photo-bar","photo-state","verified"],["audio","audio-bar","audio-state","compared"]]){
    const v=d[key]||{};$("data-"+key).textContent=number(v[field])+" / "+number(v.total);
    $("data-"+state).textContent=(dataStates[v.state]||"Keine Daten")+(Number.isFinite(v.blocked)?" · "+number(v.blocked)+" nicht bestanden":"");
    if(Number.isFinite(v.cursor)&&v.total>0){const b=$("data-"+bar);b.max=v.total;b.value=Math.min(v.cursor,v.total);b.hidden=false;}
  }
  $("data-cloud").textContent=number(d.backup?.cloud_verified)+" / "+number(d.backup?.cloud_total);
  $("data-cloud-info").textContent=Number.isFinite(d.backup?.cloud_partial)?number(d.backup.cloud_partial)+" Teilnachweise · "+number(d.backup.archive_waiting)+" Archivaufträge warten":"Keine Sicherungsdaten";
  $("data-files").textContent=number(d.catalog?.files);
  $("data-catalog-info").textContent=fmt(c.as_of)+(c.state!=="fresh"?" · Nicht aktuell":"")+(d.catalog?.complete?"":" · Inventur unvollständig");
  if(d.jobs) $("data-job-note").textContent=number(d.jobs.total)+" Aufträge · "+number(d.jobs.overdue)+" fällig · "+number(d.jobs.cache_budget_waiting)+" warten am Zwischenspeicherlimit";
  if(d.jobs) for(const [s,n] of Object.entries(d.jobs.states||{})) if(n>0&&dataStates[s]) $("data-jobs").append(detail(dataStates[s],number(n)));
}
const shellyDeviceStates={ok:"Lokal erreichbar",unavailable:"Nicht erreichbar",identity_mismatch:"Gerätezuordnung stimmt nicht",invalid_response:"Ungültige oder nicht unterstützte Antwort"};
const shellyFeatures={configuration:"Konfiguration lesen",firmware_update:"Firmware-Update",cloud_config:"Cloud-Einstellung",switch:"Schalten",switch_config:"Schaltkonfiguration",wifi_config:"WLAN-Einrichtung",ethernet_config:"Ethernet-Einstellung",system_config:"Systemeinstellungen",backup:"Sichern",restore:"Wiederherstellen",schedule_read:"Zeitpläne lesen",schedule_create:"Zeitpläne anlegen",bthome_enrollment:"BTHome koppeln"};
function paintShellyDevices(d) {
  const box=$("shelly-device-list");box.replaceChildren();
  if(!Array.isArray(d?.devices)) {$("shelly-device-status").textContent="Geräte nicht eingerichtet oder aktuell nicht erreichbar.";return;}
  $("shelly-device-status").textContent=`${number(d.devices_valid)} von ${number(d.device_count)} Geräten lokal erreichbar · nur Anzeige`;
  for(const row of d.devices) {
    const card=document.createElement("article");card.className="card";
    const title=document.createElement("h3");title.textContent=String(row.label||"Gerät");
    const state=document.createElement("p");state.className="sub";state.textContent=shellyDeviceStates[row.state]||"Status unbekannt";
    card.append(title,state);
    if(row.state==="ok") {
      const model=document.createElement("p");model.textContent=`${row.model||"Unbekannt"} · Generation ${number(row.generation)}`;
      const firmware=document.createElement("p");firmware.textContent=`Firmware: ${row.firmware||"Unbekannt"}${row.stable_update_version?" · Gemeldetes stabiles Update: "+row.stable_update_version:" · Kein stabiles Update gemeldet"}`;
      card.append(model,firmware,detail("Shelly Cloud",row.cloud_connected===true?"Verbunden":row.cloud_connected===false?"Nicht verbunden":"Unbekannt"));
      if(Array.isArray(row.switch_channels)) for(const ch of row.switch_channels) card.append(detail(`Schalter ${number(ch.id)}`,ch.output===true?"Ein":ch.output===false?"Aus":"Unbekannt"));
      const capabilities=Object.entries(shellyFeatures).filter(([k])=>row.capabilities?.[k]===true).map(([,label])=>label);
      if(capabilities.length) card.append(detail("Unterstützte Funktionen (noch nicht freigegeben)",capabilities.join(" · ")));
      if(Array.isArray(row.components)&&row.components.length) card.append(detail("Komponenten",row.components.join(", ")));
      if(row.critical_role===true) card.append(detail("Geschützte Zuordnung","Steuerung nicht aktiviert"));
      if(Number.isInteger(row.registry_slot)&&row.registry_slot>=1&&row.registry_slot<=16&&typeof row.label==="string") {
        const button=document.createElement("button");button.type="button";button.textContent="Einstellungen anzeigen";
        button.addEventListener("click",()=>openShellySettings(row.registry_slot,row.label));card.append(button);
      }
    }
    box.append(card);
  }
}
const shellySettingStates={ok:"Gelesen",unsupported:"Nicht unterstützt",unavailable:"Nicht erreichbar",invalid_response:"Ungültige Antwort"};
const shellyScheduleLabels={firmware_stable:"Stabiles Firmware-Update",firmware_beta:"Beta-Firmware-Update",firmware_other:"Anderer / unbekannter Firmware-Pfad",firmware_check:"Firmwareprüfung",switch:"Schaltaktion",script:"Skript",other:"Andere Aktion (nicht im Detail angezeigt)"};
const settingBool=v=>v===true?"Ein":v===false?"Aus":"Unbekannt";
function clearShellySettings() {
  shellySettingsGeneration++;
  $("shelly-settings-panel").hidden=true;$("shelly-settings-title").textContent="Geräte-Einstellungen";
  $("shelly-settings-status").textContent="Einstellungen noch nicht abgefragt.";$("shelly-settings-list").replaceChildren();
}
function scheduleTime(spec){
  if(typeof spec!=="string") return "Nicht darstellbarer Zeitpunkt";
  const match=spec.match(/^0 ([0-9]{1,2}) ([0-9]{1,2}) \* \* (?:\*|SUN,MON,TUE,WED,THU,FRI,SAT)$/);
  if(match&&Number(match[1])<60&&Number(match[2])<24)return `Täglich ${match[2].padStart(2,"0")}:${match[1].padStart(2,"0")} Uhr (Gerätezeit)`;
  return spec;
}
const firmwareBlockerLabels={protected_role:"Geschützte Zuordnung",configured_dependency:"Aktuell als Messgerät oder BLE-Gateway zugeordnet",update_unsupported:"Update-Methode nicht bestätigt",stable_update_unknown:"Update-Status unbekannt",no_new_stable_version_reported:"Keine neue stabile Version gemeldet",multi_step_update:"Mehrstufiges Update gemeldet",restart_state_unknown:"Neustartstatus unbekannt",restart_required:"Neustart bereits erforderlich",schedule_unknown:"Zeitpläne nicht vollständig beurteilbar",firmware_schedule_active:"Firmware-Zeitplan bereits aktiv"};
function paintFirmwareMaintenance(box,d) {
  const f=d.firmware_maintenance;
  if(!f||f.update_enabled!==false||typeof f.current_version!=="string"||!/^([0-9a-f]{64})$/.test(f.binding||""))return;
  const title=document.createElement("h3");title.textContent="Firmware-Wartung";box.append(title);
  box.append(detail("Installierte Version",f.current_version),
             detail("Gemeldete stabile Version (Geräte-Cache)",f.update_state==="reported"?f.reported_stable_version||"Unbekannt":f.update_state==="none_reported"?"Keine gemeldet":"Unbekannt"),
             detail("Neustart erforderlich",f.restart_required===true?"Ja":f.restart_required===false?"Nein":"Unbekannt"),
             detail("Laufzeit seit Neustart",Number.isSafeInteger(f.uptime_seconds)?number(f.uptime_seconds)+" s":"Unbekannt"),
             detail("Konfigurationsrevision",Number.isSafeInteger(f.config_revision)?number(f.config_revision):"Unbekannt"),
             detail("Zeitplanrevision",Number.isSafeInteger(f.schedule_revision)?number(f.schedule_revision):"Unbekannt"),
             detail("Aktive Firmware-Zeitpläne",Array.isArray(f.active_firmware_schedule_ids)?f.active_firmware_schedule_ids.length?f.active_firmware_schedule_ids.join(", "):"Keine gemeldet":"Unbekannt"));
  if(f.multi_step_reported===true)box.append(detail("Update in mehreren Schritten","Endzustand noch nicht ableitbar"));
  const backupCreated=Number.isSafeInteger(f.backup_reported_created)&&f.backup_reported_created>0&&f.backup_reported_created<=8640000000000;
  box.append(detail("Gerätesicherung",f.backup_reported_failed===true?"Letzter Sicherungsversuch fehlgeschlagen":backupCreated?new Date(f.backup_reported_created*1000).toISOString()+" · nicht wiederherstellungsgeprüft":f.backup_create_supported===true?"Methode vorhanden · Sicherung nicht nachgewiesen":"Keine Sicherung nachgewiesen"));
  box.append(detail("Manuelles Update","Nur nach neuer Herstellerprüfung, für qualifizierte Geräte und ausdrücklich getrennte Last. Keine geprüfte Firmware-Rückkehr."));
  for(const reason of Array.isArray(f.manual_update_blockers)?f.manual_update_blockers:[])if(firmwareBlockerLabels[reason])box.append(detail("Wartungshinweis",firmwareBlockerLabels[reason]));
  const before=shellyFirmwareBaseline;
  if(before){
    if(before.binding!==f.binding)box.append(detail("Vorher-/Nachher-Prüfung","Zuordnung nicht mehr vergleichbar (anderes Gerät oder Neustart von JoHome)."));
    else {
      box.append(detail("Vorher-Stand "+before.current_version,before.observed_at));
      if(Date.parse(d.observed_at)>Date.parse(before.observed_at)){
        const version=before.reported_stable_version===f.current_version&&before.current_version!==f.current_version
          ? "Zielversion beobachtet":before.current_version===f.current_version?"Version unverändert":"Andere Version beobachtet";
        box.append(detail("Erneut lokal erreichbar",version+" · "+f.current_version));
        for(const [key,name] of [["config_revision","Konfigurationsrevision"],["schedule_revision","Zeitplanrevision"]]){
          const a=before[key],b=f[key];
          box.append(detail(name,Number.isSafeInteger(a)&&Number.isSafeInteger(b)?name+(a===b?" gleich gemeldet":" verändert")+" ("+a+" → "+b+")":"Nicht vergleichbar"));
        }
        if(Number.isSafeInteger(before.uptime_seconds)&&Number.isSafeInteger(f.uptime_seconds)&&f.uptime_seconds<before.uptime_seconds)box.append(detail("Laufzeit","Neu gestartet oder Laufzeit zurückgesetzt"));
        box.append(detail("Prüfgrenze","Momentaufnahme; weder erfolgreicher OTA-Abschluss noch unveränderte Konfiguration, Messwerte oder Firmware-Rollback nachgewiesen."));
      }
    }
  }
  if(!Number.isFinite(Date.parse(d.observed_at)))return;
  const epoch=sessionEpoch,gen=shellySettingsGeneration,view=++shellyFirmwareView;
  const current=()=>epoch===sessionEpoch&&gen===shellySettingsGeneration&&view===shellyFirmwareView&&!$("dashboard").hidden&&!$("workspace-shelly").hidden;
  const save=document.createElement("button");save.type="button";save.textContent="Vorher-Stand merken";
  save.addEventListener("click",()=>{if(current()){shellyFirmwareBaseline={...f,observed_at:d.observed_at};paintShellySettings(d);}});
  const refresh=document.createElement("button");refresh.type="button";refresh.textContent="Erneut prüfen";
  refresh.addEventListener("click",()=>{if(current())return openShellySettings(d.registry_slot,d.label);});
  box.append(save,refresh);
  if(f.check_method_supported!==true)return;
  const check=document.createElement("button");check.type="button";check.textContent="Jetzt Hersteller-Version prüfen";
  const result=document.createElement("div");
  box.append(check,detail("Herstellerprüfung","Nur auf Wunsch: Das Gerät fragt seinen Update-Dienst ab. Kein automatischer Firmware-Start."),result);
  let busy=false,requestGeneration=0;
  check.addEventListener("click",async()=>{
    if(!current()||busy)return;
    const run=++requestGeneration;
    const show=()=>current()&&run===requestGeneration;
    busy=true;check.disabled=true;result.replaceChildren(detail("Herstellerprüfung","Läuft …"));
    try{
      const data=await enrollmentPost("/api/shelly-firmware-check",{slot:d.registry_slot,label:d.label},epoch);
      if(!show())return;
      if(data?.state!=="checked"||data.registry_slot!==d.registry_slot||data.label!==d.label||data.manufacturer_check!==true)throw Error("Ungültige Prüfung");
      result.replaceChildren(detail("Aktuell gemeldete Version",data.reported_stable_version||"Keine stabile Version gemeldet"),detail("Installiert",data.current_version||"Unbekannt"));
      const reasons={...firmwareBlockerLabels,unsupported_update_adapter:"Modell, Anschluss oder Authentifizierung noch nicht qualifiziert",no_new_stable_version:"Keine neue stabile Version gemeldet",multi_step:"Mehrstufiges Update",restart_unknown_or_required:"Neustartstatus unbekannt oder erforderlich",load_or_component_unsafe:"Schaltausgang oder Komponenten nicht qualifiziert",switch_config_unknown:"Schaltkonfiguration unbekannt",switch_config_unknown_or_unsafe:"Wiederanlauf oder Automatik nicht sicher",schedules_unknown:"Zeitpläne unbekannt",schedule_active:"Aktiver Zeitplan",previous_outcome_unverified:"Vorheriger Versuch nicht verifiziert",attempt_limit:"Weitere Wartung erst nach Prüfung"};
      for(const reason of Array.isArray(data.blockers)?data.blockers:[])if(reasons[reason])result.append(detail("Manuelles Update gesperrt",reasons[reason]));
      if(data.manual_update_candidate===true&&typeof data.proof==="string"&&typeof data.reported_stable_version==="string"){
        const message=document.createElement("p");message.textContent="Das Gerät kann sofort oder mehrfach neu starten. Last physisch abtrennen. Nur die dann angebotene stabile Hersteller-Version wird angefordert, nicht eine fest gepinnte Version. Keine geprüfte Wiederherstellung. Auswahl zwei Minuten gültig.";
        const update=document.createElement("button");update.type="button";update.textContent="Last abgetrennt – stabiles Update starten";
        let used=false;
        update.addEventListener("click",async()=>{
          if(!show()||busy||used)return;
          used=true;busy=true;update.disabled=true;check.disabled=true;
          try{
            const r=await enrollmentPost("/api/shelly-firmware-update",{slot:d.registry_slot,label:d.label,proof:data.proof,load_disconnected:true},epoch);
            if(!show())return;
            if(r?.registry_slot!==d.registry_slot||r.label!==d.label||r.update_completion_verified!==false)throw Error("Ungültige Antwort");
            result.replaceChildren(detail("Update-Anforderung",r.state==="request_acknowledged"?"Anforderung bestätigt; Abschluss nicht nachgewiesen.":"Ausgang unklar; nicht erneut auslösen."),detail("Nächster Schritt","Gerät zurückkehren lassen und erneut lokal prüfen. Kein automatischer Wiederholungsversuch."));
          }catch(_){if(show())result.replaceChildren(detail("Update-Anforderung","Kein sicherer Nachweis. Nicht erneut auslösen; lokal erneut prüfen."));}
          finally{busy=false;if(show())check.disabled=false;}
        });
        result.append(message,update);
      }
    }catch(_){if(show())result.replaceChildren(detail("Herstellerprüfung","Prüfung nicht bestätigt. Kein Update gestartet."));}
    finally{busy=false;if(show())check.disabled=false;}
  });
}
function paintShellyLed(box,d){
  if(d.indicator_config_supported!==true)return;
  const epoch=sessionEpoch,gen=shellySettingsGeneration,view=++shellyLedView;
  const current=()=>epoch===sessionEpoch&&gen===shellySettingsGeneration&&view===shellyLedView&&!$("dashboard").hidden&&!$("workspace-shelly").hidden;
  const title=document.createElement("h3");title.textContent="Geräte-LED / Nachtmodus";
  const read=document.createElement("button");read.type="button";read.textContent="LED-Anzeige einrichten";
  const panel=document.createElement("div");box.append(title,read,panel);
  let busy=false,request=0;
  read.addEventListener("click",async()=>{
    if(!current()||busy)return;
    const run=++request,show=()=>current()&&request===run;
    busy=true;read.disabled=true;panel.replaceChildren(detail("LED-Einstellungen","Lokal lesen …"));
    try{
      const data=await enrollmentPost("/api/shelly-led-read",{slot:d.registry_slot,label:d.label},epoch);
      if(!show())return;
      if(data?.state!=="read"||data.registry_slot!==d.registry_slot||data.label!==d.label||typeof data.proof!=="string"||!data.night_mode)throw Error("Ungültige LED-Einstellungen");
      function select(label,values,value){
        const el=document.createElement("select");el.setAttribute("aria-label",label);
        for(const [key,text] of values){const o=document.createElement("option");o.value=key;o.textContent=text;el.append(o);}el.value=String(value);return el;
      }
      function input(label,type,value){const el=document.createElement("input");el.type=type;el.setAttribute("aria-label",label);el.value=String(value);return el;}
      function field(label,element){const l=document.createElement("label");l.textContent=label+" ";l.append(element);return l;}
      const mode=select("LED-Modus",[["power","Leistung"],["switch","Schaltzustand"],["off","Aus"]],data.mode);
      const enable=select("Nachtmodus",[["false","Aus"],["true","Ein"]],data.night_mode.enable);
      const brightness=input("Nacht-Helligkeit","number",data.night_mode.brightness);brightness.min="0";brightness.max="100";brightness.step="1";
      const from=input("Nachtbeginn","time",data.night_mode.active_between[0]||""),to=input("Nachtende","time",data.night_mode.active_between[1]||"");
      const save=document.createElement("button");save.type="button";save.textContent="Nur LED-Einstellungen übernehmen";
      const msg=document.createElement("p");msg.textContent="Nur die Kontrollleuchte; kein Schaltbefehl. Zeiten gelten in Gerätezeit. Auswahl zwei Minuten gültig. Kein erzwungener Neustart.";
      panel.replaceChildren(field("LED-Modus",mode),field("Nachtmodus",enable),field("Nacht-Helligkeit %",brightness),field("Nachtbeginn",from),field("Nachtende",to),save,msg);
      let used=false;
      save.addEventListener("click",async()=>{
        if(!show()||busy||used)return;
        const clock=/^(?:[01][0-9]|2[0-3]):[0-5][0-9]$/;
        const empty=enable.value==="false"&&!from.value&&!to.value;
        if(!["power","switch","off"].includes(mode.value)||!["true","false"].includes(enable.value)||!/^\d{1,3}$/.test(brightness.value)||Number(brightness.value)>100||(!empty&&(!clock.test(from.value)||!clock.test(to.value)||from.value===to.value))){
          msg.textContent="Bitte gültige LED-Werte und zwei verschiedene Uhrzeiten eingeben.";return;
        }
        used=true;busy=true;save.disabled=true;read.disabled=true;
        try{
          const r=await enrollmentPost("/api/shelly-led-set",{slot:d.registry_slot,label:d.label,proof:data.proof,mode:mode.value,night_mode:{enable:enable.value==="true",brightness:Number(brightness.value),active_between:empty?[]:[from.value,to.value]}},epoch);
          if(!show())return;
          if(r?.registry_slot!==d.registry_slot||r.label!==d.label||r.reboot_requested!==false)throw Error("Ungültige Antwort");
          const states={verified:"LED-Konfiguration zurückgelesen und bestätigt.",unchanged:"Keine Änderung notwendig.",restart_required:"Gespeichert; Gerät meldet Neustartbedarf. Kein Neustart ausgelöst.",verification_mismatch:"Konfiguration nicht vollständig bestätigt. Erneut lesen; nicht automatisch wiederholen.",outcome_unknown:"Ausgang unklar; erneut lesen, nicht blind wiederholen."};
          panel.replaceChildren(detail("LED-Einstellungen",states[r.state]||"Ergebnis unklar"));
        }catch(_){if(show())panel.replaceChildren(detail("LED-Einstellungen","Ergebnis nicht bestätigt. Bitte erneut lesen; kein automatischer Wiederholungsversuch."));}
        finally{busy=false;if(show())read.disabled=false;}
      });
    }catch(_){if(show())panel.replaceChildren(detail("LED-Einstellungen","Diese Gerätekonfiguration ist nicht lesbar oder unterstützt."));}
    finally{busy=false;if(show())read.disabled=false;}
  });
}
function paintShellySwitch(box,d){
  if(d.role!=="general"||d.normal_switch_candidate!==true)return;
  const epoch=sessionEpoch,gen=shellySettingsGeneration,view=++shellySwitchView;
  const current=()=>epoch===sessionEpoch&&gen===shellySettingsGeneration&&view===shellySwitchView&&!$("dashboard").hidden&&!$("workspace-shelly").hidden;
  const title=document.createElement("h3");title.textContent="Normale Steckdose";
  const read=document.createElement("button");read.type="button";read.textContent="Steckdose bedienen";
  const panel=document.createElement("div");box.append(title,read,panel);
  let busy=false,request=0;
  read.addEventListener("click",async()=>{
    if(!current()||busy)return;
    const run=++request,show=()=>current()&&request===run;
    busy=true;read.disabled=true;panel.replaceChildren(detail("Schaltzustand","Lokal prüfen …"));
    try{
      const data=await enrollmentPost("/api/shelly-switch-read",{slot:d.registry_slot,label:d.label},epoch);
      if(!show())return;
      if(data?.state!=="read"||data.registry_slot!==d.registry_slot||data.label!==d.label||typeof data.proof!=="string"||typeof data.output!=="boolean")throw Error("Ungültiger Schaltzustand");
      const on=!data.output;
      const button=document.createElement("button");button.type="button";button.textContent=on?"Last geeignet – einschalten":"Last geeignet – ausschalten";
      const msg=document.createElement("p");msg.textContent="Nur für gewöhnliche, unkritische Verbraucher. Prüfe, dass die Last jetzt gefahrlos geschaltet werden darf. Auswahl zwei Minuten gültig.";
      panel.replaceChildren(detail("Aktueller Ausgang",data.output?"Ein":"Aus"),msg,button);
      let used=false;
      button.addEventListener("click",async()=>{
        if(!show()||busy||used)return;
        used=true;busy=true;button.disabled=true;read.disabled=true;
        try{
          const r=await enrollmentPost("/api/shelly-switch-set",{slot:d.registry_slot,label:d.label,proof:data.proof,on,load_safe:true},epoch);
          if(!show())return;
          if(r?.registry_slot!==d.registry_slot||r.label!==d.label||r.requested_output!==on||r.retry_automatic!==false)throw Error("Ungültige Antwort");
          const verified=r.state==="verified"&&r.output===on;
          panel.replaceChildren(detail("Schaltzustand",verified?(on?"Ein – zurückgelesen und bestätigt":"Aus – zurückgelesen und bestätigt"):"Ausgang nicht bestätigt. Bitte erneut lesen; kein automatischer Wiederholungsversuch."));
        }catch(_){if(show())panel.replaceChildren(detail("Schaltzustand","Ausgang nicht bestätigt. Bitte erneut lesen; kein automatischer Wiederholungsversuch."));}
        finally{busy=false;if(show())read.disabled=false;}
      });
    }catch(_){if(show())panel.replaceChildren(detail("Schaltzustand","Gerät aktuell nicht für Schaltbefehle qualifiziert."));}
    finally{busy=false;if(show())read.disabled=false;}
  });
}
function paintShellyRole(box,d){
  if(d.role!=="unassigned"||d.role_assignment_candidate!==true)return;
  const epoch=sessionEpoch,gen=shellySettingsGeneration,view=++shellyRoleView;
  const current=()=>epoch===sessionEpoch&&gen===shellySettingsGeneration&&view===shellyRoleView&&!$("dashboard").hidden&&!$("workspace-shelly").hidden;
  const title=document.createElement("h3");title.textContent="Gerätezuordnung";
  const read=document.createElement("button");read.type="button";read.textContent="Als normale Steckdose einrichten";
  const panel=document.createElement("div");box.append(title,read,panel);
  let busy=false,request=0;
  read.addEventListener("click",async()=>{
    if(!current()||busy)return;
    const run=++request,show=()=>current()&&request===run;
    busy=true;read.disabled=true;panel.replaceChildren(detail("Gerätezuordnung","Prüfe Eignung …"));
    try{
      const data=await enrollmentPost("/api/shelly-role-preview",{slot:d.registry_slot,label:d.label},epoch);
      if(!show())return;
      if(data?.state!=="candidate"||data.registry_slot!==d.registry_slot||data.label!==d.label||data.role!=="unassigned"||data.control_enabled!==false||typeof data.proof!=="string")throw Error("Ungültige Zuordnung");
      const button=document.createElement("button");button.type="button";button.textContent="Nur gewöhnliche Last – Rolle speichern";
      const msg=document.createElement("p");msg.textContent="Bestätige nur eine gewöhnliche, unkritische Verbrauchersteckdose, die nicht als BLE-Gateway, Zähler, Wallbox-, Heizungs-, PC- oder sonstige abhängige Versorgung dient. Externe Verwendungen musst du selbst ausschließen. Ändert nur die Zuordnung in JoHome, keine Geräteeinstellung.";
      panel.replaceChildren(msg,button);
      let used=false;
      button.addEventListener("click",async()=>{
        if(!show()||busy||used)return;
        used=true;busy=true;button.disabled=true;read.disabled=true;
        try{
          const r=await enrollmentPost("/api/shelly-role-general",{slot:d.registry_slot,label:d.label,proof:data.proof,ordinary_load_only:true},epoch);
          if(!show())return;
          if(r?.state!=="classified"||r.registry_slot!==d.registry_slot||r.label!==d.label||r.role!=="general"||r.control_enabled!==false)throw Error("Ungültige Antwort");
          await openShellySettings(d.registry_slot,d.label);
        }catch(_){if(show())panel.replaceChildren(detail("Gerätezuordnung","Nicht bestätigt. Bitte erneut lesen; kein automatischer Wiederholungsversuch."));}
        finally{busy=false;if(show())read.disabled=false;}
      });
    }catch(_){if(show())panel.replaceChildren(detail("Gerätezuordnung","Gerät nicht für diese Rolle qualifiziert."));}
    finally{busy=false;if(show())read.disabled=false;}
  });
}
function paintShellyName(box,d){
  if(d.name_config_supported!==true)return;
  const epoch=sessionEpoch,gen=shellySettingsGeneration,view=++shellyNameView;
  const current=()=>epoch===sessionEpoch&&gen===shellySettingsGeneration&&view===shellyNameView&&!$("dashboard").hidden&&!$("workspace-shelly").hidden;
  const title=document.createElement("h3");title.textContent="Gerätename";
  const read=document.createElement("button");read.type="button";read.textContent="Gerätenamen bearbeiten";
  const panel=document.createElement("div");box.append(title,read,panel);
  let busy=false,request=0;
  read.addEventListener("click",async()=>{
    if(!current()||busy)return;
    const run=++request,show=()=>current()&&request===run;
    busy=true;read.disabled=true;panel.replaceChildren(detail("Gerätename","Lokal lesen …"));
    try{
      const data=await enrollmentPost("/api/shelly-name-read",{slot:d.registry_slot,label:d.label},epoch);
      if(!show())return;
      if(data?.state!=="read"||data.registry_slot!==d.registry_slot||data.label!==d.label||typeof data.proof!=="string"||(data.name!==null&&typeof data.name!=="string"))throw Error("Ungültiger Name");
      const name=document.createElement("input");name.type="text";name.setAttribute("aria-label","Shelly-Gerätename");name.maxLength=64;name.value=data.name||"";
      const save=document.createElement("button");save.type="button";save.textContent="Nur Gerätenamen speichern";
      const msg=document.createElement("p");msg.textContent="Ändert nur den freundlichen Gerätenamen in Shelly (auch die Anzeige bei Geräteerkennung), nicht JoHomes Zuordnung, Hostname, Schaltzustand oder Netzwerkeinstellungen. Kein erzwungener Neustart.";
      panel.replaceChildren(detail("Bisher",data.name||"Nicht gesetzt"),name,msg,save);
      let used=false;
      save.addEventListener("click",async()=>{
        if(!show()||busy||used)return;
        if(!name.value||name.value!==name.value.trim()||name.value.length>64){msg.textContent="Bitte einen gültigen Namen eingeben.";return;}
        used=true;busy=true;save.disabled=true;read.disabled=true;
        try{
          const r=await enrollmentPost("/api/shelly-name-set",{slot:d.registry_slot,label:d.label,proof:data.proof,name:name.value},epoch);
          if(!show())return;
          if(r?.registry_slot!==d.registry_slot||r.label!==d.label||r.reboot_requested!==false||r.retry_automatic!==false)throw Error("Ungültige Antwort");
          const confirmed=["verified","unchanged","restart_required"].includes(r.state)&&typeof r.name==="string"&&r.name===name.value;
          const outcome=confirmed?r.name+(r.state==="restart_required"?" – gespeichert, Neustartbedarf gemeldet; kein Neustart ausgelöst.":" – bestätigt."):"Name nicht vollständig bestätigt. Erneut lesen; nicht automatisch wiederholen.";
          panel.replaceChildren(detail("Gerätename",outcome));
        }catch(_){if(show())panel.replaceChildren(detail("Gerätename","Ergebnis nicht bestätigt. Bitte erneut lesen; kein automatischer Wiederholungsversuch."));}
        finally{busy=false;if(show())read.disabled=false;}
      });
    }catch(_){if(show())panel.replaceChildren(detail("Gerätename","Name nicht lesbar oder unterstützte Konfiguration nicht bestätigt."));}
    finally{busy=false;if(show())read.disabled=false;}
  });
}
function paintShellySettings(d) {
  const box=$("shelly-settings-list");box.replaceChildren();
  if(!["ok","partial"].includes(d?.state)||d.reported_identity_match!==true||d.control_enabled!==false){$("shelly-settings-status").textContent="Einstellungen nicht verfügbar oder Gerätezuordnung nicht bestätigt.";return;}
  $("shelly-settings-status").textContent=d.state==="partial"?"Teilweise lesbar · nicht bestätigte Felder bleiben unbekannt":"Lokale Einstellungen gelesen · keine Änderungen";
  if(d.cloud){box.append(detail("Cloud-Einstellung",d.cloud.state==="ok"?settingBool(d.cloud.enabled):shellySettingStates[d.cloud.state]||"Unbekannt"));box.append(detail("Cloud-Verbindung",d.cloud.connected===true?"Verbunden":d.cloud.connected===false?"Nicht verbunden":"Unbekannt"));}
  if(d.network){box.append(detail("WLAN",d.network.wifi_status==="got ip"?"IP erhalten":d.network.wifi_status||"Unbekannt"));box.append(detail("WLAN-Signal",Number.isFinite(d.network.wifi_rssi_dbm)?number(d.network.wifi_rssi_dbm)+" dBm":"Unbekannt"));box.append(detail("Ethernet-Adresse",d.network.ethernet_address_present===true?"Vorhanden":d.network.ethernet_address_present===false?"Nicht vorhanden":"Unbekannt"));}
  if(d.switches?.state==="ok"&&Array.isArray(d.switches.channels)) {
    const initial={off:"Aus",on:"Ein",restore_last:"Letzten Zustand wiederherstellen",match_input:"Eingang übernehmen"};
    for(const ch of d.switches.channels){box.append(detail(`Schalter ${number(ch.id)} · Verhalten nach Stromausfall`,initial[ch.initial_state]||"Unbekannt"));box.append(detail(`Schalter ${number(ch.id)} · Auto-Ein`,settingBool(ch.auto_on)+(Number.isFinite(ch.auto_on_delay_s)?` · ${number(ch.auto_on_delay_s)} s`:"")));box.append(detail(`Schalter ${number(ch.id)} · Auto-Aus`,settingBool(ch.auto_off)+(Number.isFinite(ch.auto_off_delay_s)?` · ${number(ch.auto_off_delay_s)} s`:"")));}
  }else if(d.switches)box.append(detail("Schaltereinstellungen",shellySettingStates[d.switches.state]||"Unbekannt"));
  if(d.schedules?.state==="ok"&&Array.isArray(d.schedules.jobs)) {
    if(!d.schedules.jobs.length)box.append(detail("Zeitpläne","Keine eingerichtet"));
    for(const job of d.schedules.jobs){const actions=Array.isArray(job.actions)?job.actions.map(x=>shellyScheduleLabels[x]||"Andere Aktion").join(" · "):"Unbekannt";box.append(detail(`Zeitplan ${number(job.id)} · ${job.enabled?"Aktiv":"Inaktiv"}`,`${scheduleTime(job.timespec)} · ${actions||"Keine Aktion"}`));}
  }else if(d.schedules)box.append(detail("Zeitpläne",shellySettingStates[d.schedules.state]||"Unbekannt"));
  paintFirmwareMaintenance(box,d);
  paintShellyLed(box,d);
  paintShellyName(box,d);
  paintShellySwitch(box,d);
  paintShellyRole(box,d);
}
function openShellySettings(slot,label) {
  if($("dashboard").hidden||$("workspace-shelly").hidden||!Number.isInteger(slot)||slot<1||slot>16||typeof label!=="string")return Promise.resolve();
  const generation=++shellySettingsGeneration,epoch=sessionEpoch,prior=shellySettingsRequest,discovery=shellyDiscoveryRequest,inventory=shellyRequest;
  $("shelly-settings-panel").hidden=false;$("shelly-settings-title").textContent=`Einstellungen · ${label}`;
  $("shelly-settings-status").textContent="Lokale Einstellungen werden geladen …";$("shelly-settings-list").replaceChildren();
  const visible=()=>generation===shellySettingsGeneration&&epoch===sessionEpoch&&!$("workspace-shelly").hidden&&!$("dashboard").hidden;
  const task=(async()=>{
    await Promise.all([prior,discovery,inventory].filter(Boolean).map(p=>p.catch(()=>{})));
    if(!visible())return;
    try {const d=await get(`/api/shelly-device-settings?slot=${slot}&label=${encodeURIComponent(label)}`);if(visible())paintShellySettings(d?.label===label&&d?.registry_slot===slot?d:{});}
    catch(_) {if(visible())paintShellySettings({});}
  })();
  shellySettingsRequest=task;return task.finally(()=>{if(shellySettingsRequest===task)shellySettingsRequest=null;});
}
const shellyDiscoveryStates={known:"Bereits zugeordnet",known_address_changed:"Andere Adresse für ein bekanntes Gerät",identity_conflict:"Identität stimmt nicht mit Zuordnung überein",candidate:"Neuer Gen2+-Kandidat",legacy_candidate:"Gen1-Kandidat (Adapter noch nicht vorhanden)",unavailable:"Nicht erreichbar",invalid_response:"Unbestätigte Geräteidentität"};
function clearShellyDiscovery(){
  shellyDiscoveryGeneration++;
  clearShellyEnrollment();$("shelly-enrollment-status").textContent="";$("shelly-probe-actions").replaceChildren();
  $("shelly-discovery-status").textContent="Noch nicht gesucht. Fehlende Ankündigung bedeutet nicht offline.";
  $("shelly-discovery-list").replaceChildren();$("shelly-probe-address").value="";$("shelly-probe-result").textContent="";
  $("shelly-discovery-button").disabled=false;$("shelly-probe-button").disabled=false;
}
function candidateText(row){
  const state=shellyDiscoveryStates[row.state]||"Unbekannt";
  return [state,row.address,row.model,row.firmware?`Firmware ${row.firmware}`:null,row.label].filter(x=>typeof x==="string"&&x).join(" · ");
}
function clearShellyEnrollment(){
  shellyEnrollment=null;$("shelly-enrollment-panel").hidden=true;
  $("shelly-enrollment-label").value="";$("shelly-enrollment-info").textContent="";
  $("shelly-enrollment-submit").disabled=false;
}
function candidateAction(row,container){
  if(row?.state!=="candidate"||row.control_enabled!==false||typeof row.address!=="string")return;
  const button=document.createElement("button");button.type="button";button.textContent="Aufnahme vorbereiten";
  button.addEventListener("click",()=>prepareShellyEnrollment(row.address));container.append(button);
}
async function enrollmentPost(path,body,epoch){
  const res=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},credentials:"same-origin",cache:"no-store",body:JSON.stringify(body)});
  if(res.status===401){if(epoch===sessionEpoch)showLogin();throw Error("Anmeldung erforderlich");}
  if(!res.ok)throw Error("Aufnahme nicht bestätigt");
  return await res.json();
}
function prepareShellyEnrollment(address){
  if($("dashboard").hidden||$("workspace-shelly").hidden||shellyDiscoveryRequest)return Promise.resolve();
  clearShellyEnrollment();
  const gen=++shellyDiscoveryGeneration,epoch=sessionEpoch;
  const visible=()=>gen===shellyDiscoveryGeneration&&epoch===sessionEpoch&&!$("workspace-shelly").hidden&&!$("dashboard").hidden;
  const prior=[shellySettingsRequest,shellyRequest].filter(Boolean);
  $("shelly-enrollment-status").textContent="Identität wird erneut geprüft …";
  const task=(async()=>{
    await Promise.all(prior.map(p=>p.catch(()=>{})));if(!visible())return;
    try{
      const data=await enrollmentPost("/api/shelly-enrollment-preview",{address},epoch);
      if(!visible())return;
      if(data?.state!=="candidate"||data.address!==address||data.role!=="unassigned"||data.control_enabled!==false||typeof data.proof!=="string")throw Error("Ungültige Auswahl");
      shellyEnrollment={address,proof:data.proof};
      $("shelly-enrollment-info").textContent=candidateText(data)+" · unbekannte Last, geschützt, keine Schaltfreigabe. Auswahl zwei Minuten gültig.";
      $("shelly-enrollment-status").textContent="Namen eingeben und Aufnahme bestätigen.";
      $("shelly-enrollment-panel").hidden=false;
    }catch(_){if(visible())$("shelly-enrollment-status").textContent="Nur ein neues, bestätigtes lokales Gerät kann aufgenommen werden.";}
  })();
  shellyDiscoveryRequest=task;return task.finally(()=>{if(shellyDiscoveryRequest===task)shellyDiscoveryRequest=null;});
}
function submitShellyEnrollment(){
  if(!shellyEnrollment||shellyDiscoveryRequest||$("dashboard").hidden||$("workspace-shelly").hidden)return Promise.resolve();
  const label=$("shelly-enrollment-label").value.trim();
  if(!label||label.length>80){$("shelly-enrollment-status").textContent="Bitte gültigen Namen eingeben.";return Promise.resolve();}
  const selection=shellyEnrollment,epoch=sessionEpoch,gen=++shellyDiscoveryGeneration;
  const visible=()=>gen===shellyDiscoveryGeneration&&epoch===sessionEpoch&&!$("workspace-shelly").hidden&&!$("dashboard").hidden;
  const prior=[shellySettingsRequest,shellyRequest].filter(Boolean);
  $("shelly-enrollment-submit").disabled=true;$("shelly-enrollment-cancel").disabled=true;
  const task=(async()=>{
    await Promise.all(prior.map(p=>p.catch(()=>{})));if(!visible())return false;
    try {
      const d=await enrollmentPost("/api/shelly-enroll",{...selection,label},epoch);
      if(!visible())return false;
      if(d?.state!=="registered"||d.label!==label||d.role!=="unassigned"||d.control_enabled!==false)throw Error("Aufnahme nicht bestätigt");
      clearShellyEnrollment();$("shelly-probe-actions").replaceChildren();$("shelly-discovery-list").replaceChildren();
      $("shelly-enrollment-status").textContent="Geschützt in JoHome aufgenommen. Gerät selbst unverändert.";return true;
    }catch(_){if(visible()){clearShellyEnrollment();$("shelly-enrollment-status").textContent="Aufnahme nicht bestätigt. Bitte erneut prüfen.";}return false;}
  })();
  shellyDiscoveryRequest=task;
  return task.finally(()=>{if(shellyDiscoveryRequest===task)shellyDiscoveryRequest=null;$("shelly-enrollment-cancel").disabled=false;}).then(ok=>{if(ok&&visible())return refreshShellyDevices();});
}
function paintShellyDiscovery(d){
  const box=$("shelly-discovery-list");box.replaceChildren();
  if(!Array.isArray(d?.known)||!Array.isArray(d?.candidates)||d.control_enabled!==false){$("shelly-discovery-status").textContent="Gerätesuche nicht verfügbar.";return;}
  $("shelly-discovery-status").textContent=(d.state==="ok"?"Suche beendet":d.state==="partial"?"Suche nur teilweise möglich":"mDNS derzeit nicht verfügbar")+` · ${number(d.candidate_count)} weitere Adressen${d.candidate_limit_reached?" (begrenzte Anzeige)":""}. Keine Zuordnung geändert.`;
  for(const row of d.known)box.append(detail(row.label,row.advertised===true?"Angekündigt":row.advertised===false?"Nicht angekündigt (nicht gleich offline)":"Ankündigung unbekannt"));
  for(const row of d.candidates){const item=detail("Gerätekandidat",candidateText(row));candidateAction(row,item);box.append(item);}
}
function shellyDiscoveryAction(path,probe){
  if($("dashboard").hidden||$("workspace-shelly").hidden||shellyDiscoveryRequest)return Promise.resolve();
  clearShellyEnrollment();$("shelly-enrollment-status").textContent="";$("shelly-probe-actions").replaceChildren();
  const gen=++shellyDiscoveryGeneration,epoch=sessionEpoch,priorSettings=shellySettingsRequest,inventory=shellyRequest;
  const target=$(probe?"shelly-probe-result":"shelly-discovery-status");target.textContent=probe?"Lokale Identität wird geprüft …":"Lokale Shelly-Ankündigungen werden gesucht …";
  if(!probe)$("shelly-discovery-list").replaceChildren();
  $("shelly-discovery-button").disabled=true;$("shelly-probe-button").disabled=true;
  const visible=()=>gen===shellyDiscoveryGeneration&&epoch===sessionEpoch&&!$("workspace-shelly").hidden&&!$("dashboard").hidden;
  const task=(async()=>{
    await Promise.all([priorSettings,inventory].filter(Boolean).map(p=>p.catch(()=>{})));
    if(!visible())return;
    try{const d=await get(path);if(visible()){if(probe){target.textContent=d?.control_enabled===false?candidateText(d):"Identität nicht bestätigt.";if(d?.control_enabled===false)candidateAction(d,$("shelly-probe-actions"));}else paintShellyDiscovery(d);}}
    catch(_){if(visible())target.textContent=probe?"Adresse nicht bestätigt (nur konfiguriertes lokales Netz).":"Gerätesuche derzeit nicht verfügbar.";}
  })();
  shellyDiscoveryRequest=task;return task.finally(()=>{if(shellyDiscoveryRequest===task){shellyDiscoveryRequest=null;$("shelly-discovery-button").disabled=false;$("shelly-probe-button").disabled=false;}});
}
function runShellyDiscovery(){return shellyDiscoveryAction("/api/shelly-discovery",false);}
function runShellyProbe(){
  const addr=$("shelly-probe-address").value.trim();
  if(!/^\d{1,3}(?:\.\d{1,3}){3}$/.test(addr)){$("shelly-probe-result").textContent="Bitte eine lokale IPv4-Adresse eingeben, keine URL.";return Promise.resolve();}
  return shellyDiscoveryAction(`/api/shelly-device-probe?address=${encodeURIComponent(addr)}`,true);
}
function paintShellySensors(d) {
  const box=$("shelly-sensor-list");box.replaceChildren();
  if(d?.source!=="shelly_local_ble_relay" || !["ok","partial","gateways_unavailable"].includes(d.state) || !Array.isArray(d.readings)) {
    $("shelly-sensor-status").textContent="Lokale BLU-Sensoren nicht verfügbar. Kein Cloud-Ersatz.";return;
  }
  $("shelly-sensor-status").textContent=`${number(d.readings.filter(s=>s.online===true&&s.status_recent===true).length)} von ${number(d.readings.length)} Sensoren mit aktuellem Gateway-Empfang · physische Messzeit unbekannt`;
  paintClimateReadings(box,d.readings,true);
}
function refreshShellyDevices() {
  if($("dashboard").hidden||$("workspace-shelly").hidden) return Promise.resolve();
  if(shellyRequest) return shellyRequest;
  clearShellySettings();
  const epoch=sessionEpoch;
  $("shelly-device-refresh").disabled=true;
  $("shelly-device-list").replaceChildren();$("shelly-device-status").textContent="Lokale Geräte werden abgefragt …";
  $("shelly-sensor-list").replaceChildren();$("shelly-sensor-status").textContent="Lokale BLU-Sensoren werden geladen …";
  const visible=()=>epoch===sessionEpoch&&!$("workspace-shelly").hidden&&!$("dashboard").hidden;
  const beforeSettings=shellySettingsRequest,beforeDiscovery=shellyDiscoveryRequest;
  const task=(async()=>{await Promise.all([beforeSettings,beforeDiscovery].filter(Boolean).map(p=>p.catch(()=>{})));if(!visible())return;await Promise.all([["/api/shelly-devices",paintShellyDevices],["/api/shelly-sensors",paintShellySensors]].map(async([path,paint])=>{
    try {const d=await get(path);if(visible())paint(d);}
    catch(_) {if(visible())paint({});}
  }));})().finally(()=>{if(shellyRequest===task){shellyRequest=null;$("shelly-device-refresh").disabled=false;}});
  shellyRequest=task;return task;
}
const VIEW_ROUTES=["/api/overview","/api/solar","/api/heating","/api/climate","/api/system","/api/recovery","/api/pc-power","/api/heating-control","/api/jodata","/api/shelly-devices"];
function clearFeed(path) {
  switch(path) {
    case "/api/overview": paintOverview({}); $("updated").textContent="Energiedaten nicht verfügbar"; break;
    case "/api/solar": paintSolar({}); break;
    case "/api/heating": paintHeating({}); break;
    case "/api/climate": paintClimate({}); $("climate-status").textContent="Raumklima-Daten derzeit nicht erreichbar."; break;
    case "/api/system": $("system-status").replaceChildren(); $("system-alerts").textContent="Systemdaten nicht verfügbar"; break;
    case "/api/recovery": paintRecovery({}); $("recovery-reason").textContent="Datenquelle nicht eingerichtet oder nicht erreichbar."; break;
    case "/api/pc-power": paintShelly({}); $("shelly-note").textContent="Messdaten nicht verfügbar"; break;
    case "/api/heating-control":
      heatingRegisters=[];
      $("heat-registers").replaceChildren(); $("heat-current").replaceChildren(); $("heat-rooms").replaceChildren();
      $("heat-curve-title").textContent="Heizungsdaten momentan nicht verfügbar";
      $("heat-curve-reason").textContent="Keine Kurvenempfehlung bei Datenfehler.";
      $("heat-register-count").textContent="Keine verlässliche Registerliste.";
      $("heat-source").textContent="Datenquelle nicht verfügbar"; $("heat-room-note").textContent="";
      break;
    case "/api/jodata": clearData(); break;
    case "/api/shelly-devices": paintShellyDevices({}); paintShellySensors({}); break;
  }
}
async function refresh() {
  if($("dashboard").hidden || document.hidden || !$("workspace-shelly").hidden) return;
  if(updating) { refreshPending = true; return; }
  refreshPending = false;
  updating = true; $("refresh").disabled = true;
  const epoch=sessionEpoch;
  window.temperatureHistory?.refresh();
  const feeds = !$("workspace-data").hidden ? [["/api/jodata",paintData]] : [
    ["/api/overview",paintOverview],
    ["/api/solar",paintSolar],
    ["/api/heating",paintHeating],
    ["/api/climate",paintClimate],
    ["/api/system",paintSystem],
    ["/api/recovery",paintRecovery],
    ["/api/pc-power",paintShelly],
    ...(!$("workspace-heating").hidden ? [["/api/heating-control",paintHeatingControl]] : []),
  ];
  let errors = 0;
  await Promise.all(feeds.map(async ([path,render]) => {
    try { const data=await get(path); if(epoch===sessionEpoch&&!$("dashboard").hidden) render(data); } catch(err) {
      if(epoch!==sessionEpoch) return;
      clearFeed(path);
      errors++;
    }
  }));
  if(epoch===sessionEpoch && !$("dashboard").hidden) statusLabel(errors ? "Daten teilweise nicht verfügbar" : "Verbunden",!errors);
  $("refresh").disabled = false; updating = false;
  if(refreshPending) { refreshPending = false; await refresh(); }
}
async function main() {
  window.temperatureHistory?.setup();
  $("tab-house").addEventListener("click",()=>selectWorkspace("house"));
  $("tab-heating").addEventListener("click",()=>selectWorkspace("heating"));
  $("tab-data").addEventListener("click",()=>selectWorkspace("data"));
  $("tab-shelly").addEventListener("click",()=>selectWorkspace("shelly"));
  $("shelly-device-refresh").addEventListener("click",refreshShellyDevices);
  $("shelly-discovery-button").addEventListener("click",runShellyDiscovery);
  $("shelly-probe-button").addEventListener("click",runShellyProbe);
  $("shelly-enrollment-submit").addEventListener("click",submitShellyEnrollment);
  $("shelly-enrollment-cancel").addEventListener("click",()=>{shellyDiscoveryGeneration++;clearShellyEnrollment();$("shelly-enrollment-status").textContent="Aufnahme abgebrochen.";});
  $("heat-search").addEventListener("input",paintHeatingRegisters);
  $("heat-device").addEventListener("change",paintHeatingRegisters);
  $("refresh").addEventListener("click",() => {
    if(!$("workspace-shelly").hidden){refreshShellyDevices();return;}
    window.temperatureHistory?.refresh(true);
    refresh();
  });
  $("login-form").addEventListener("submit",async e => {
    e.preventDefault();
    $("login-error").textContent = "";
    try {
      const res = await fetch("/api/login",{
        method:"POST",headers:{"Content-Type":"application/json"},
        credentials:"same-origin",cache:"no-store",
        body:JSON.stringify({password:$("password").value})
      });
      if(!res.ok) throw Error(res.status===429?"Zu viele Versuche. Später erneut.":"Anmeldung fehlgeschlagen");
      $("password").value = "";
      showDashboard(); await refresh();
    } catch(err) { $("login-error").textContent = err.message; }
  });
  $("logout").addEventListener("click",async() => {
    try {
      const response=await fetch("/api/logout",{method:"POST",credentials:"same-origin"});
      if(!response.ok) throw Error("Abmelden fehlgeschlagen");
      showLogin();
    } catch(_) {
      showLogin(); $("login-error").textContent="Abmeldung am Server nicht bestätigt. Bitte bei erreichbarem Server erneut abmelden oder die Website-Daten löschen.";
    }
  });
  $("install").addEventListener("click",async() => {
    if(installing) { await installing.prompt(); installing = null; $("install").hidden = true; }
  });
  window.addEventListener("beforeinstallprompt",e => {
    e.preventDefault(); installing = e; $("install").hidden = false;
  });
  if("serviceWorker" in navigator && window.isSecureContext) {
    navigator.serviceWorker.register("/sw.js").catch(()=>{});
  }
  try {
    const res = await fetch("/api/me",{cache:"no-store"});
    if((await res.json()).authenticated) { showDashboard();await refresh(); }
    else showLogin();
  } catch(_) { showLogin();statusLabel("Server nicht erreichbar",false); }
  setInterval(refresh,30000);
  document.addEventListener("visibilitychange",()=> { if(!document.hidden) refresh(); });
}
main();
