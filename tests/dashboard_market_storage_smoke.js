"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const html = fs.readFileSync(path.join(__dirname, "..", "core", "monitoring", "dashboard.html"), "utf8");
for (const match of html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)) {
  if (match[1].trim()) new Function(match[1]);
}
assert.match(html, /tableCard\("Persisted market-data journals",marketDataStorageRows\(\)/,
  "Market Data shows transport journal metadata");
assert.match(html, /Journal metadata is read-only and does not scan record contents/,
  "the UI limits what journal counters claim");

const start = html.indexOf("function marketDataStorageRows(){");
const end = html.indexOf("\nfunction renderMarket(){", start);
assert.ok(start >= 0 && end > start, "journal summary helper exists");
const rowsFor = new Function("payload", "safeObject",
  html.slice(start, end) + "; return marketDataStorageRows();");
const available = rowsFor(() => ({ transport: {
  storage: {
    state: "AVAILABLE",
    raw_rest_candles: { state: "PRESENT", file_present: true, record_count: 2, size_bytes: 128 },
    normalized_events: { state: "PRESENT", file_present: true, record_count: 2, size_bytes: 512 },
  },
} }), value => value && typeof value === "object" ? value : {});
assert.deepEqual(available.map(row => row.store), [
  "Raw provider candle rows", "Normalized market events",
]);
assert.equal(available[0].record_count, 2);
assert.equal(available[1].size_bytes, 512);
const unavailable = rowsFor(() => ({ transport: { storage: { state: "NOT_CONFIGURED" } } }),
  value => value && typeof value === "object" ? value : {});
assert.equal(unavailable[0].state, "NOT_CONFIGURED");

console.log("dashboard market-data storage smoke passed");
