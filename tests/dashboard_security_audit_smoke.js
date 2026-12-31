"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const html = fs.readFileSync(
  path.join(root, "core", "monitoring", "dashboard.html"), "utf8",
);
const start = html.indexOf("function renderOperatorAuthAudit(){");
const end = html.indexOf("\nfunction renderAudit()", start);
assert.ok(start >= 0 && end > start, "operator-audit renderer exists");
const resolutionStart = html.indexOf("function renderLifecycleResolutionPanel(");
const resolutionEnd = html.indexOf("\nfunction renderAudit()", resolutionStart);
const resolutionSource = html.slice(resolutionStart, resolutionEnd);
assert.ok(resolutionStart >= 0 && resolutionEnd > resolutionStart,
  "authenticated resolution panel exists");
assert.ok(resolutionSource.includes('appRequest("/paper/lifecycle/resolve"'),
  "Audit workspace posts resolution only through the authenticated workstation API");
assert.ok(resolutionSource.includes('serverPermissions.includes("paper_lifecycle.resolve")'),
  "resolution controls require the server-granted resolver permission");
assert.ok(resolutionSource.includes('choice.value="CONFIRM_NO_EFFECT"'),
  "the UI exposes only the supported no-effect disposition");
assert.ok(!/operator_id\s*:/.test(resolutionSource),
  "the UI does not submit a caller-supplied operator identity");
for (const match of html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)) {
  if (match[1].trim()) new Function(match[1]);
}

class Element {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.textContent = "";
    this.className = "";
  }

  append(...children) {
    this.children.push(...children);
  }

  appendChild(child) {
    this.children.push(child);
    return child;
  }

  replaceChildren(...children) {
    this.children = children;
  }
}

const documentMock = { createElement: tag => new Element(tag) };
const safeObject = value => value && typeof value === "object" ? value : {};

function render(permissions, request) {
  const source = html.slice(start, end);
  const factory = new Function(
    "document", "serverPermissions", "appRequest", "tableCard", "safeObject",
    source + "; return renderOperatorAuthAudit();",
  );
  const tableCard = (title, rows, columns) => ({ tag: "table", title, rows, columns });
  return factory(documentMock, permissions, request, tableCard, safeObject);
}

async function main() {
  let requestCount = 0;
  const denied = render([], async () => {
    requestCount += 1;
    throw new Error("must not request restricted data");
  });
  assert.equal(requestCount, 0, "unauthorized view makes no audit request");
  assert.ok(denied.children[1].textContent.includes("security.read"));

  const events = Array.from({ length: 101 }, (_, index) => ({
    event_id: index,
    event_type: "LOGIN_SUCCESS",
    operator_id: "operator-1",
    role: "PAPER_ADMIN",
    occurred_at: "2026-12-01T00:00:00Z",
    details_json: "must-not-be-rendered",
  }));
  let requestedRoute = "";
  const allowed = render(["security.read"], async route => {
    requestedRoute = route;
    return { data: { operator_auth: "CONFIGURED", events } };
  });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(requestedRoute, "/security");
  const table = allowed.children[2].children.find(child => child.tag === "table");
  assert.ok(table, "authorized view renders sanitized event table");
  assert.equal(table.rows.length, 100, "UI is limited to the most recent 100 events");
  assert.equal(table.rows[0].event_id, 100, "newest event is shown first");
  assert.ok(table.rows.every(row => !Object.hasOwn(row, "details_json")));
  assert.ok(!JSON.stringify(table.rows).includes("must-not-be-rendered"));
  console.log("dashboard security audit smoke passed");
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
