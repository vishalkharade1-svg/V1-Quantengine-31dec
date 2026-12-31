"use strict";
// Synthetic DOM and provider responses are confined to this test.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const html = fs.readFileSync(path.join(__dirname, "../core/monitoring/dashboard.html"), "utf8");
const start = html.indexOf("/* Read-only Market Terminal.");
const end = html.indexOf("/* ---------- chart tools:", start);
assert.ok(start >= 0 && end > start);

class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.events = {}; this.attributes = {}; this.style = {}; this.isConnected = true; this.value = ""; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  addEventListener(k, fn) { this.events[k] = fn; }
  querySelector(selector) {
    const matches = n => n instanceof Element && (selector[0] === "#"
      ? n.id === selector.slice(1) : selector[0] === "."
      ? n.className === selector.slice(1) || n.attributes.class === selector.slice(1)
      : n.tag === selector);
    for (const child of this.children) {
      if (matches(child)) return child;
      if (child instanceof Element) { const found = child.querySelector(selector); if (found) return found; }
    }
    return null;
  }
  getBoundingClientRect() { return { left: 0, width: 900 }; }
  setPointerCapture() {}
}
const document = {
  createElement: tag => new Element(tag),
  createElementNS: (_, tag) => new Element(tag),
  createTextNode: text => ({ textContent: text }),
};
const el = (tag, cls, text) => Object.assign(new Element(tag), { className: cls, textContent: text });
const feedRows = () => ["BTCUSDT", "ETHUSDT"].map(symbol => ({symbol, transport_mode: "DELTA_PUBLIC_REST"}));
function candle(symbol, timestamp, source = "HISTORICAL_PROVIDER", closed = true) {
  return { symbol, timestamp, source, closed, timeframe: "1m", provider: "DELTA",
    received_at: 6000, open: 10, high: 12, low: 9, close: 11, volume: 2 };
}
let pending = null, paginated = false, latestOverride = null;
async function appRequest(url) {
  if (url.includes("terminal-latest")) return { data: latestOverride || { fresh: false, last_error: "offline" } };
  if (pending) return pending;
  const symbol = url.split("/")[3], timeframe = url.split("/")[4];
  if (paginated) {
    const parts = url.split("/"), end = Number(parts[5]) || 600000, count = Number(parts[6]);
    const start = end - count * 60;
    return {data: {symbol, timeframe, requested_start: start, requested_end: end,
      candles: Array.from({length: count}, (_, i) => candle(symbol, start + i * 60)),
      indicators: {registry: {version: "technical-series/1"},
        values: Array.from({length: count}, (_, i) => ({timestamp: start + i * 60, sma: 10, ema: 10, rsi: 50, atr: 1, macd: (i % 3) - 1, macd_signal: 0, macd_histogram: (i % 3) - 1, bollinger_upper: 12, bollinger_middle: 10, bollinger_lower: 8, vwap: 10}))}}};
  }
  return {data: {symbol, timeframe, source: "HISTORICAL_PROVIDER", incomplete: false, gaps: [],
    candles: [60, 120, 180].map(t => ({...candle(symbol, t), timeframe})),
    indicators: { registry: {version: "technical-series/1"}, values: [] }}};
}
const factory = new Function("document", "el", "feedRows", "appRequest", "safeObject",
  "setTimeout", "clearTimeout", "active", "sessionGeneration",
  html.slice(start, end) + ";return {terminalPanel,terminalMerge,terminalLoad,terminalPoll,terminalOlder,terminalNewer,marketTerminalState};");
const api = factory(document, el, feedRows, appRequest, x => x || {}, () => 1, () => {}, "market_data", 0);

(async () => {
  const panel = api.terminalPanel();
  await api.terminalLoad();
  assert.equal(api.marketTerminalState.page.candles.length, 3);
  assert.ok(panel.querySelector("#marketTerminalChart").querySelector("svg"));
  await api.terminalPoll();
  assert.match(panel.querySelector("#marketTerminalHealth").textContent, /stale or unavailable/);
  assert.match(panel.querySelector("#marketTerminalHealth").textContent, /State RECONNECTING/);
  const historical = candle("BTCUSDT", 120);
  const live = {...candle("BTCUSDT", 120, "LIVE_PROVIDER"), close: 10};
  const forming = candle("BTCUSDT", 180, "LIVE_PROVIDER", false);
  const rows = api.terminalMerge([historical, candle("ETHUSDT", 240)], live, "BTCUSDT", "1m");
  assert.equal(rows.length, 1);
  assert.equal(rows[0].close, 10);
  assert.equal(api.terminalMerge([historical], {...forming, timestamp: 120}, "BTCUSDT", "1m")[0].closed, true);
  assert.equal(api.terminalMerge([{...historical, source: "SYNTHETIC_TEST"}], null, "BTCUSDT", "1m").length, 0);
  api.terminalOlder();
  await Promise.resolve(); await Promise.resolve(); await Promise.resolve();
  assert.equal(api.marketTerminalState.count, 480);
  let release;
  pending = new Promise(resolve => { release = resolve; });
  const old = api.terminalLoad();
  api.marketTerminalState.generation++;
  api.marketTerminalState.symbol = "ETHUSDT";
  api.marketTerminalState.page = null;
  api.marketTerminalState.loading = false;
  release({data: {symbol: "BTCUSDT", timeframe: "1m", candles: []}});
  await old;
  assert.equal(api.marketTerminalState.page, null, "late response cannot replace a new selection");
  pending = null; paginated = true;
  const state = api.marketTerminalState;
  state.count = 1000; state.historyEnd = 0; state.offset = 0;
  await api.terminalLoad();
  state.offset = 910;
  const anchor = state.page.candles[89].timestamp;
  await api.terminalOlder();
  assert.ok(state.historyEnd > 0);
  assert.equal(state.page.candles[state.page.candles.length - state.offset - 1].timestamp, anchor,
    "older window preserves the visible right edge");
  await api.terminalNewer(true);
  assert.equal(state.historyEnd, 0);
  assert.equal(state.count, 240);
  // Explicit state machine + provisional labelling + MACD histogram.
  const collect = (node, tag, out = []) => { if (node.tag === tag) out.push(node); for (const c of node.children || []) collect(c, tag, out); return out; };
  state.indicators.add("macd");
  const formingTs = state.page.candles.at(-1).timestamp + 60;
  latestOverride = { symbol: state.symbol, fresh: true, timeframe: state.timeframe,
    connection_state: "LIVE", observed_at: 6000, last_received: 5990, watermark: null,
    candle: { ...candle(state.symbol, formingTs, "LIVE_PROVIDER", false), received_at: 5990 } };
  await api.terminalPoll();
  const healthText = panel.querySelector("#marketTerminalHealth").textContent;
  assert.match(healthText, /State LIVE/);
  assert.match(healthText, /PROVISIONAL/);
  assert.ok(collect(panel.querySelector("#marketTerminalChart"), "polyline").length >= 3,
    "MACD draws macd, signal and histogram lines");
  console.log("Market Terminal interaction and provenance smoke passed");
})().catch(error => { console.error(error); process.exitCode = 1; });
