"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const html = fs.readFileSync(path.join(__dirname, "../core/monitoring/dashboard.html"), "utf8");
const start = html.indexOf("function curveValues(");
const end = html.indexOf("\nfunction ", html.indexOf("function drawdownCurve(", start) + 1);
assert.ok(start >= 0 && end > start);

class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.attributes = {}; this.textContent = ""; }
  appendChild(child) { this.children.push(child); return child; }
  setAttribute(key, value) { this.attributes[key] = value; }
}
const document = {
  createElement: tag => new Element(tag),
  createElementNS: (_ns, tag) => new Element(tag),
};
const { curveValues, performanceCurve, drawdownCurve } = new Function(
  "document", html.slice(start, end) + "; return { curveValues, performanceCurve, drawdownCurve };",
)(document);
const report = points => ({ aggregate: { equity_curve: points } });
assert.deepEqual(curveValues(report([[1, 0], [2, -3], { equity: 4 }])), [0, -3, 4]);
for (const invalid of [null, "", undefined, NaN, Infinity, "12"]) {
  assert.deepEqual(curveValues(report([[1, 10], [2, invalid], [3, 12]])), [],
    "an incomplete series must not produce a misleading equity or drawdown path");
}
assert.equal(performanceCurve(report([[1, 10]]), true).children[0].textContent,
  "Diagnostic replay equity");
assert.equal(drawdownCurve(report([[1, 10]]), true).children[0].textContent,
  "Diagnostic replay drawdown");
assert.match(performanceCurve(report([[1, 10]])).children[0].textContent, /canonical/);
console.log("dashboard equity series smoke passed");
