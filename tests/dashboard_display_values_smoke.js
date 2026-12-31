"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const html = fs.readFileSync(path.join(__dirname, "../core/monitoring/dashboard.html"), "utf8");
function source(name) {
  const start = html.indexOf("function " + name + "(");
  assert.ok(start >= 0, name + " exists");
  return html.slice(start, html.indexOf("\n", start));
}
const { num, toMs, fmtUtc, tradePnl } = new Function(
  [ "num", "toMs", "fmtUtc", "tradePnl" ].map(source).join("\n") +
    "; return { num, toMs, fmtUtc, tradePnl };",
)();
for (const missing of [null, undefined, "", "  ", false, [], {}, NaN, Infinity]) {
  assert.equal(num(missing), null, "missing values remain unavailable");
}
assert.equal(num(0), 0);
assert.equal(num("-2.5"), -2.5);
assert.equal(tradePnl({ pnl: null }), null, "unknown P&L does not become zero");
assert.equal(tradePnl({ pnl: 0 }), 0, "a recorded zero remains zero");
assert.equal(toMs(1700000000), 1700000000000);
assert.equal(fmtUtc("2023-11-14T22:13:20Z"), "2023-11-14 22:13:20");
for (const invalid of [null, "", " ", false, Infinity, 1e100, "not a date"]) {
  assert.equal(fmtUtc(invalid), "—", "invalid timestamps render as unavailable");
}
console.log("dashboard display values smoke passed");
