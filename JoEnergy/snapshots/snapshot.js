// SPDX-License-Identifier: EUPL-1.2
"use strict";
// Only local file data selected by the operator. No network or browser storage.
const JoSnapshot = (() => {
  const object = v => v !== null && typeof v === "object" && !Array.isArray(v);
  const number = v => typeof v === "number" && Number.isFinite(v);
  const date = v => typeof v === "string" && /(?:Z|[+-]\d\d:\d\d)$/.test(v) && Number.isFinite(Date.parse(v)) ? new Date(v) : null;
  const rows = (v, max=5000) => {
    if (!Array.isArray(v) || v.length > max || !v.every(object)) throw new Error("Ungültige Datensätze.");
    return v;
  };
  function parse(text, schema) {
    const data = JSON.parse(text);
    if (!object(data) || data.schema !== schema || !date(data.as_of)) throw new Error("Unbekanntes Format oder fehlende Zeitangabe.");
    return data;
  }
  async function read(file, schema) {
    if (!file || file.size > 2 * 1024 * 1024) throw new Error("Bitte eine JSON-Kopie bis 2 MiB auswählen.");
    return parse(await file.text(), schema);
  }
  function ordered(items, time) {
    let last = -Infinity;
    for (const item of items) {
      const t = time(item);
      if (!number(t) || t <= last) throw new Error("Messzeitpunkte fehlen oder sind nicht streng chronologisch.");
      last = t;
    }
  }
  return Object.freeze({object,number,date,rows,parse,read,ordered});
})();
