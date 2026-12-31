"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const script = fs.readFileSync(path.join(__dirname, "../web/development.js"), "utf8");

async function runCase({withClipboard, rejectClipboard, execCopy, missingElements}) {
  let onClick = null, selected = false, focused = false, copied = null, execCalls = 0;
  const status = {textContent: "initial"};
  const button = {
    hidden: true,
    addEventListener: (event, callback) => {
      assert.equal(event, "click");
      onClick = callback;
    }
  };
  const field = {
    value: "Aufgabe: UI-Fix\nGitHub PR #48",
    focus: () => {focused = true;},
    select: () => {selected = true;}
  };
  const elements = {
    "copy-work-prompt": button,
    "work-prompt": field,
    "copy-work-status": status
  };
  const document = {
    getElementById: (id) => missingElements ? null : elements[id],
    execCommand: (command) => {assert.equal(command, "copy"); execCalls++; return execCopy;}
  };
  const navigator = withClipboard ? {
    clipboard: {writeText: async (value) => {
      copied = value;
      if (rejectClipboard) throw Error("permission");
    }}
  } : {};
  vm.runInNewContext(script, {document, navigator, window: {isSecureContext:true}});
  if (missingElements) {
    assert.equal(button.hidden, true);
    assert.equal(onClick, null);
    return;
  }
  assert.equal(button.hidden, false);
  assert.equal(typeof onClick, "function");
  await onClick();
  if (withClipboard && !rejectClipboard) {
    assert.equal(copied, field.value);
    assert.equal(status.textContent, "Auftrag kopiert.");
    assert.equal(execCalls, 0);
    assert.equal(selected, false);
  } else if (execCopy) {
    assert.equal(focused, true);
    assert.equal(selected, true);
    assert.equal(status.textContent, "Auftrag kopiert.");
    assert.equal(execCalls, 1);
  } else {
    assert.equal(focused, true);
    assert.equal(selected, true);
    assert.match(status.textContent, /Kopieren blockiert/);
    assert.equal(execCalls, 1);
  }
}

(async () => {
  await runCase({withClipboard:true});
  await runCase({withClipboard:false,execCopy:true});
  await runCase({withClipboard:true,rejectClipboard:true,execCopy:false});
  await runCase({missingElements:true});
  process.stdout.write("Work handoff copy JS: 4/4 PASS\n");
})().catch((err) => {console.error(err); process.exitCode=1;});
