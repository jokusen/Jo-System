// SPDX-License-Identifier: EUPL-1.2
"use strict";

const HISTORY_GROUPS = [
  {id:"rooms", gap:450, curves:[
    ["wohnzimmer","Wohnzimmer"], ["kinderzimmer","Kinderzimmer"],
    ["badezimmer","Badezimmer"], ["draußen","Shelly-Außenfühler"],
  ]},
  {id:"lg", gap:90, curves:[
    ["flow_c","Vorlauf"], ["return_c","Rücklauf"],
    ["heating_target_c","Heizkreis-Soll"], ["outdoor_c","LG-Außenfühler"],
  ]},
];
const historyTime = new Intl.DateTimeFormat("de-DE", {
  day:"2-digit", month:"2-digit", hour:"2-digit", minute:"2-digit", second:"2-digit",
});
const historyAxisTime = new Intl.DateTimeFormat("de-DE", {
  day:"2-digit", month:"2-digit", hour:"2-digit", minute:"2-digit",
});
let historyData = null;
let historyRequest = 0;
let historyLoadedAt = 0;
const historySelections = new Map();

function historySvg(tag, attrs, label) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attrs)) element.setAttribute(name, value);
  if (label !== undefined) element.textContent = label;
  return element;
}

function historyLine(points, gap, x, y) {
  let path = "";
  let last = null;
  for (const [stamp, value] of points) {
    if (!Number.isFinite(value)) {
      last = null;
      continue;
    }
    const px = x(stamp), py = y(value);
    if (last === null || stamp - last > gap) path += `M${px} ${py}L${px + .01} ${py}`;
    else path += `L${px} ${py}`;
    last = stamp;
  }
  return path;
}

function nearestHistoryPoint(points, stamp, maxDistance) {
  let low = 0, high = points.length;
  while (low < high) {
    const middle = (low + high) >>> 1;
    if (points[middle][0] < stamp) low = middle + 1;
    else high = middle;
  }
  const before = points[low - 1], after = points[low];
  const point = before && (!after || stamp - before[0] <= after[0] - stamp) ? before : after;
  return point && Number.isFinite(point[1]) && Math.abs(point[0] - stamp) <= maxDistance
    ? point : null;
}

function adjacentHistoryPoint(enabled, stamp, direction) {
  let best = null;
  for (const {points} of enabled) {
    for (const [time, value] of points) {
      if (!Number.isFinite(time) || !Number.isFinite(value)) continue;
      const candidate = Math.round(time);
      if (direction < 0 && candidate < stamp && (best === null || candidate > best)) best = candidate;
      if (direction > 0 && candidate > stamp && (best === null || candidate < best)) best = candidate;
    }
  }
  return best;
}

function drawHistory(group) {
  const plot = $("history-" + group.id + "-plot");
  const slider = $("history-" + group.id + "-time");
  const earlier = $("history-" + group.id + "-earlier");
  const later = $("history-" + group.id + "-later");
  const values = $("history-" + group.id + "-values");
  const message = $("history-" + group.id + "-empty");
  plot.replaceChildren();
  values.replaceChildren();
  plot.onpointerdown = null;
  slider.oninput = null;
  slider.disabled = true;
  earlier.onclick = null;
  later.onclick = null;
  earlier.disabled = true;
  later.disabled = true;
  plot.setAttribute("hidden", "");
  if (!historyData) {
    message.textContent = "";
    return;
  }
  const {start, end, series} = historyData;
  const enabled = group.curves.map(([key, label], index) => ({
    label, index, points: series[key] || [],
  })).filter(({index}) => $("history-" + group.id + "-curve-" + index).checked);
  let minimum = Infinity, maximum = -Infinity, latest = start;
  for (const {points} of enabled) {
    for (const [stamp, value] of points) {
      if (!Number.isFinite(value)) continue;
      minimum = Math.min(minimum, value);
      maximum = Math.max(maximum, value);
      latest = Math.max(latest, stamp);
    }
  }
  if (!Number.isFinite(minimum)) {
    message.textContent = enabled.length ? "In diesem Zeitraum sind keine Werte gespeichert."
      : "Wähle mindestens eine Kurve.";
    return;
  }
  message.textContent = "";
  plot.removeAttribute("hidden");
  slider.disabled = false;
  const bottom = 146, top = 17, left = 43, right = 346;
  const step = Math.max(1, Math.ceil((maximum - minimum) / 4));
  const base = Math.floor(minimum / step) * step;
  const topValue = Math.max(base + step * 3, Math.ceil(maximum / step) * step);
  const x = stamp => Number((left + (stamp - start) / (end - start) * (right - left)).toFixed(2));
  const y = value => Number((bottom - (value - base) / (topValue - base) * (bottom - top)).toFixed(2));
  for (let tick = base; tick <= topValue; tick += step) {
    plot.append(historySvg("line",{x1:left,y1:y(tick),x2:right,y2:y(tick),class:"history-grid"}),
      historySvg("text",{x:left-6,y:y(tick)+4,"text-anchor":"end"},number(tick)));
  }
  plot.append(historySvg("text",{x:8,y:12},"°C"));
  for (const [ratio, anchor] of [[0,"start"],[.5,"middle"],[1,"end"]]) {
    const stamp = start + (end - start) * ratio;
    plot.append(historySvg("text",{x:x(stamp),y:167,"text-anchor":anchor},
      historyAxisTime.format(stamp * 1000)));
  }
  for (const {index, points} of enabled) {
    plot.append(historySvg("path",{d:historyLine(points,group.gap,x,y),class:`history-line history-color-${index}`}));
  }
  const marker = historySvg("line",{y1:top,y2:bottom,class:"history-marker"});
  plot.append(marker);
  slider.min = Math.ceil(start);
  slider.max = Math.floor(end);
  slider.value = Math.round(historySelections.get(group.id) ?? latest);
  const inspect = stamp => {
    marker.setAttribute("x1",x(stamp));
    marker.setAttribute("x2",x(stamp));
    const formatted = historyTime.format(stamp * 1000);
    slider.setAttribute("aria-valuetext",formatted);
    earlier.disabled = adjacentHistoryPoint(enabled, stamp, -1) === null;
    later.disabled = adjacentHistoryPoint(enabled, stamp, 1) === null;
    const time = document.createElement("p");
    time.textContent = "Ausgewählte Zeit · " + formatted;
    values.replaceChildren(time);
    for (const {label, index, points} of enabled) {
      const point = nearestHistoryPoint(points,stamp,group.gap / 2);
      const item = document.createElement("p");
      item.className = "history-value history-color-" + index;
      item.textContent = point ? `${label} · ${number(point[1],1)} °C · ${historyTime.format(point[0] * 1000)}`
        : `${label} · kein Wert`;
      values.append(item);
    }
  };
  slider.oninput = () => {
    historySelections.set(group.id, Number(slider.value));
    inspect(Number(slider.value));
  };
  const moveToPoint = direction => {
    const next = adjacentHistoryPoint(enabled, Number(slider.value), direction);
    if (next === null) return;
    slider.value = String(next);
    slider.oninput();
  };
  earlier.onclick = () => moveToPoint(-1);
  later.onclick = () => moveToPoint(1);
  plot.onpointerdown = event => {
    const bounds = plot.getBoundingClientRect();
    const ratio = (360 * (event.clientX - bounds.left) / bounds.width - left) / (right - left);
    slider.value = Math.round(start + (end - start) * Math.max(0,Math.min(1,ratio)));
    slider.oninput();
  };
  inspect(Number(slider.value));
}

