"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const html = fs.readFileSync(path.resolve(__dirname, "../core/monitoring/dashboard.html"), "utf8");
const start = html.indexOf("function renderHistoricalArchiveSummaries(artifacts){");
const end = html.indexOf("\nfunction compareDiagnosticMetrics", start);
assert.ok(start >= 0 && end > start, "historical summary renderer exists");

const appended = [];
const workspace = { appendChild(node) { appended.push(node); } };
const document = {
  createElement(tag) {
    return {
      tag, children: [], listeners: {}, textContent: "", disabled: false,
      appendChild(child) { this.children.push(child); },
      append(...children) { this.children.push(...children); },
      addEventListener(name, callback) { this.listeners[name] = callback; },
      replaceChildren(...children) { this.children = children; },
    };
  },
};
const cards = [];
const tableCard = (title, rows, columns) => {
  const card = { title, rows, columns };
  cards.push(card);
  return card;
};
const sectionNote = textContent => ({ textContent });
const render = new Function(
  "workspace", "document", "tableCard", "sectionNote", "safeObject",
  "appRequest", "display",
  html.slice(start, end) + "; return renderHistoricalArchiveSummaries;",
)(workspace, document, tableCard, sectionNote,
  value => value && typeof value === "object" ? value : {},
  async route => ({ data: {
    artifact_name: "phase18_oos_validation.json",
    report_type: "HISTORICAL_OOS_VALIDATION",
    classification: "DIAGNOSTIC_ONLY_UNVERIFIED_ARCHIVE",
    source_authenticity: "NOT_ESTABLISHED",
    oos_independence: "NOT_ESTABLISHED",
    trading_edge: "NOT_ESTABLISHED",
    policy_interpretation: "HISTORICAL_ARTIFACT_AS_STORED",
    summary: { aggregate: { wins: 4 }, periods: [{ period_id: "p1" }] },
    limitations: ["not confirmatory"],
  } }), value => value == null ? "—" : String(value));

render([
  { name: "phase18_oos_validation.json", sha256: "a".repeat(64), summary_available: true },
  { name: "arbitrary.json", sha256: "b".repeat(64), summary_available: false },
  { name: "bad.json", sha256: "not-a-hash", summary_available: true },
]);
assert.equal(appended.length, 1);
const panel = appended[0];
const button = panel.children.find(child => child && child.tag === "button");
assert.ok(button, "only allowlisted summary gets a view button");
button.listeners.click().then(() => {
  assert.equal(cards.some(card => card.title === "aggregate"), true);
  assert.equal(cards.some(card => card.title === "periods"), true);
  const output = panel.children.find(child => child.className === "status-grid");
  assert.ok(output);
  assert.equal(output.children.some(child => String(child.textContent).includes("OOS independence NOT_ESTABLISHED")), true);
  process.stdout.write("dashboard historical archive summary smoke passed\n");
}).catch(error => { process.stderr.write(String(error.stack || error) + "\n"); process.exitCode = 1; });
