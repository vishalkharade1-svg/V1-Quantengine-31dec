"use strict";

async function main() {

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const html = fs.readFileSync(path.join(root, "core", "monitoring", "dashboard.html"), "utf8");
const setupStart = html.indexOf("async function checkInitialSetup()");
const setupEnd = html.indexOf("\nasync function bootstrapAdmin(", setupStart);
assert.ok(setupStart >= 0 && setupEnd > setupStart, "first-run setup check exists");
const setupCheckSource = html.slice(setupStart, setupEnd);
assert.match(setupCheckSource, /catch\(error\)\{document\.getElementById\("connectForm"\)\.classList\.add\("hidden"\);document\.getElementById\("bootstrapForm"\)\.classList\.add\("hidden"\)/, "setup API failure hides both authentication forms until status can be checked");
for (const match of html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)) {
  if (match[1].trim()) new Function(match[1]);
}
assert.ok(html.includes("Recorded gap ranges"));
assert.ok(html.includes("Age since event receipt"));
assert.ok(html.includes("Age since closed-candle receipt"));
assert.ok(html.includes("the browser clock"));
const ageHelperStart = html.indexOf("function receiptAgeLabel(value,nowMs=Date.now()){");
const ageHelperEnd = html.indexOf("\n", ageHelperStart);
assert.ok(ageHelperStart >= 0 && ageHelperEnd > ageHelperStart);
const receiptAgeLabel = new Function(
  html.slice(ageHelperStart, ageHelperEnd) + "; return receiptAgeLabel;",
)();
assert.equal(receiptAgeLabel(1_700_000_000, 1_700_000_061_000), "1m 1s ago");
assert.equal(receiptAgeLabel("2023-11-14T22:13:20.000Z", 1_700_000_001_000), "1s ago");
assert.equal(receiptAgeLabel(0, 1_700_000_000_000), "No event recorded");
assert.equal(receiptAgeLabel("invalid", 1_700_000_000_000), "UNAVAILABLE");
assert.equal(receiptAgeLabel(1_700_000_010, 1_700_000_000_000), "Clock ahead");
const gapFormatterStart = html.indexOf("function formatContinuityGaps(");
const gapFormatterEnd = html.indexOf("\nfunction renderMarketTransportStatus(", gapFormatterStart);
assert.ok(gapFormatterStart >= 0 && gapFormatterEnd > gapFormatterStart);
const formatContinuityGaps = new Function(
  html.slice(gapFormatterStart, gapFormatterEnd) + "; return formatContinuityGaps;",
)();
assert.equal(
  formatContinuityGaps([{ after_start: 100, before_start: 280, missing_candles: 2 }]),
  "1970-01-01T00:01:40.000Z → 1970-01-01T00:04:40.000Z (2 missing)",
);
assert.equal(formatContinuityGaps([]), "None recorded");
assert.ok(html.includes("Observed continuity"));

function sourceFunction(name, nextName) {
  const start = html.indexOf(`function ${name}(`);
  const end = html.indexOf(`\nfunction ${nextName}(`, start);
  assert.ok(start >= 0 && end > start, `${name} renderer exists`);
  return html.slice(start, end);
}

class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.textContent = ""; this.dataset = {}; this.style = {}; }
  append(...items) { this.children.push(...items); }
  appendChild(item) { this.children.push(item); return item; }
  replaceChildren(...items) { this.children = items; }
  setAttribute(name, value) { this[name] = value; }
  addEventListener(name, callback) { this["on" + name] = callback; }
}

