"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const html = fs.readFileSync(
  path.join(root, "core", "monitoring", "dashboard.html"), "utf8",
);
assert.match(html, /const DASHBOARD_AUTO_REFRESH_MS=15000;/,
  "authenticated dashboard refresh cadence is bounded at 15 seconds");
assert.match(html, /function scheduleDashboardAutoRefresh\(\).*!bearer\|\|document\.hidden\|\|!\(active==="overview"\|\|active==="terminal"\|\|active==="market_data"\|\|active==="paper_account"\)/,
  "automatic refresh is limited to signed-in Overview, Trading Terminal, Market Data, and PAPER Account tabs");
assert.match(html, /document\.addEventListener\("visibilitychange",scheduleDashboardAutoRefresh\)/,
  "automatic refresh responds to browser-tab visibility");
assert.match(html, /function clearSession\(message\)\{sessionGeneration\+\+;stopDashboardAutoRefresh\(\)/,
  "sign-out and session clearing stop polling and invalidate in-flight responses");
assert.match(html, /async function refreshSnapshot\(\)\{if\(snapshotRefreshInFlight\|\|!bearer\)return/,
  "snapshot requests are authenticated and do not overlap");
assert.match(html, /workspaceAtStart=active,snapshotAtStart=snapshot;/,
  "snapshot refresh remembers which workspace initiated it and whether a snapshot already existed");
assert.match(html, /const result=await appRequest\("\/overview"\)/,
  "snapshot refresh loads the overview payload after session and permissions");
assert.match(html, /if\(active===workspaceAtStart\|\|snapshotAtStart===null\)\{if\(workspaceAtStart==="market_data"\)marketDataPanelsToPreserve=/,
  "late snapshot responses do not rerender another workspace or discard its form edits, except the first load which must render instead of sticking on the placeholder");
assert.match(html, /function renderDeltaPublicCandleDiagnostic\(\)/,
  "Data Centre exposes an explicit public candle diagnostic");
assert.match(html, /function renderMarketTransportStatus\(\)/,
  "Data Centre exposes the selected runtime candle transport");
assert.match(html, /Cross-transport fallback/,
  "Data Centre labels the lack of an automatic cross-transport fallback");
assert.match(html, /last_successful_poll_at/,
  "REST transport poll evidence is rendered when present");
assert.match(html, /\/market-data\/public-candle-check/,
  "public candle diagnostic calls the authenticated workstation API");
assert.match(html, /No API credentials will be used/,
  "operator confirmation states that the check is unauthenticated");
assert.match(html, /candle_finality/,
  "the result does not imply candle finality");
assert.match(html, /data\.timestamps_ordered/,
  "the public candle result exposes provider row ordering");
assert.match(html, /data\.duplicate_timestamps/,
  "the public candle result exposes duplicate timestamps");
assert.match(html, /data\.latest_timestamp/,
  "the public candle result exposes the latest returned timestamp");
assert.match(html, /data\.internal_gap_intervals/,
  "the public candle result exposes internal timestamp gaps");
const start = html.indexOf("function renderProcessedCandlestickCharts(");
const end = html.indexOf("\nfunction renderMarket()", start);
assert.ok(start >= 0 && end > start, "Market Intelligence chart renderer exists");
assert.match(
  html.slice(html.indexOf("function renderTerminal()"), html.indexOf("\nfunction renderPaperLedgerCurves", html.indexOf("function renderTerminal()"))),
  /workspace\.appendChild\(renderProcessedCandlestickCharts\(terminalInstrumentSelection\)\)/,
  "Trading Terminal passes its selected instrument to the processed PAPER candle chart",
);

for (const match of html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)) {
  if (match[1].trim()) new Function(match[1]);
}

class Element {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.attributes = {};
    this.textContent = "";
    this.className = "";
  }

  appendChild(child) {
    this.children.push(child);
    return child;
  }

  setAttribute(key, value) {
    this.attributes[key] = String(value);
  }
}

const documentMock = {
  createElement: tag => new Element(tag),
  createElementNS: (_namespace, tag) => new Element(tag),
};
const windowStart = html.indexOf("function chartTimeframeRows(");
const windowEnd = html.indexOf("function renderProcessedCandlestickCharts(", windowStart + 1);
assert.ok(windowStart >= 0 && windowEnd > windowStart);
const windowSource = "const chartSourceRows = (_symbol, rows) => rows;\n" + html.slice(windowStart, windowEnd);
const safeObject = value => value && typeof value === "object" ? value : {};

function render(data, instrumentFilter = "ALL") {
  const source = html.slice(start, end);
  const factory = new Function(
    "document", "payload", "safeObject", "instrumentFilter", "chartIndicatorDisplay", "chartTimeframe",
    windowSource + source + "; return renderProcessedCandlestickCharts(instrumentFilter);",
  );
  return factory(documentMock, key => key === "data" ? data : null, safeObject, instrumentFilter,
    { sma20: false, ema20: true, rsi14: false }, "native");
}

function descendants(node, tag) {
  return [node, ...node.children.flatMap(child => descendants(child, tag))]
    .filter(item => item.tag === tag);
}

const candles = [];
for (let index = 0; index < 121; index += 1) {
  const base = index === 120 ? -2 : 100 + index;
  candles.push({
    timestamp: 1_700_000_000 + index * 60,
    open: base,
    high: base + 4,
    low: base - 3,
    close: base + 1,
    volume: index === 1 ? 0 : index * 10,
    closed: true,
    freshness_gate_enabled: true,
  });
}
candles.push({
  timestamp: 1_700_010_000,
  open: 10,
  high: 8,
  low: 9,
  close: 11,
  closed: true,
});
candles.push({
  timestamp: 1_700_010_060,
  open: 10,
  high: 12,
  low: 9,
  close: 11,
  closed: false,
});

const rendered = render({ processed_closed_candles: { BTCUSDT: candles } });
const chart = rendered.children.find(
  child => child.className === "card span-12 candle-chart-card",
);
assert.ok(chart, "valid instrument series renders a chart card");
const svg = descendants(chart, "svg")[0];
assert.equal(svg.attributes.role, "img");
assert.equal(
  svg.attributes["aria-label"],
  "Processed closed candle chart for BTCUSDT",
);
assert.equal(descendants(svg, "rect").length, 120,
  "chart is bounded to 120 valid closed bars");
const volumeSvg = descendants(chart, "svg")[1];
assert.equal(volumeSvg.attributes["aria-label"], "Reported candle volume for BTCUSDT");
assert.equal(descendants(volumeSvg, "rect").length, 119,
  "volume panel plots reported positive values and does not invent a bar for zero volume");
assert.ok(chart.children.some(
  child => child.textContent.includes("processed bars"),
), "chart discloses processed source history");
assert.ok(chart.children.some(
  child => child.textContent.includes("does not certify completeness"),
), "chart discloses evidence limitations");
assert.ok(!rendered.children.some(
  child => child.className === "chart-empty span-12",
), "valid series does not show the empty state");

const otherInstrumentCandles = candles.slice(0, 2).map((candle, index) => ({
  ...candle,
  timestamp: candle.timestamp + 600,
  open: 200 + index,
  high: 204 + index,
  low: 197 + index,
  close: 201 + index,
}));
const filteredCharts = render({ processed_closed_candles: {
  BTCUSDT: candles,
  ETHUSDT: otherInstrumentCandles,
} }, "ETHUSDT");
const filteredChartHeadings = filteredCharts.children
  .filter(child => child.className === "card span-12 candle-chart-card")
  .map(child => child.children[0].textContent);
assert.deepEqual(filteredChartHeadings, ["Processed candle view · ETHUSDT"],
  "instrument filtering isolates the selected admitted candle chart");

const incompleteVolume = candles.map((candle, index) => {
  if (index !== 3) return candle;
  const { volume: _volume, ...withoutVolume } = candle;
  return withoutVolume;
});
const incompleteVolumeChart = render({ processed_closed_candles: {
  BTCUSDT: incompleteVolume,
} });
assert.equal(descendants(incompleteVolumeChart, "svg").length, 1,
  "volume panel is omitted when any displayed candle lacks a volume value");
assert.ok(incompleteVolumeChart.children[0].children.some(child =>
  child.textContent.includes("Volume unavailable")),
"missing volume is labeled unavailable instead of rendered as zero");

const empty = render({ processed_closed_candles: {
  BTCUSDT: [{
    timestamp: 1,
    open: 1,
    high: 0,
    low: 2,
    close: 1,
    closed: true,
  }],
} });
assert.ok(empty.children.some(
  child => child.className === "chart-empty span-12",
), "malformed-only series shows the empty state");

const dailyChart = render({ processed_closed_candles: { BTCUSDT: [
  { timestamp: Date.parse("2026-12-31T00:00:00Z") / 1000,
    open: 10, high: 12, low: 9, close: 11, closed: true },
  { timestamp: Date.parse("2027-01-01T00:00:00Z") / 1000,
    open: 11, high: 13, low: 10, close: 12, closed: true },
] } });
const dailyLabels = descendants(dailyChart, "text").map(node => node.textContent);
assert.ok(dailyLabels.includes("2026-12-31 00:00 UTC"));
assert.ok(dailyLabels.includes("2027-01-01 00:00 UTC"),
  "multi-day chart labels include the date even across a year boundary");

const seriesStart = html.indexOf("function qeCandleSeries(");
const seriesEnd = html.indexOf("\nfunction ", seriesStart + 1);
const getSeries = new Function("payload", "safeObject", "chartBarCount", "chartTimeframe",
  windowSource + html.slice(seriesStart, seriesEnd) + "; return qeCandleSeries;",
);
for (const limit of [30, 60, 120]) {
  const series = getSeries(() => ({ processed_closed_candles: { BTCUSDT: candles } }), safeObject, limit, "native");
  assert.equal(series("BTCUSDT").length, limit, "chart tools use the visible candle count");
}
const controls = html.slice(html.indexOf("function renderChartIndicatorControls()"), start);
assert.equal((controls.match(/qeEnhanceCharts\(\)/g) || []).length, 4,
  "changing chart indicators, bar count, or history restores chart tools");
const visibleWindow = new Function(windowSource + "; return visibleCandleWindow;")();
assert.deepEqual(visibleWindow(candles.slice(0, 120), 30, 10), candles.slice(80, 110),
  "panning moves the visible window into recorded history");
assert.deepEqual(visibleWindow(candles.slice(0, 35), 30, 90), candles.slice(0, 30),
  "panning is bounded by available candles");
assert.ok(html.includes("workspace.appendChild(renderChartIndicatorControls());workspace.appendChild(renderProcessedCandlestickCharts"),
  "chart controls are connected to workspace rendering");

console.log("dashboard candle chart smoke passed");

const aggregate = new Function(windowSource + "; return chartTimeframeRows;")();
const minuteBars = Array.from({ length: 15 }, (_, i) => ({
  timestamp: i * 60, timeframe: "1m", closed: true,
  open: 100 + i, high: 103 + i, low: 98 + i, close: 101 + i,
  volume: 2, freshness_gate_enabled: true,
}));
const five = aggregate(minuteBars.slice().reverse(), "5m");
assert.equal(five.length, 3);
assert.deepEqual(five[0], {
  timestamp: 0, timeframe: "5m", closed: true, open: 100, high: 107,
  low: 98, close: 105, volume: 10, freshness_gate_enabled: true,
});
assert.equal(aggregate(minuteBars, "15m").length, 1);
assert.equal(aggregate(minuteBars.slice(1), "5m").length, 2, "partial bucket omitted");
assert.equal(aggregate([...minuteBars, minuteBars[2]], "5m").length, 2, "duplicate bucket omitted");
assert.equal(aggregate(minuteBars.map(b => ({ ...b, timeframe: undefined })), "5m").length, 0,
  "unlabelled source intervals cannot be aggregated");
assert.equal(aggregate(minuteBars.map((b, i) => i === 1 ? { ...b, closed: false } : b), "5m").length, 2,
  "forming minutes cannot enter a completed bucket");
assert.equal(aggregate(minuteBars.map((b, i) => i === 1 ? { ...b, volume: null } : b), "5m")[0].volume, null);
