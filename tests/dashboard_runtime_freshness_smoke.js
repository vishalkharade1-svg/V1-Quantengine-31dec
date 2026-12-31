"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const html = fs.readFileSync(
  path.join(__dirname, "..", "core", "monitoring", "dashboard.html"),
  "utf8",
);
function sourceBetween(startMarker, endMarker) {
  const start = html.indexOf(startMarker);
  const end = html.indexOf(endMarker, start);
  assert.ok(start >= 0 && end > start, `${startMarker} exists`);
  return html.slice(start, end);
}

class Element {
  constructor() {
    this.children = [];
    this.className = "";
    this.classList = { add: name => { this.className += ` ${name}`; } };
    this.textContent = "";
  }
  appendChild(child) { this.children.push(child); return child; }
}

function renderFreshness(runtimeFreshness) {
  const workspace = new Element();
  const render = new Function(
    "snapshot", "safeObject", "workspace", "statusCard",
    sourceBetween("function renderRuntimeFreshness()", "function renderOverview()") +
      "; return renderRuntimeFreshness;",
  )(
    { runtime_freshness: runtimeFreshness },
    value => value && typeof value === "object" ? value : {},
    workspace,
    (label, value, detail, tone) => ({ label, value, detail, tone }),
  );
  render();
  return workspace.children[0];
}

const restart = renderFreshness({
  status: "RESTART_REQUIRED",
  changed_files: ["core/monitoring/dashboard.html"],
});
assert.equal(restart.label, "Runtime source freshness");
assert.equal(restart.value, "RESTART_REQUIRED");
assert.match(restart.detail, /Stop and relaunch QuantEngine/);
assert.equal(restart.tone, "warn");

const current = renderFreshness({ status: "CURRENT", changed_files: [] });
assert.equal(current.value, "CURRENT");
assert.equal(current.tone, "ok");
assert.match(current.detail, /modification time/);
assert.match(current.detail, /contents are not compared/);

const unknown = renderFreshness({ status: "UNKNOWN", changed_files: [] });
assert.equal(unknown.value, "UNKNOWN");
assert.equal(unknown.tone, "warn");
assert.match(unknown.detail, /diagnose_quantengine\.ps1/);
assert.match(unknown.detail, /start_quantengine\.ps1/);

function renderPreAuthFreshness(runtimeFreshness) {
  const host = new Element();
  const render = new Function(
    "document", "safeObject",
    sourceBetween("function renderPreAuthFreshness", "async function checkPreAuthFreshness") +
      "; return renderPreAuthFreshness;",
  )(
    { getElementById: id => id === "sourceFreshness" ? host : null },
    value => value && typeof value === "object" ? value : {},
  );
  render(runtimeFreshness);
  return host;
}

const preAuthRestart = renderPreAuthFreshness({ status: "RESTART_REQUIRED" });
assert.match(preAuthRestart.textContent, /RESTART REQUIRED/);
assert.match(preAuthRestart.textContent, /stop_quantengine\.ps1/);
const preAuthCurrent = renderPreAuthFreshness({ status: "CURRENT" });
assert.match(preAuthCurrent.textContent, /CURRENT/);
const preAuthUnknown = renderPreAuthFreshness(undefined);
assert.match(preAuthUnknown.textContent, /diagnose_quantengine\.ps1/);

console.log("dashboard runtime freshness smoke passed");