function clearTemperatureHistory() {
  historyRequest++;
  historyLoadedAt = 0;
  historyData = null;
  historySelections.clear();
  $("temperature-history-status").textContent = "";
  for (const group of HISTORY_GROUPS) drawHistory(group);
}

async function refreshTemperatureHistory(force = false) {
  if ($("workspace-heating").hidden || $("dashboard").hidden || document.hidden) return;
  if (!force && Date.now() - historyLoadedAt < 60000) return;
  historyLoadedAt = Date.now();
  const request = ++historyRequest;
  const window = $("temperature-history-range").value;
  const status = $("temperature-history-status");
  if (!historyData || historyData.range !== window) {
    historySelections.clear();
    historyData = null;
    for (const group of HISTORY_GROUPS) drawHistory(group);
    status.textContent = "Temperaturverläufe werden geladen …";
  }
  try {
    const data = await get("/api/temperature-history?range=" + window);
    if (request !== historyRequest) return;
    historyData = data;
    status.textContent = "Zeitangaben in Ortszeit dieses Geräts. Fehlende Werte bleiben als Lücken sichtbar.";
  } catch (_) {
    if (request !== historyRequest) return;
    historyData = null;
    status.textContent = "Temperaturarchiv derzeit nicht erreichbar.";
  }
  for (const group of HISTORY_GROUPS) drawHistory(group);
}

function setupTemperatureHistory() {
  const select = $("temperature-history-range");
  const periodButtons = [...document.querySelectorAll("[data-history-range]")];
  periodButtons.forEach(button => button.addEventListener("click", () => {
    const next = button.dataset.historyRange;
    if (!["6h","24h","7d"].includes(next)) return;
    select.value = next;
    periodButtons.forEach(candidate => candidate.setAttribute("aria-pressed",
      String(candidate.dataset.historyRange === next)));
    refreshTemperatureHistory(true);
  }));
  select.addEventListener("change", () => {
    periodButtons.forEach(button => button.setAttribute("aria-pressed",
      String(button.dataset.historyRange === select.value)));
    refreshTemperatureHistory(true);
  });
  for (const group of HISTORY_GROUPS) {
    const legend = $("history-" + group.id + "-legend");
    group.curves.forEach(([,name], index) => {
      const label = document.createElement("label");
      const checkbox = document.createElement("input");
      checkbox.id = "history-" + group.id + "-curve-" + index;
      checkbox.type = "checkbox";
      checkbox.checked = true;
      checkbox.addEventListener("change", () => drawHistory(group));
      label.className = "history-legend-item history-color-" + index;
      label.append(checkbox, document.createTextNode(name));
      legend.append(label);
    });
  }
}

window.temperatureHistory = {
  setup: setupTemperatureHistory,
  clear: clearTemperatureHistory,
  refresh: refreshTemperatureHistory,
};
