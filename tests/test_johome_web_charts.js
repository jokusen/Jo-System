// SPDX-License-Identifier: EUPL-1.2
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const context = vm.createContext({window:{}});
const source = fs.readFileSync(__dirname + "/../JoHome/web/static/temperature-charts.js", "utf8");
vm.runInContext(source, context);
const path = points => vm.runInContext(
  `historyLine(${JSON.stringify(points)}, 90, x=>x, y=>y)`, context);
assert.equal(path([[100,20],[160,21],[220,null],[280,22],[340,23]]),
  "M100 20L100.01 20L160 21M280 22L280.01 22L340 23");
assert.equal(path([[100,20],[160,21],[400,22]]),
  "M100 20L100.01 20L160 21M400 22L400.01 22");
assert.equal(path([]), "");
const steps = vm.runInContext(`[
  adjacentHistoryPoint([{points:[[100,20],[160,21],[220,null],[280,22]]}], 190, -1),
  adjacentHistoryPoint([{points:[[100,20],[160,21],[220,null],[280,22]]}], 190, 1),
  adjacentHistoryPoint([{points:[[100,20],[160,21]]}], 100, -1),
  adjacentHistoryPoint([{points:[[100,20],[160,21]]}], 160, 1)
]`, context);
assert.equal(JSON.stringify(steps), JSON.stringify([160,280,null,null]));
console.log("Temperature charts preserve gaps and permit precise measurement navigation.");

const precise=vm.runInContext(`(() => {
  const points=[[100100.8,21],[100101,null],[100160.8,22],[100160.9,23]];
  return [adjacentHistoryPoint([{points}],100160.8,-1),
          adjacentHistoryPoint([{points}],100160.8,1)];
})()`,context);
assert.equal(JSON.stringify(precise),JSON.stringify([100100.8,100160.9]));
const coincident=vm.runInContext(`(() => {
  const points=[[100000,40],[100010,null],[100010,42],[100020,null],[100030,43]];
  return [nearestHistoryPoint(points,100010,45),
          nearestHistoryPoint(points,100009.9,45),
          nearestHistoryPoint(points,100011,45),
          nearestHistoryPoint(points,100020,45)];
})()`,context);
assert.equal(JSON.stringify(coincident),JSON.stringify([[100010,42],[100010,42],[100010,42],null]));

const markup=fs.readFileSync(__dirname+"/../JoHome/web/static/index.html","utf8");
const nodes=new Map();
class Element {
  constructor(tag) { this.tagName=tag;this.children=[];this.attrs={};this.checked=false;
    this.disabled=false;this.hidden=false;this.listeners={};this.value="";this.textContent=""; }
  set id(value) {nodes.set(value,this);}
  setAttribute(name,value) {this.attrs[name]=String(value);}
  removeAttribute(name) {delete this.attrs[name];}
  append(...items) {this.children.push(...items);}
  replaceChildren(...items) {this.children=items;}
  addEventListener(name,fn) {this.listeners[name]=fn;}
}
for (const match of markup.matchAll(/id="([^"]+)"/g)) nodes.set(match[1],new Element("static"));
context.document={hidden:false,querySelectorAll:()=>[],
  createElement:tag=>new Element(tag),createElementNS:(_,tag)=>new Element(tag),
  createTextNode:text=>({textContent:text}),getElementById:id=>nodes.get(id)};
context.$=id=>nodes.get(id);
context.number=(value,digits=0)=>Number(value).toFixed(digits);
vm.runInContext("setupTemperatureHistory()",context);
const keys=["wohnzimmer","kinderzimmer","badezimmer","draußen","flow_c","return_c","heating_target_c","outdoor_c"];
const start=1767225600,end=start+21600,fixture={range:"6h",start,end,unit:"°C",
  rooms_time_basis:"cloud_poll",rooms_physical_sensor_at:null,lg_time_basis:"passive_register_observation",
  series:Object.fromEntries(keys.map(k=>[k,[]]))};
fixture.series.flow_c=[[start+30.8,41],[start+31,null],[start+90.4,42],[start+90.9,43]];
nodes.get("temperature-history-range").value="6h";
context.get=async()=>fixture;
(async()=>{
  await vm.runInContext("refreshTemperatureHistory(true)",context);
  const plot=nodes.get("history-lg-plot"),slider=nodes.get("history-lg-time");
  assert(!("hidden" in plot.attrs));
  assert.equal(Number(slider.value),start+90.9);
  nodes.get("history-lg-earlier").onclick();
  assert.equal(Number(slider.value),start+90.4);
  assert(nodes.get("history-lg-values").children[1].textContent.includes("42.0"));
  nodes.get("history-lg-earlier").onclick();
  assert.equal(Number(slider.value),start+30.8);
  assert(nodes.get("history-lg-values").children[1].textContent.includes("41.0"));
  context.get=async()=>({...fixture,rooms_time_basis:"local_gateway_receipt"});
  await vm.runInContext("refreshTemperatureHistory(true)",context);
  assert(!("hidden" in plot.attrs));
  assert(nodes.get("temperature-history-status").textContent.includes("Gateway"));
  const source=nodes.get("temperature-history-source");
  assert(source);
  source.value="local";
  context.get=async url=>{assert.equal(url,"/api/temperature-history?range=6h&source=local");return {...fixture,rooms_time_basis:"local_gateway_receipt"};};
  await vm.runInContext("refreshTemperatureHistory(true)",context);
  assert(!("hidden" in plot.attrs));
  context.get=async()=>fixture; // a cloud reply must never appear under local selection
  await vm.runInContext("refreshTemperatureHistory(true)",context);
  assert("hidden" in plot.attrs);
  source.value="cloud";
  context.get=async url=>{assert.equal(url,"/api/temperature-history?range=6h&source=cloud");return fixture;};
  await vm.runInContext("refreshTemperatureHistory(true)",context);
  assert(!("hidden" in plot.attrs));
  let resolveCloud;
  context.get=()=>new Promise(resolve=>{resolveCloud=resolve;});
  const stale=vm.runInContext("refreshTemperatureHistory(true)",context);
  source.value="local";
  context.get=async()=>({...fixture,rooms_time_basis:"local_gateway_receipt"});
  await vm.runInContext("refreshTemperatureHistory(true)",context);
  resolveCloud(fixture);await stale;
  assert(nodes.get("temperature-history-status").textContent.includes("Gateway"));
  source.value="configured";
  // A malformed or mismatched response must clear the chart rather than crash
  // outside the request handler or keep previous values as current.
  for(const response of [{range:"6h"},{...fixture,range:"24h"},
                        {...fixture,series:{...fixture.series,flow_c:[[start+1,999]]}},
                        {...fixture,series:{...fixture.series,flow_c:[[start+2,40],[start+1,42]]}}]) {
    context.get=async()=>response;
    await vm.runInContext("refreshTemperatureHistory(true)",context);
    assert("hidden" in plot.attrs);
    assert(nodes.get("temperature-history-status").textContent.includes("nicht erreichbar"));
  }
  assert.match(markup,/id="history-lg-time" step="any"/);
  assert.match(markup,/id="history-rooms-time" step="any"/);
  console.log("Web chart: exact time, coincident gaps, valid responses and rollback to unknown.");
})().catch(err=>{console.error(err);process.exitCode=1;});
