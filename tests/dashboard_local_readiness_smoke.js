"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const html = fs.readFileSync(
  path.join(__dirname, "..", "core", "monitoring", "dashboard.html"),
  "utf8",
);
assert.match(html, /function renderOverview\(\)\{renderRuntimeFreshness\(\);renderLocalSetupChecklist\(\);/);

function sourceBetween(startMarker, endMarker) {
  const start = html.indexOf(startMarker);
  const end = html.indexOf(endMarker, start);
  assert.ok(start >= 0 && end > start, `${startMarker} exists`);
  return html.slice(start, end);
}

class Element {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.attributes = {};
    this.className = "";
    this.textContent = "";
  }
  append(...items) { this.children.push(...items); }
  appendChild(item) { this.children.push(item); return item; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, callback) { this["on" + name] = callback; }
}

function buildRenderer({ permissions, responses }) {
  const workspace = new Element("workspace");
  const navigated = [];
  const requested = [];
  const document = { createElement: tag => new Element(tag) };
  const render = new Function(
    "document", "workspace", "serverPermissions", "appRequest", "feedRows",
    "feedVerdict", "select", "safeObject",
    sourceBetween("function setupChecklistRow(", "function renderOverview()") +
      "; return renderLocalSetupChecklist;",
  )(
    document,
    workspace,
    permissions,
    async route => {
      requested.push(route);
      if (!(route in responses)) throw new Error("fixture_missing_response");
      return responses[route];
    },
    () => [],
    () => ({ state: "NO EVENTS", detail: "No received feed events." }),
    id => navigated.push(id),
    value => value && typeof value === "object" ? value : {},
  );
  return { render, workspace, navigated, requested };
}

async function evaluationStateFor(paperEvaluationControl) {
  const fixture = buildRenderer({
    permissions: ["market_data.read", "paper_account.configure", "strategies.configure"],
    responses: {
      "/market-data/profile": { data: { configured: false, transport: "DISABLED" } },
      "/paper/account/starting-capital": { data: { active_instruments: [], starting_balances_decimal: {} } },
      "/strategies/configuration": {
        data: {
          builtin_preview: { policy_available: true },
          paper_entry_control: { available: true, armed: false },
          paper_evaluation_control: paperEvaluationControl,
        },
      },
    },
  });
  await fixture.render();
  const rows = fixture.workspace.children[0].children
    .find(child => child.className === "setup-checklist");
  const evaluation = rows.children.find(row =>
    row.children[0].textContent === "PAPER strategy evaluation");
  return evaluation.children[1].textContent;
}

async function main() {
  const { render, workspace, navigated, requested } = buildRenderer({
    permissions: ["market_data.read", "paper_account.configure", "strategies.configure"],
    responses: {
      "/market-data/profile": { data: { configured: false, transport: "DISABLED" } },
      "/paper/account/starting-capital": {
        data: {
          active_instruments: [{
            instrument_id: "DELTA:BTCUSDT:SPOT",
            symbol: "BTCUSDT",
            existing_account_state: false,
            starting_balance_explicit: false,
          }],
          starting_balances_decimal: {},
        },
      },
      "/strategies/configuration": {
        data: {
          builtin_preview: { policy_available: false },
          paper_entry_control: { available: false, armed: false, reason: "verified_contract_specification_unavailable" },
          paper_evaluation_control: { available: true, running: false, runtime_count: 1, mode: "STOPPED" },
        },
      },
    },
  });
  await render();

  const panel = workspace.children[0];
  assert.equal(panel.tag, "article");
  assert.equal(panel.children[0].textContent, "Local PAPER setup checklist");
  const list = panel.children.find(child => child.className === "setup-checklist");
  const rows = Object.fromEntries(list.children.map(row => [row.children[0].textContent, row]));
  assert.equal(rows["Market-data startup profile"].children[1].textContent, "NOT CONFIGURED");
  assert.equal(rows["Current feed evidence"].children[1].textContent, "NO EVENTS");
  assert.equal(rows["PAPER starting capital"].children[1].textContent, "CAPITAL REQUIRED");
  assert.equal(rows["Strategy policy and entry gate"].children[1].textContent, "EXPLICIT TARGET REQUIRED");
  assert.equal(rows["PAPER strategy evaluation"].children[1].textContent, "STOPPED");
  assert.match(rows["PAPER strategy evaluation"].children[2].textContent, /entry arming/);
  assert.deepEqual(requested, [
    "/market-data/profile",
    "/paper/account/starting-capital",
    "/strategies/configuration",
  ]);
  rows["PAPER starting capital"].children[3].onclick();
  assert.deepEqual(navigated, ["paper_account"]);
  assert.match(panel.children[1].textContent, /never saves settings or arms entries/);
  assert.match(panel.children.at(-1).textContent, /LIVE execution is disabled/);

  const legacyProfile = buildRenderer({
    permissions: ["market_data.read", "paper_account.configure", "strategies.configure"],
    responses: {
      "/market-data/profile": { data: { configured: true, transport: "DELTA_PUBLIC_REST", symbols: null, max_age_seconds: 45 } },
      "/paper/account/starting-capital": { data: { active_instruments: [], starting_balances_decimal: {} } },
      "/strategies/configuration": {
        data: {
          builtin_preview: { policy_available: false },
          paper_entry_control: { available: false, armed: false },
          paper_evaluation_control: { available: false },
        },
      },
    },
  });
  await legacyProfile.render();
  const legacyRows = legacyProfile.workspace.children[0].children
    .find(child => child.className === "setup-checklist");
  assert.equal(legacyRows.children[0].children[1].textContent,
    "EXPLICIT SYMBOL SELECTION REQUIRED");
  assert.match(legacyRows.children[0].children[2].textContent,
    /Repository defaults will not be used/);

  const restricted = buildRenderer({ permissions: [], responses: {} });
  await restricted.render();
  const restrictedList = restricted.workspace.children[0].children
    .find(child => child.className === "setup-checklist");
  const restrictedRows = Object.fromEntries(
    restrictedList.children.map(row => [row.children[0].textContent, row]),
  );
  assert.equal(restrictedRows["Market-data startup profile"].children[1].textContent, "UNAVAILABLE");
  assert.equal(restrictedRows["PAPER starting capital"].children[1].textContent, "UNAVAILABLE");
  assert.equal(restrictedRows["Strategy policy and entry gate"].children[1].textContent, "ADMIN STATUS UNAVAILABLE");
  assert.equal(restrictedRows["PAPER strategy evaluation"].children[1].textContent, "ADMIN STATUS UNAVAILABLE");
  assert.deepEqual(restricted.requested, []);

  assert.equal(await evaluationStateFor({
    available: true, running: true, runtime_count: 2, mode: "RUNNING",
  }), "RUNNING");
  assert.equal(await evaluationStateFor({
    available: true, running: false, runtime_count: 1, open_position_count: 1,
    mode: "MANAGEMENT_ONLY",
  }), "MANAGEMENT ONLY");
  assert.equal(await evaluationStateFor({
    available: false, running: false, mode: "UNAVAILABLE",
    reason: "strategy_not_in_active_paper_runtime",
  }), "UNAVAILABLE");
  assert.equal(await evaluationStateFor({
    available: true, running: false, mode: "UNEXPECTED",
  }), "UNAVAILABLE");

  console.log("dashboard local readiness checklist smoke passed");
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
