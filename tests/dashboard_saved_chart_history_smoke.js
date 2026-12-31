"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const html = fs.readFileSync(path.join(__dirname, "../core/monitoring/dashboard.html"), "utf8");
const start = html.indexOf("const savedChartHistory=");
const end = html.indexOf("function chartHistoryOffsetMax(", start);
assert.ok(start >= 0 && end > start);
const api = new Function(html.slice(start, end) + ";return {savedChartHistory,chartSourceRows};")();
const identity = { exchange: "DELTA", instrument_id: "BTCUSD", timeframe: "1m" };
api.savedChartHistory.set("BTCUSD", { ...identity, rows: [
  { ...identity, timestamp: 60, close: 10 }, { ...identity, timestamp: 120, close: 11 }
] });
const live = [{ ...identity, timestamp: 120, close: 12 }, { ...identity, timestamp: 180, close: 13 }];
assert.deepEqual(api.chartSourceRows("BTCUSD", live).map(r => r.close), [10, 12, 13]);
const other = [{ ...identity, instrument_id: "OTHER", timestamp: 180, close: 99 }];
assert.deepEqual(api.chartSourceRows("BTCUSD", other), other, "changed identity cannot mix histories");
assert.deepEqual(api.chartSourceRows("ETHUSD", []), []);
assert.ok(html.includes('appRequest("/market-data/chart-history/"+encodeURIComponent(symbol))'));
assert.ok(html.includes('renderSavedChartHistoryControl(controls,panSel)'));
console.log("dashboard saved chart history smoke passed");