const snapshot = {
  runtime: { BTCUSDT: { starting_balance: 1000, balance: 1000, equity: 1030, free_margin: 830, used_margin: 200, realized_pnl: 50, unrealized_pnl: 30, currency: "USD", instrument_id: "DELTA:BTCUSDT:SPOT", retired: false, processed_bars: 12, rejected_market_data_candles: 1, open_position: true, subscription_status: { status: "LIVE", received: 24, delivered: 12, last_seen_at: 100, last_closed_at: 90 } } },
  positions: { BTCUSDT: { open_trades: [{ trade_id: "open-1", symbol: "BTCUSDT", strategy_id: "strategy-a", direction: "BUY", quantity: 2, entry: 100, initial_stop_loss: 90, stop_loss: 95, take_profit: 120 }] } },
  trades: { performance: { aggregate: { total_trades: 999, net_profit: 999999, equity_curve: [[1, 999999]] }, per_symbol: { BTCUSDT: { total_trades: 1, wins: 1, losses: 0, breakeven: 0, net_profit: 8, expectancy: 8, win_rate: 100, profit_factor: 0, max_drawdown: 0, max_drawdown_percent: 0, total_modeled_costs: 2, cost_basis: "MODELED", equity_curve: [] }, ETHUSDT: { total_trades: 2, wins: 1, losses: 1, breakeven: 0, net_profit: -4, expectancy: -2, win_rate: 50, profit_factor: 0.5, max_drawdown: 5, max_drawdown_percent: 1, total_modeled_costs: 3, cost_basis: "MODELED", equity_curve: [] } } }, completed: [{ trade_id: "closed-1", symbol: "BTCUSDT", strategy_id: "strategy-a", direction: "BUY", entry_time: 1, exit_time: 2, exit_price: 110, quantity: 1, pnl: 8, commission: 1, slippage: 1, status: "CLOSED" }], persisted_history: { available: true, record_limit: 200, history_truncated: false, records: [{ trade_id: "persisted-1", runtime: "BTCUSDT", strategy_id: "strategy-a", status: "CLOSED", pnl: 8, commission: 1, slippage: 1 }], errors: [], strategy_performance: { complete: false, scope: "ALL_CLOSED_ROWS_IN_CURRENTLY_ATTACHED_LIFECYCLE_STORES", store_count: 2, source_closed_rows: 6, included_rows: 5, excluded_rows: 1, groups: [{ runtime: "BTCUSDT", strategy_id: "strategy-a", closed_trades: 3, wins: 2, losses: 1, breakeven: 0, net_profit: 6, expectancy: 2, win_rate: 66.6666666667, profit_factor: 3, reported_costs: null, cost_rows: 2 }, { runtime: "BTCUSDT", strategy_id: "strategy-b", closed_trades: 1, wins: 1, losses: 0, breakeven: 0, net_profit: 4, expectancy: 4, win_rate: 100, profit_factor: "UNBOUNDED", reported_costs: 2, cost_rows: 1 }, { runtime: "ETHUSDT", strategy_id: "strategy-a", closed_trades: 1, wins: 1, losses: 0, breakeven: 0, net_profit: 5, expectancy: 5, win_rate: 100, profit_factor: "UNBOUNDED", reported_costs: 0, cost_rows: 1 }] } } },
  orders: { BTCUSDT: { intents: [{ order_id: "intent-1", strategy_id: "strategy-a", status: "FILLED", created_at: "2026-12-01" }] }, persisted_history: { available: true, records: [{ runtime: "BTCUSDT", order_id: "stored-1", setup_id: "setup-1", status: "REJECTED", reason: "policy_refused", trade_id: null, created_at: "2026-12-02" }], errors: [] } },
  risk: {
    account_persistence_checkpoints: [{ instrument: "BTCUSDT", status: "MATCH", total_bars: 12, last_candle_id: "candle-12", mismatched_fields: [] }],
    trade_persistence_checkpoints: [{ instrument: "BTCUSDT", status: "MATCH", trade_state: "OPEN", current_trade_id: "open-1", persisted_trade_id: "open-1", current_strategy_id: "strategy-a", persisted_strategy_id: "strategy-a", mismatched_fields: [], total_bars: 12, last_candle_id: "candle-12" }],
    account_ledgers: [{ instrument: "BTCUSDT", instrument_id: "DELTA:BTCUSDT", availability: "AVAILABLE", coverage_status: "COMPLETE_FROM_INITIAL_CAPITAL", entry_count: 205, has_older_entries: true, balance_reconciled: true, current_balance: 1008, ledger_balance: 1008, entries: [{ sequence: 204, entry_type: "INITIAL_CAPITAL", amount: 1000, balance_after: 1000, candle_id: "c1", trade_id: null, created_at: "2026-12-01" }, { sequence: 205, entry_type: "REALIZED_TRADE_PNL", amount: 8, balance_after: 1008, candle_id: "c2", trade_id: "closed-1", created_at: "2026-12-02" }] }],
  },
  lifecycle: { records: [{ runtime: "BTCUSDT", unresolved_orders: [{ order_id: "u-1", reason: "ambiguous" }], rejections: [], unresolved_candles: [] }] },
  audit: { events: [{ runtime: "BTCUSDT", events: [{ event_type: "PAPER_TEST_EVENT", record_id: "event-1", created_at: "2026-12-01T00:00:00Z" }] }] },
  operations: { errors: [] },
};
snapshot.orders.persisted_history.records.push({
  runtime: "BTCUSDT", order_id: "modeled-1", status: "FILLED",
  reason: JSON.stringify({ model: "PAPER_TOP_OF_BOOK_LIMIT_V1", region: "INDIA",
    symbol: "BTCUSD", side: "BUY", opposite_price: "101", displayed_contracts: "3",
    modeled_limit_price: "101", observed_us: 1700000000000000 }),
});
snapshot.risk.account_ledgers[0].equity_observations = [
  { sequence: 10, observed_us: 1700000000000000, equity: 1005 },
  { sequence: 12, observed_us: 1700000002000000, equity: 1008 },
];
const payload = key => snapshot[key];
const safeObject = value => value && typeof value === "object" ? value : {};
const entries = value => Object.entries(value || {});
const workspace = new Element("workspace");
const document = { createElement: tag => new Element(tag), createElementNS: (namespace, tag) => { const node = new Element(tag); node.namespaceURI = namespace; return node; } };
const tableCard = (title, rows, columns) => ({ tag: "table", title, rows, columns });
const statusCard = (title, value, detail) => ({ tag: "status", title, value, detail });
const sectionNote = text => ({ tag: "note", textContent: text });
const rawDetails = (title, value) => ({ tag: "raw", title, value });
const section = key => snapshot[key];
const display = value => value === null || value === undefined || value === "" ? "—" : String(value);
const ledgerPageRequests = [];
function flatten(nodes) { return nodes.flatMap(node => [node, ...flatten(node.children || [])]); }

