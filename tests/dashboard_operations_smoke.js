"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const html = fs.readFileSync(
  path.join(root, "core", "monitoring", "dashboard.html"), "utf8",
);
for (const match of html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)) {
  if (match[1].trim()) new Function(match[1]);
}

class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.style = {}; }
  appendChild(child) { this.children.push(child); return child; }
}

const start = html.indexOf("function renderOperations(){");
const end = html.indexOf("\nfunction requiredPermissionForWorkspace", start);
assert.ok(start >= 0 && end > start, "Operations renderer exists");
const safeObject = value => value && typeof value === "object" ? value : {};
const payload = section => section === "operations" ? {
  health: {
    lifecycle_state: "RUNNING", engine_started: true,
    control_thread_alive: true, uptime_seconds: 12, polls: 4,
    last_error: null,
  },
  lifecycle_stores: [], controls_enabled: false,
} : null;
const statusCard = (title, value, detail, tone) =>
  ({ tag: "status", title, value, detail, tone });
const tableCard = (title, rows) => ({ tag: "table", title, rows });
const rawDetails = title => ({ tag: "details", title });
const workspace = new Element("workspace");
const renderOperations = new Function(
  "safeObject", "payload", "runtimeStatusRows", "workspace", "statusCard",
  "tableCard", "rawDetails", "section", "document",
  html.slice(start, end) + "; return renderOperations;",
)(safeObject, payload, () => [], workspace, statusCard, tableCard,
  rawDetails, () => null, { createElement: tag => new Element(tag) });
renderOperations();

const cards = workspace.children.filter(item => item.tag === "status");
const byTitle = Object.fromEntries(cards.map(item => [item.title, item]));
assert.equal(byTitle["Engine lifecycle state"].value, "RUNNING");
assert.equal(byTitle["Engine started"].value, "STARTED");
assert.equal(byTitle["Lifecycle control thread"].value, "ALIVE");
assert.equal(byTitle["Lifecycle last-error signal"].value, "NONE REPORTED");
assert.match(byTitle["Lifecycle control thread"].detail, /thread only/);
assert.equal(byTitle["Control actions"].value, "DISABLED");
const backupPanel = workspace.children.find(item =>
  item.tag === "article" && item.children.some(child =>
    child.textContent === "Offline backup and laptop restore"));
assert.ok(backupPanel, "Operations renders the offline backup panel");
const renderedBackupText = [];
const collectText = node => {
  if (typeof node.textContent === "string") renderedBackupText.push(node.textContent);
  for (const child of node.children || []) collectText(child);
};
collectText(backupPanel);
const backupText = renderedBackupText.join("\n");
assert.match(backupText, /scripts\/local_platform_data\.py backup \$archive/);
assert.match(backupText, /scripts\/local_platform_data\.py verify \$archive/);
assert.match(backupText, /scripts\/local_platform_data\.py restore \$archive/);
assert.match(backupText, /exclude the operator login database and machine-bound exchange credentials/);
console.log("dashboard operations health smoke passed");
