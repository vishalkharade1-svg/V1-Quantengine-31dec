"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const html = fs.readFileSync(path.join(__dirname, "..", "core", "monitoring", "dashboard.html"), "utf8");
for (const match of html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)) {
  if (match[1].trim()) new Function(match[1]);
}

class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.attributes = {}; this.textContent = ""; }
  append(...items) { this.children.push(...items); }
  appendChild(item) { this.children.push(item); return item; }
  replaceChildren(...items) { this.children = items; }
  setAttribute(key, value) { this.attributes[key] = String(value); }
  addEventListener(name, callback) { this["on" + name] = callback; }
}

const workspace = new Element("workspace");
const document = {
  createElement: tag => new Element(tag),
  createTextNode: text => Object.assign(new Element("text"), { textContent: String(text) }),
};
const rows = {
  feeds: [{ symbol: "BTCUSDT" }, { symbol: "ETHUSDT" }],
  indicators: [{ instrument: "BTCUSDT", indicator: "EMA_20", value: 10, status: "AVAILABLE" }, { instrument: "ETHUSDT", indicator: "EMA_20", value: 20, status: "AVAILABLE" }],
  positions: [{ symbol: "BTCUSDT", trade_id: "btc-trade" }, { symbol: "ETHUSDT", trade_id: "eth-trade" }],
  intents: [{ instrument: "BTCUSDT", order_id: "btc-order" }, { instrument: "ETHUSDT", order_id: "eth-order" }],
  signals: [{ instrument: "BTCUSDT", strategy_id: "s1", direction: "BUY", entry: 10, stop_loss: 9, take_profit: 12 }, { instrument: "ETHUSDT", strategy_id: "s2", direction: "SELL", entry: 20, stop_loss: 21, take_profit: 18 }],
  rejections: [{ instrument: "BTCUSDT", reasons: "btc" }, { instrument: "ETHUSDT", reasons: "eth" }],
  candles: [{ instrument: "BTCUSDT" }, { instrument: "ETHUSDT" }],
};
const chartFilters = [];
const factory = new Function(
  "document", "workspace", "feedRows", "openPositionRows", "orderIntentRows",
  "signalRows", "rejectionRows", "processedCandleRows", "indicatorRows", "feedVerdict",
  "statusCard", "feedTable", "renderProcessedCandlestickCharts", "tableCard",
  "sectionNote", "renderLocalSetupChecklist", "renderTerminalPaperControls", "serverPermissions",
  "renderChartIndicatorControls", "qeEnhanceCharts", "renderPublicProviderCandlestickCharts",
  "payload", "safeObject", "candleStartUtc",
  html.slice(html.indexOf("let terminalInstrumentSelection="), html.indexOf("\nfunction renderPaperLedgerCurves")) +
    "\n" + html.slice(html.indexOf("function renderPaperStageObservations()"), html.indexOf("function renderCandleAlignment()")) +
    "; return renderTerminal;",
);
const renderTerminal = factory(
  document,
  workspace,
  () => rows.feeds,
  () => rows.positions,
  () => rows.intents,
  () => rows.signals,
  () => rows.rejections,
  () => rows.candles,
  () => rows.indicators,
  visible => ({ state: "rows " + visible.length, detail: "synthetic test data" }),
  (title, value, detail) => Object.assign(new Element("status"), { title, value, detail }),
  visible => Object.assign(new Element("feed"), { rows: visible }),
  filter => { chartFilters.push(filter); return Object.assign(new Element("chart"), { filter }); },
  (title, visible) => Object.assign(new Element("table"), { title, rows: visible }),
  text => Object.assign(new Element("note"), { textContent: text }),
  () => Object.assign(new Element("checklist")),
  () => Object.assign(new Element("paper-controls")),
  [],
  () => new Element("chart-controls"),
  () => {},
  () => Object.assign(new Element("public-charts")),
  () => ({ paper_stage_observations: [{ symbol: "BTCUSDT", status: "PROCESS_LOCAL",
    stages: { risk: { completed: 2, risk_intents: 0 } } }] }),
  value => value && typeof value === "object" ? value : {},
  value => String(value),
);

renderTerminal();
const stagePanel = workspace.children.find(node => node.children.some(child => child.textContent === "PAPER pipeline stage observations"));
assert.ok(stagePanel, "PAPER stage panel is shown");
const routingTable = stagePanel.children.find(node => node.title === "PAPER routing and simulator");
assert.ok(routingTable, "PAPER routing and configured floor are shown");
const stageTable = stagePanel.children.find(node => node.title === "Stage calls by instrument");
assert.equal(stageTable.rows[0].completed, 2, "stage observations are rendered");
assert.ok(workspace.children.some(node => node.tag === "chart-controls"),
  "the Terminal renders chart controls");
const signalPanel = workspace.children.find(node => node.tag === "section" && node.children.some(child => child.textContent === "Current strategy-side snapshots"));
assert.ok(signalPanel, "read-only strategy-side snapshot cards are shown");
const signalGrid = signalPanel.children.find(node => node.className === "terminal-snapshot-grid");
assert.deepEqual(signalGrid.children.map(node => node.children[0].children[1].textContent), ["BUY", "SELL"]);
assert.ok(signalGrid.children.every(node => node.children.some(child => child.textContent.includes("no order submitted"))), "candidate direction is not presented as an order");
const indicatorPanel = workspace.children.find(node => node.tag === "section" && node.children.some(child => child.textContent === "Indicator snapshots"));
assert.ok(indicatorPanel, "pipeline indicator snapshot cards are shown");
const indicatorGrid = indicatorPanel.children.find(node => node.className === "terminal-snapshot-grid");
assert.equal(indicatorGrid.children.length, 2, "actual indicator snapshots are rendered without adding values");
const filter = workspace.children.find(node => node.tag === "div" && node.className === "terminal-instrument-filter");
const filterLabel = filter && filter.children.find(node => node.tag === "label");
assert.ok(filterLabel, "Trading Terminal shows an instrument selector");
const selector = filterLabel.children.find(node => node.tag === "select");
assert.ok(selector, "instrument selector is an actual select control");
assert.deepEqual(selector.children.map(option => option.value), ["ALL", "BTCUSDT", "ETHUSDT"]);
assert.deepEqual(chartFilters, ["ALL"]);

selector.value = "ETHUSDT";
selector.onchange();
assert.deepEqual(chartFilters, ["ALL", "ETHUSDT"], "selected instrument is passed to the chart renderer");
const tables = new Map(workspace.children.filter(node => node.tag === "table").map(node => [node.title, node]));
assert.deepEqual(tables.get("Recent processed closed candles").rows.map(row => row.instrument), ["ETHUSDT"]);
assert.deepEqual(tables.get("Current supported indicator snapshots").rows.map(row => row.instrument), ["ETHUSDT"]);
assert.deepEqual(tables.get("Current strategy signal snapshots").rows.map(row => row.instrument), ["ETHUSDT"]);
assert.deepEqual(tables.get("Latest strategy candidate rejections").rows.map(row => row.instrument), ["ETHUSDT"]);
assert.deepEqual(tables.get("PAPER order-intent snapshots").rows.map(row => row.instrument), ["ETHUSDT"]);
assert.deepEqual(tables.get("Open PAPER positions").rows.map(row => row.symbol), ["ETHUSDT"]);
assert.deepEqual(workspace.children.find(node => node.tag === "feed").rows.map(row => row.symbol), ["ETHUSDT"]);

console.log("Trading Terminal instrument selector smoke passed");