const helpers = [
  sourceFunction("openPositionRows", "completedRows"),
  sourceFunction("completedRows", "unresolvedTotal"),
  sourceFunction("runtimeAccountRows", "orderIntentRows"),
  sourceFunction("orderIntentRows", "renderTerminal"),
  sourceFunction("activityRows", "renderTimeline"),
  sourceFunction("renderTimeline", "renderOverview"),
  sourceFunction("renderLocalPaperAccountSeed", "orderIntentRows"),
  sourceFunction("renderPaperLedgerCurves", "renderPaperAccount"),
  sourceFunction("renderPaperAccount", "renderExchangeConnections"),
  sourceFunction("curveValues", "performanceCurve"),
  sourceFunction("performanceCurve", "drawdownCurve"),
  sourceFunction("drawdownCurve", "sectionNote"),
  sourceFunction("runtimePerformanceReports", "renderPerformance"),
  sourceFunction("renderPerformance", "renderRisk"),
  sourceFunction("runtimeStatusRows", "renderOperations"),
  sourceFunction("renderOperations", "requiredPermissionForWorkspace"),
].join("\n");
const render = new Function(
  "document", "workspace", "payload", "entries", "safeObject", "tableCard",
  "statusCard", "sectionNote", "rawDetails", "section", "display",
  "serverPermissions", "appRequest", "refreshSnapshot",
  helpers + "; return { renderPaperLedgerCurves, renderPaperAccount, renderOperations, renderPerformance };",
)(document, workspace, payload, entries, safeObject, tableCard, statusCard,
  sectionNote, rawDetails, section, display, [],
  async route => {
    ledgerPageRequests.push(route);
    return { data: { instrument_id: "DELTA:BTCUSDT", instrument: "BTCUSDT",
      coverage_status: "COMPLETE_FROM_INITIAL_CAPITAL", entry_count: 205,
      has_older_entries: true, entries: [
        { sequence: 202, entry_type: "REALIZED_TRADE_PNL", amount: 1,
          balance_after: 1001, trade_id: "closed-old-1" },
        { sequence: 203, entry_type: "REALIZED_TRADE_PNL", amount: -1,
          balance_after: 1000, trade_id: "closed-old-2" },
      ] } };
  }, async () => {});
