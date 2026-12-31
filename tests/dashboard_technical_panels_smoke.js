"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const html = fs.readFileSync(path.join(__dirname, "../core/monitoring/dashboard.html"), "utf8");
const start = html.indexOf("function qeTechnicalPanel(");
const end = html.indexOf("\nfunction ", start + 1);
assert.ok(start >= 0 && end > start);
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.attributes = {}; this.textContent = ""; }
  appendChild(child) { this.children.push(child); return child; }
  append(...children) { this.children.push(...children); }
  setAttribute(key, value) { this.attributes[key] = String(value); }
}
const document = {
  createElement: tag => new Element(tag),
  createElementNS: (_namespace, tag) => new Element(tag),
};
const panel = new Function("document", html.slice(start, end) + "; return qeTechnicalPanel;")(document);
const descendants = node => [node, ...node.children.flatMap(descendants)];
const missing = panel("ADX", [{ adx: null }], [["ADX", "adx", "purple"]], false, [0, 100]);
assert.ok(descendants(missing).some(node => node.textContent.includes("Unavailable")));
const rendered = panel("MACD", [
  { macd: null }, { macd: 1 }, { macd: 2 }, { macd: null }, { macd: -1 },
], [["MACD", "macd", "blue"]], true);
assert.equal(descendants(rendered).filter(node => node.tag === "polyline").length, 1,
  "missing observations split plotted segments");
assert.equal(descendants(rendered).filter(node => node.tag === "circle").length, 1,
  "an isolated observation remains visible");
assert.ok(descendants(rendered).some(node => node.attributes["aria-label"] === "MACD from processed closed candles"));
assert.ok(html.includes('technicalRows.some(r=>Number.isFinite(r.vwap))'),
  "UTC-day VWAP requires actual computed values");
console.log("dashboard technical panels smoke passed");
