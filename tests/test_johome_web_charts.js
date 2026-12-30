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