render.renderPaperAccount();

const nodes = workspace.children;
assert.ok(flatten(nodes).some(node => node.textContent === "BTCUSDT · observed PAPER equity"));
const tables = new Map(flatten(nodes).filter(node => node.tag === "table").map(node => [node.title, node]));
assert.equal(tables.get("Runtime-reported PAPER account values").rows[0].balance, 1000);
assert.equal(tables.get("Runtime-reported PAPER account values").rows[0].starting_balance, 1000);
assert.equal(tables.get("Runtime-reported PAPER account values").rows[0].free_margin, 830);
assert.equal(tables.get("Runtime-reported PAPER account values").rows[0].used_margin, 200);
assert.equal(tables.get("Runtime-reported PAPER account values").rows[0].realized_pnl, 50);
assert.equal(tables.get("Runtime-reported PAPER account values").rows[0].unrealized_pnl, 30);
const ledgerCurves = flatten(nodes).filter(node => String(node.className || "").split(/\s+/).includes("paper-equity-instrument"));
assert.equal(ledgerCurves.length, 1, "ledger balance is charted separately for its instrument");
assert.equal(ledgerCurves[0].dataset.instrumentId, "DELTA:BTCUSDT");
assert.ok(ledgerCurves[0].children[1].textContent.includes("currently loaded ledger window"));
const initialLedgerLine = flatten([ledgerCurves[0]]).find(node => node.tag === "polyline");
assert.equal(initialLedgerLine.points.split(" ").length, 2);
assert.ok(flatten(nodes).some(node => String(node.className || "").split(/\s+/).includes("paper-equity-curves") && node.children[1].textContent.includes("not marked-to-market equity")));
const invalidLedgerCurve = render.renderPaperLedgerCurves([{ instrument: "BAD", instrument_id: "BAD:ID", coverage_status: "UNKNOWN", entries: [{ sequence: 1, balance_after: 10 }] }]);
assert.ok(flatten([invalidLedgerCurve]).some(node => node.className === "chart-empty" && node.textContent.includes("coverage is not certified")));
const isolatedLedgerCurves = render.renderPaperLedgerCurves([
  { instrument: "BTCUSDT", instrument_id: "DELTA:BTCUSDT", coverage_status: "COMPLETE_FROM_INITIAL_CAPITAL", entries: [{ sequence: 1, balance_after: 1000 }, { sequence: 2, balance_after: 1005 }] },
  { instrument: "ETHUSDT", instrument_id: "DELTA:ETHUSDT", coverage_status: "PARTIAL_FROM_MIGRATION_BASELINE", entries: [{ sequence: 8, balance_after: 400 }, { sequence: 9, balance_after: 390 }] },
]);
assert.equal(flatten([isolatedLedgerCurves]).filter(node => String(node.className || "").split(/\s+/).includes("paper-equity-instrument")).length, 2, "per-instrument ledgers remain separate");
assert.ok(flatten([isolatedLedgerCurves]).some(node => node.textContent.includes("Partial history from a migration baseline")));
const gappedLedgerCurve = render.renderPaperLedgerCurves([{ instrument: "GAP", instrument_id: "GAP:ID", coverage_status: "COMPLETE_FROM_INITIAL_CAPITAL", entries: [{ sequence: 1, balance_after: 100 }, { sequence: 3, balance_after: 110 }] }]);
assert.ok(flatten([gappedLedgerCurve]).some(node => node.className === "chart-empty" && node.textContent.includes("invalid or unordered")), "gapped ledger snapshots are not connected as a curve");
assert.ok(nodes.some(node => node.tag === "status" && node.title === "PAPER fill behavior" && node.value === "FULL FILL OR REJECT" && node.detail.includes("Partial fills are not represented")));
assert.equal(tables.get("Per-instrument account checkpoint comparison").rows[0].status, "MATCH");
assert.equal(tables.get("Per-instrument account checkpoint comparison").rows[0].total_bars, 12);
assert.equal(tables.get("Per-instrument current Trade checkpoint comparison").rows[0].current_trade_id, "open-1");
assert.ok(nodes.some(node => node.title === "Current Trade vs persisted lifecycle checkpoint" && node.value === "MATCH · PER INSTRUMENT"));
assert.ok(nodes.some(node => node.tag === "note" && node.textContent.includes("Each instrument has its own PAPER runtime account")));
assert.equal(tables.get("Current open PAPER positions · runtime snapshot").rows[0].trade_id, "open-1");
assert.equal(tables.get("Completed PAPER trades · runtime history").rows[0].commission, 1);
assert.equal(tables.get("Persisted closed PAPER trades · lifecycle history").rows[0].trade_id, "persisted-1");
assert.equal(tables.get("PAPER order-intent history · runtime snapshots").rows[0].order_id, "intent-1");
assert.equal(tables.get("Persisted PAPER lifecycle order history · not exchange orders").rows[0].order_id, "stored-1");
assert.equal(tables.get("Persisted PAPER lifecycle order history · not exchange orders").rows[0].status, "REJECTED");
assert.match(tables.get("Persisted PAPER lifecycle order history · not exchange orders").rows[1].book_evidence,
  /INDIA · BTCUSD · BUY · opposite 101 · displayed 3 contracts/);
