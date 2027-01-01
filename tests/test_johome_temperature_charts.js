"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const context = vm.createContext({window:{}});
const source = fs.readFileSync(__dirname + "/../JoHome/temperature-charts.js", "utf8");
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
const precise=vm.runInContext(`(() => {
  const points=[[100100.8,21],[100101,null],[100160.8,22],[100160.9,23]];
  const back=adjacentHistoryPoint([{points}],100160.8,-1);
  const next=adjacentHistoryPoint([{points}],100160.8,1);
  return [back,nearestHistoryPoint(points,back,45),next];
})()`,context);
assert.equal(JSON.stringify(precise),JSON.stringify([100100.8,[100100.8,21],100160.9]));
const coincident=vm.runInContext(`(() => {
  const points=[[100000,40],[100010,null],[100010,42],[100020,null],[100030,43]];
  return [nearestHistoryPoint(points,100010,45),
    nearestHistoryPoint(points,100009.9,45),nearestHistoryPoint(points,100011,45),
    nearestHistoryPoint(points,100020,45)];
})()`,context);
assert.equal(JSON.stringify(coincident),JSON.stringify([[100010,42],[100010,42],[100010,42],null]));
const out = vm.runInContext(`(() => {
  const keys=HISTORY_GROUPS.flatMap(g=>g.curves.map(c=>c[0]));
  const good={range:"6h",start:1767225600,end:1767247200,unit:"°C",
    rooms_time_basis:"cloud_poll",rooms_physical_sensor_at:null,
    lg_time_basis:"passive_register_observation",
    series:Object.fromEntries(keys.map(k=>[k,[]]))};
  good.series.flow_c=[[good.start,40],[good.start+30,null],[good.start+100,42]];
  const valid=validateHistory(good);
  const local=validateHistory({...good,rooms_time_basis:"local_gateway_receipt"});
  if(local.rooms_time_basis!=="local_gateway_receipt") throw Error("local source rejected");
  const variants=[
    {...good,start:good.end}, {...good,rooms_time_basis:"invented"},
    {...good,series:{...good.series,flow_c:[[good.start,1000]]}},
    {...good,series:{...good.series,flow_c:[[good.end,42],[good.start,40]]}},
    {...good,series:{...good.series,flow_c:[[good.start-1,40]]}},
    {...good,series:{...good.series,flow_c:[[good.start,"40"]]}},
    {...good,series:{...good.series,unexpected:[]}},
    {...good,series:{...good.series,flow_c:Array(12001).fill([good.start,40])}},
  ];
  return [valid===good,...variants.map(v=>{try { validateHistory(v); return false; }
    catch (_) {return true;}})];
})()`, context);
assert.equal(JSON.stringify(out), JSON.stringify(Array(9).fill(true)));
console.log("Temperature charts preserve gaps, navigate measurements and reject invalid history.");


// Minimal DOM doubles exercise the real file-load, legend, selection and clear
// callbacks offline. This is not a browser/layout test.
const markup = fs.readFileSync(__dirname + "/../JoHome/temperature-charts.html","utf8");
const nodes = new Map();
class Element {
  constructor(tag) { this.tagName=tag; this.children=[]; this.attrs={}; this.checked=false;
    this.disabled=false; this.listeners={}; this.value=""; this.textContent=""; }
  set id(value) { nodes.set(value,this); }
  setAttribute(name,value) { this.attrs[name]=String(value); }
  removeAttribute(name) { delete this.attrs[name]; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children=items; }
  addEventListener(name,fn) { this.listeners[name]=fn; }
}
for (const match of markup.matchAll(/id="([^"]+)"/g)) {
  assert(!nodes.has(match[1])); nodes.set(match[1],new Element("static"));
}
context.document={
  createElement:tag=>new Element(tag), createElementNS:(_,tag)=>new Element(tag),
  createTextNode:text=>({textContent:text}), getElementById:id=>nodes.get(id),
};
vm.runInContext("setupTemperatureHistory()",context);
const keys=["wohnzimmer","kinderzimmer","badezimmer","draußen",
            "flow_c","return_c","heating_target_c","outdoor_c"];
const start=1767225600, end=start+21600;
const fixture={range:"6h",start,end,unit:"°C",rooms_time_basis:"cloud_poll",
  rooms_physical_sensor_at:null,lg_time_basis:"passive_register_observation",
  series:Object.fromEntries(keys.map(k=>[k,[]]))};
fixture.series.flow_c=[[start,40],[start+30.8,41],[start+31,null],[start+90.4,42]];
const file={size:4096,text:async()=>JSON.stringify(fixture)};
(async()=>{
  context.localFixture=file;
  await vm.runInContext("loadHistoryFile(localFixture)",context);
  const plot=nodes.get("history-lg-plot");
  assert(!("hidden" in plot.attrs));
  const paths=()=>plot.children.filter(c=>c.tagName==="path");
  assert.equal(paths().length,4);
  assert.equal(paths()[0].attrs.d.match(/M/g).length,2);
  const slider=nodes.get("history-lg-time");
  const latest=Number(slider.value);
  nodes.get("history-lg-earlier").onclick();
  assert.equal(latest,start+90.4);
  assert.equal(Number(slider.value),start+30.8);
  assert(nodes.get("history-lg-values").children[1].textContent.includes("41"));
  const legend=nodes.get("history-lg-curve-0");
  legend.checked=false; legend.listeners.change();
  assert("hidden" in plot.attrs);
  legend.checked=true; legend.listeners.change();
  assert(!("hidden" in plot.attrs));
  const pending=new Promise(resolve=>{context.finishFile=resolve;});
  context.localFixture={size:1024,text:()=>pending};
  const loading=vm.runInContext("loadHistoryFile(localFixture)",context);
  nodes.get("temperature-history-clear").listeners.click();
  context.finishFile(JSON.stringify(fixture));
  await loading;
  assert("hidden" in plot.attrs);
  context.localFixture=file;
  await vm.runInContext("loadHistoryFile(localFixture)",context);
  context.localFixture={size:10,text:async()=>"{}"};
  await vm.runInContext("loadHistoryFile(localFixture)",context);
  assert("hidden" in plot.attrs);
  assert(nodes.get("temperature-history-status").textContent.includes("nicht auswertbar"));
  console.log("File load, gap rendering, point navigation, legend, stale-load cancellation and clear callbacks passed.");
})().catch(error=>{console.error(error);process.exitCode=1;});
