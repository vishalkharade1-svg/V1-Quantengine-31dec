const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const html = fs.readFileSync(path.join(__dirname, "..", "core", "monitoring", "dashboard.html"), "utf8");

assert.match(html, /paper_evaluation_control/,
  "strategy configuration reads evaluation state from the backend");
assert.match(html, /START_EVALUATION/,
  "the UI exposes the authenticated start action");
assert.match(html, /STOP_EVALUATION/,
  "the UI exposes the authenticated stop action");
assert.match(html, /!safeObject\(preview\.paper_evaluation_control\)\.running/,
  "entry arming remains disabled until evaluation is running");
assert.match(html, /new entries remain separately disarmed/,
  "starting evaluation does not claim to arm entries");
assert.match(html, /existing position management continues/,
  "the UI explains continued management of existing positions");
assert.match(html, /function renderRegisteredStrategyPolicyControls/,
  "registered strategies receive independent policy controls");
assert.match(html, /Other registered strategy targets/,
  "non-built-in registered strategies are represented separately");
assert.match(html, /expected_policy_version:definition\.policy_version/,
  "strategy target updates retain backend optimistic-version checks");
assert.match(html, /it does not activate the strategy/,
  "saving a target does not claim strategy activation");

const scripts = [...html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)];
assert.ok(scripts.length > 0, "dashboard contains inline scripts");
scripts.forEach(([_, source], index) => {
  new vm.Script(source, { filename: `dashboard-inline-${index + 1}.js` });
});

console.log("Dashboard PAPER evaluation control smoke passed.");