assert.ok(nodes.some(node => node.tag === "article" && node.children.some(
  child => child.textContent === "Recent PAPER lifecycle and audit activity",
)));
assert.ok(nodes.some(node => node.title === "Append-only PAPER capital ledger" && node.value === "AVAILABLE · PER INSTRUMENT"));
assert.equal(tables.get("PAPER realized-capital ledger · per instrument").rows.length, 2);
assert.equal(tables.get("PAPER realized-capital ledger · per instrument").rows[1].trade_id, "closed-1");
assert.ok(nodes.some(node => node.title === "Append-only PAPER capital ledger" && node.detail.includes("205 total · latest 2 shown")));
assert.ok(nodes.some(node => node.tag === "note" && node.textContent.includes("Unrealized P&L is excluded")));
const earlierButton = flatten(nodes).find(node => node.tag === "button" && node.textContent === "Load earlier entries");
assert.ok(earlierButton, "read-only ledger paging is available without adding account mutation controls");
await earlierButton.onclick();
assert.deepEqual(ledgerPageRequests, ["/paper/account/ledger/DELTA%3ABTCUSDT/204"]);
const pagedLedger = flatten(workspace.children).find(node => node.tag === "table" && node.title === "PAPER realized-capital ledger · per instrument");
assert.equal(pagedLedger.rows.length, 4, "older ledger page is merged into the visible per-instrument history");
assert.equal(pagedLedger.rows[0].sequence, 202);
assert.equal(pagedLedger.rows.at(-1).sequence, 205);
const pagedCurve = flatten(workspace.children).find(node => String(node.className || "").split(/\s+/).includes("paper-equity-curves"));
assert.equal(flatten([pagedCurve]).find(node => node.tag === "polyline").points.split(" ").length, 4, "equity display refreshes from the merged ledger page");
workspace.children = [];
render.renderOperations();
const operationsTables = new Map(workspace.children.filter(node => node.tag === "table").map(node => [node.title, node]));
const runtimeRow = operationsTables.get("Runtime and feed status by instrument").rows[0];
assert.equal(runtimeRow.instrument_id, "DELTA:BTCUSDT:SPOT");
assert.equal(runtimeRow.feed_status, "LIVE");
assert.equal(runtimeRow.received, 24);
assert.equal(runtimeRow.processed_bars, 12);
assert.equal(runtimeRow.open_position, "YES");
assert.ok(workspace.children.some(node => node.tag === "status" && node.title === "Instrument runtime snapshots" && node.detail.includes("thread inventory is shown separately")));
const operationsNodes = flatten(workspace.children);
assert.ok(operationsNodes.some(node => node.tag === "article" && node.children.some(
  child => child.textContent === "Offline backup and laptop restore",
)), "Operations renders the offline backup and restore panel");
const backupCommands = operationsNodes.find(node => node.tag === "pre");
assert.ok(backupCommands, "backup commands are visible in the Operations panel");
assert.match(backupCommands.textContent, /scripts\/local_platform_data\.py backup \$archive/);
assert.match(backupCommands.textContent, /scripts\/local_platform_data\.py verify \$archive/);
assert.match(backupCommands.textContent, /scripts\/local_platform_data\.py restore \$archive/);
assert.ok(operationsNodes.some(node => typeof node.textContent === "string" &&
  node.textContent.includes("exclude the operator login database and machine-bound exchange credentials")),
"backup exclusions are visible to the operator");
workspace.children = [];
render.renderPerformance();
const performanceTables = new Map(workspace.children.filter(node => node.tag === "table").map(node => [node.title, node]));
const perRuntime = performanceTables.get("Per-instrument canonical performance metrics");
assert.deepEqual(perRuntime.rows.map(row => row.instrument), ["BTCUSDT", "ETHUSDT"]);
assert.equal(perRuntime.rows[0].net_profit, 8);
assert.equal(perRuntime.rows[1].net_profit, -4);
assert.ok(!perRuntime.rows.some(row => row.net_profit === 999999), "cross-runtime aggregate is not shown as a portfolio result");
const byStrategy = performanceTables.get("Persisted realized PAPER results by strategy and runtime instrument").rows;
assert.equal(byStrategy.length, 3, "backend summaries keep runtime labels and strategy IDs separate");
assert.equal(byStrategy[0].runtime, "BTCUSDT");
assert.equal(byStrategy[0].strategy_id, "strategy-a");
assert.equal(byStrategy[0].closed_trades, 3);
assert.equal(byStrategy[0].net_profit, 6);
assert.equal(byStrategy[0].wins, 2);
assert.equal(byStrategy[0].losses, 1);
assert.equal(byStrategy[0].reported_costs, null, "cost total is withheld when a contributing persisted row lacks cost values");
assert.equal(byStrategy[0].cost_rows, 2);
assert.equal(byStrategy[1].profit_factor, "UNBOUNDED");
assert.ok(workspace.children.some(node => node.tag === "status" && node.title === "Strategy summary coverage" && node.value === "PARTIAL" && node.detail.includes("1 excluded")));
assert.ok(workspace.children.some(node => node.tag === "note" && node.textContent.includes("do not include detached or retired stores")));
assert.ok(workspace.children.some(node => node.tag === "note" && node.textContent.includes("not presented here as a shared portfolio result")));
const chartPanel = workspace.children.find(node => node.className === "performance-runtime-details");
const instrumentPicker = chartPanel.children[0].children[1];
assert.equal(instrumentPicker.value, "BTCUSDT");
instrumentPicker.value = "ETHUSDT";
instrumentPicker.onchange();
assert.ok(chartPanel.children[1].textContent.includes("Selected runtime: ETHUSDT"));
assert.equal(chartPanel.children.at(-1).value.net_profit, -4, "selected charts use the chosen runtime report");
console.log("dashboard PAPER account and performance smoke passed");
}

main().catch(error => { console.error(error); process.exitCode = 1; });
