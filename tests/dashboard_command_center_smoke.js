"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const html = fs.readFileSync(
  path.join(__dirname, "..", "core", "monitoring", "dashboard.html"),
  "utf8",
);
for (const match of html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)) {
  if (match[1].trim()) new Function(match[1]);
}

class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.style = {}; }
  append(...children) { this.children.push(...children); }
  appendChild(child) { this.children.push(child); return child; }
}

const statuses = [
  { status: "PENDING", instrument: "BTCUSDT" },
  { status: "PENDING", instrument: "BTCUSDT" },
  { status: "OPEN", instrument: "ETHUSDT" },
];
const statusRows = new Function(
  "orderIntentRows",
  html.slice(
    html.indexOf("function orderIntentStatusRows()"),
    html.indexOf("\nfunction renderOverview()"),
  ) + "; return orderIntentStatusRows;",
)(() => statuses)();
assert.deepEqual(statusRows, [
  { status: "OPEN", visible_intents: 1, instruments: "ETHUSDT" },
  { status: "PENDING", visible_intents: 2, instruments: "BTCUSDT" },
]);

const workspace = new Element("workspace");
const data = {
  health: { lifecycle_state: "RUNNING" },
  risk: { status: {}, policy: { version: "policy-test" } },
  strategies: { definitions: { "strategy-a": {} } },
  runtime: {
    BTCUSDT: { balance: 1000, equity: 1010, free_margin: 900, used_margin: 100 },
    ETHUSDT: { balance: 500, equity: 495, free_margin: 450, used_margin: 50 },
  },
};
const node = (tag, values = {}) => Object.assign(new Element(tag), values);
const renderOverview = new Function(
  "renderRuntimeFreshness", "renderLocalSetupChecklist", "orderIntentStatusRows", "payload", "safeObject", "feedRows",
  "feedVerdict", "openPositionRows", "completedRows", "unresolvedTotal",
  "entries", "document", "statusCard", "workspace", "feedTable", "tableCard",
  "sectionNote", "renderTimeline", "activityRows", "rawDetails", "section",
  "operatorSession", "display", "appRequest",
  html.slice(
    html.indexOf("function renderOverview()"),
    html.indexOf("\nfunction runtimeAccountRows()"),
  ) + "; return renderOverview;",
)(
  () => workspace.appendChild(node("status", { title: "Runtime source freshness", value: "CURRENT" })),
  () => {},
  () => statusRows,
  key => data[key] ?? null,
  value => value && typeof value === "object" ? value : {},
  () => [],
  () => ({ state: "NO EVENTS", detail: "No events in this fixture." }),
  () => [],
  () => [],
  () => 0,
  value => Object.entries(value || {}),
  { createElement: tag => new Element(tag) },
  (title, value, detail, tone) => node("status", { title, value, detail, tone }),
  workspace,
  () => node("feed-table"),
  (title, rows, columns) => node("table", { title, rows, columns }),
  text => node("note", { textContent: text }),
  () => node("timeline"),
  () => [],
  (title, value) => node("details", { title, value }),
  id => ({ id }),
  { application_role: "PAPER_ADMIN", operator_id: "operator-test", expires_at: "later" },
  value => value == null ? "—" : String(value),
  () => Promise.resolve({ data: { accumulation: { available: false } } }),
);

renderOverview();
const cards = workspace.children.find(child => child.tag === "div" && child.className === "status-grid").children;
const byTitle = Object.fromEntries(cards.map(card => [card.title, card]));
assert.equal(byTitle["Risk and policy snapshot"].value, "AVAILABLE");
assert.equal(byTitle["Durable reservation totals"].value, "NOT EXPOSED");
assert.equal(byTitle["Pending PAPER order-intent rows"].value, 2);
assert.equal(byTitle["Visible order-intent rows"].value, 3);
const orderTable = workspace.children.find(child =>
  child.tag === "table" && child.title === "Order-intent snapshot by backend status");
assert.deepEqual(orderTable.rows, statusRows);
assert.match(workspace.children.find(child => child.tag === "note").textContent,
  /count only the exact backend status PENDING/);
const accountTable = workspace.children.find(child =>
  child.tag === "table" && child.title === "Runtime-reported account values");
assert.deepEqual(accountTable.rows.map(row => row.symbol), ["BTCUSDT", "ETHUSDT"]);
assert.deepEqual(accountTable.rows.map(row => row.free_margin), [900, 450]);
assert.ok(!accountTable.rows.some(row => row.symbol === "PORTFOLIO"));
console.log("dashboard Command Center summary smoke passed");
