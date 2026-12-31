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

const workspaceMatch = html.match(/const workspaces=\[([\s\S]*?)\n\];/);
assert.ok(workspaceMatch, "dashboard workspace inventory exists");
const workspaces = new Function("return [" + workspaceMatch[1] + "\n];")();
assert.equal(workspaces.length, 15, "dashboard retains the specified 15-workspace layout");
assert.deepEqual(
  workspaces.map(item => item.id),
  ["overview", "terminal", "signals", "paper_account", "market_data", "options", "strategies",
    "research", "trades", "risk", "audit", "operations",
    "exchange_connections", "account_permissions", "capabilities"],
);
assert.match(html, /<h1 id="pageTitle">Overview<\/h1>/,
  "the initial page title matches the current Overview navigation label");
assert.match(html, /case"market_data":renderMarket\(\);renderData\(\);break/,
  "Market Data retains both the former Market Intelligence and Data Centre renderers");
assert.match(html, /case"account_permissions":renderAccountPermissions\(\);break/,
  "Account & Permissions is connected to its renderer");

const rendererMatch = html.match(/function renderAccountPermissions\(\)\{[^\n]*\}/);
assert.ok(rendererMatch, "account and permissions renderer exists");
const requiredMatch = html.match(/function requiredPermissionForWorkspace\(\)\{[^\n]*\}/);
assert.ok(requiredMatch, "workspace permission mapping exists");
const requiredFor = new Function("active", requiredMatch[0] + "; return requiredPermissionForWorkspace();");
assert.equal(requiredFor("account_permissions"), "workstation.read");

class Element {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.listeners = {};
    this.textContent = "";
  }

  appendChild(child) {
    this.children.push(child);
    return child;
  }

  addEventListener(name, callback) {
    this.listeners[name] = callback;
  }
}

const workspace = new Element("workspace");
let logoutCalls = 0;
const factory = new Function(
  "workspace", "document", "operatorSession", "permissionSnapshot",
  "serverPermissions", "safeObject", "statusCard", "tableCard", "sectionNote", "logout",
  rendererMatch[0] + "; return renderAccountPermissions();",
);
factory(
  workspace,
  { createElement: tag => new Element(tag) },
  { operator_id: "operator-a", source_role: "PAPER_ADMIN",
    application_role: "RESOLVER_ADMIN", environment: "PAPER",
    expires_at: "2030-01-01T00:00:00Z" },
  { granted: ["workstation.read", "security.read"],
    denied: ["live_order.submit", "paper_order.submit"],
    future_economic_permissions: ["live_order.submit", "paper_order.submit"],
    catalog: [
      { permission: "workstation.read", availability: "READ_ONLY", default: "DENY" },
      { permission: "live_order.submit", availability: "DISABLED", default: "DENY" },
    ] },
  ["workstation.read", "security.read"],
  value => value && typeof value === "object" ? value : {},
  (label, value) => ({ kind: "status", label, value }),
  (title, rows) => ({ kind: "table", title, rows }),
  value => ({ kind: "note", text: value }),
  () => { logoutCalls += 1; },
);

const table = workspace.children.find(child => child.kind === "table");
assert.ok(table, "permission catalog is rendered");
assert.equal(table.rows.find(row => row.permission === "workstation.read").access, "GRANTED");
assert.equal(table.rows.find(row => row.permission === "live_order.submit").access, "DENIED");
assert.ok(workspace.children.some(
  child => child.kind === "status" && child.value === "DENIED BY CURRENT POLICY",
));
const actionArea = workspace.children.find(child => child.tag === "div");
assert.ok(actionArea, "session sign-out action is rendered");
actionArea.children[0].listeners.click();
assert.equal(logoutCalls, 1, "sign-out action uses the existing session-revocation path");

console.log("dashboard account and permissions smoke passed");
