"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const html = fs.readFileSync(
  path.join(__dirname, "..", "core", "monitoring", "dashboard.html"),
  "utf8",
);
const start = html.indexOf("function renderLocalMarketDataProfile()");
const end = html.indexOf("function renderData()", start);
assert.ok(start >= 0 && end > start, "local market-data profile renderer exists");

class Element {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.attributes = {};
    this.className = "";
    this.textContent = "";
    this._value = "";
    this.disabled = false;
    this.selected = false;
  }
  append(...items) { this.children.push(...items); }
  appendChild(item) { this.children.push(item); return item; }
  replaceChildren(...items) { this.children = items; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, callback) { this["on" + name] = callback; }
  get value() {
    if (this.tag === "select" && this.children.length) {
      const selected = this.children.find(item => item.selected);
      return selected ? selected.value : "";
    }
    return this._value;
  }
  set value(value) {
    this._value = value;
    if (this.tag === "select") {
      for (const child of this.children) child.selected = child.value === value;
    }
  }
  get selectedOptions() { return this.children.filter(item => item.selected); }
}

async function main() {
  const created = [];
  const requests = [];
  const workspace = new Element("workspace");
  const document = { createElement(tag) { const item = new Element(tag); created.push(item); return item; } };
  const appRequest = async (route, options) => {
    requests.push({ route, options });
    if (route === "/market-data/profile" && !(options && options.method === "POST")) {
      return { data: { transport: "DISABLED", symbols: null, apply_timing: "NEXT_LAUNCH" } };
    }
    if (route === "/market-data/products") {
      return { data: {
        products: [
          { symbol: "BTCUSDT", product_type: "perpetual_futures", state: "live", trading_status: "operational", underlying_asset: "BTC", quote_asset: "USDT", provider_reported_contract_terms: { contract_value: "0.001", contract_unit_currency: "BTC", quantity_step: null, tick_size: "0.5", notional_type: "inverse", is_quanto: false }, contract_terms_verified: false },
          { symbol: "OLDUSD", product_type: "perpetual_futures", state: "expired", trading_status: "operational" },
          { symbol: "SPOT", product_type: "spot", state: "live", trading_status: "operational" },
        ],
        contract_verification: "NOT_ESTABLISHED_BY_CATALOG",
      } };
    }
    if (route === "/market-data/products/india") {
      return { data: { products: [
        { symbol: "BTCUSD", product_type: "perpetual_futures", state: "live", trading_status: "operational" },
      ] } };
    }
    if (options && options.method === "POST") return { data: JSON.parse(options.body) };
    throw new Error("unexpected route " + route);
  };
  const render = new Function(
    "document", "workspace", "serverPermissions", "appRequest", "safeObject", "window",
    html.slice(start, end) + "; return renderLocalMarketDataProfile;",
  )(
    document, workspace, ["market_data.configure"], appRequest,
    value => value && typeof value === "object" ? value : {},
    { confirm: () => true },
  );

  render();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(requests.slice(0, 2).map(item => item.route), [
    "/market-data/profile", "/market-data/products",
  ]);
  const selector = created.find(item => item.attributes["aria-label"] === "Select Delta perpetual market-data symbols");
  assert.ok(selector, "instrument selector rendered");
  assert.deepEqual(selector.children.map(item => item.value), ["BTCUSDT"],
    "only live operational perpetual contracts are selectable");
  assert.match(workspace.children[0].children[1].textContent, /does not verify contract economics/);
  assert.match(workspace.children[0].children[2].textContent,
    /requires a full PAPER process stop\/start/,
    "the saved-profile status explains the required process restart");
  assert.match(workspace.children[0].children[2].textContent,
    /engine-only restart does not reload this profile/,
    "the status distinguishes app process restart from engine lifecycle restart");

  selector.children[0].selected = true;
  selector.onchange();
  const providerTerms = created.find(item => item.attributes["aria-label"] === "Unverified provider-reported product terms");
  assert.ok(providerTerms, "provider-reported term panel rendered");
  assert.match(providerTerms.children[0].textContent, /contract value 0\.001/);
  assert.match(providerTerms.children[0].textContent, /tick size 0\.5/);
  assert.match(providerTerms.children[0].textContent, /quantity step NOT PROVIDED BY CATALOG/);
  assert.match(providerTerms.children[0].textContent, /value precision NOT PROVIDED BY CATALOG/);
  assert.match(providerTerms.children[0].textContent, /minimum order size NOT PROVIDED BY CATALOG/);
  assert.match(providerTerms.children[0].textContent, /NOT VERIFIED for local sizing/);
  const save = created.find(item => item.tag === "button");
  assert.ok(save && typeof save.onclick === "function", "save control is connected");
  await save.onclick();
  const post = requests.find(item => item.options && item.options.method === "POST");
  assert.ok(post, "backend save request was made");
  const body = JSON.parse(post.options.body);
  assert.deepEqual(body.symbols, ["BTCUSDT"]);
  assert.equal(body.transport, "DISABLED");
  assert.equal(body.confirm, true);
  assert.match(workspace.children[0].children[2].textContent, /NOT ESTABLISHED/);
  assert.match(workspace.children[0].children[2].textContent,
    /Stop the PAPER process and relaunch it to apply this profile/,
    "successful save gives the exact safe activation boundary");

  const transport = created.find(item => item.attributes["aria-label"] === "Local PAPER market-data transport");
  transport.value = "DELTA_INDIA_PUBLIC_SOCKET";
  await transport.onchange();
  assert.deepEqual(selector.children.map(item => item.value), ["BTCUSD"],
    "India selection loads its own public product catalog");
  assert.equal(selector.selectedOptions.length, 0, "regional changes clear previous selections");
  selector.children[0].selected = true;
  const maxAge = created.find(item => item.attributes["aria-label"] === "Maximum candle age in seconds");
  maxAge.value = "90";
  await save.onclick();
  const indiaPost = JSON.parse(requests.filter(item => item.options && item.options.method === "POST").at(-1).options.body);
  assert.equal(indiaPost.transport, "DELTA_INDIA_PUBLIC_SOCKET");
  assert.deepEqual(indiaPost.symbols, ["BTCUSD"]);
  assert.equal(indiaPost.max_age_seconds, 90);

  const diagnosticStart = html.indexOf("function renderDeltaPublicCandleDiagnostic()");
  const diagnosticEnd = html.indexOf("function renderInstrumentCards()", diagnosticStart);
  assert.ok(diagnosticStart >= 0 && diagnosticEnd > diagnosticStart,
    "public candle diagnostic renderer exists");
  const diagnosticWorkspace = new Element("workspace");
  const diagnosticRequests = [];
  const diagnosticRequest = async (route, options) => {
    diagnosticRequests.push({ route, options });
    if (route === "/market-data/profile") {
      return { data: { transport: "DELTA_PUBLIC_REST", symbols: ["ETHUSDT"] } };
    }
    if (route === "/market-data/products") {
      return { data: { products: [
        { symbol: "BTCUSDT", product_type: "perpetual_futures", state: "live", trading_status: "operational" },
        { symbol: "ETHUSDT", product_type: "perpetual_futures", state: "live", trading_status: "operational" },
        { symbol: "OLDUSD", product_type: "perpetual_futures", state: "expired", trading_status: "operational" },
      ] } };
    }
    if (route === "/market-data/public-candle-check") {
      return { data: { symbol: "ETHUSDT", public_api_state: "REACHABLE", candle_state: "ROWS_RECEIVED", row_count: 1, valid_ohlc_rows: 1, invalid_ohlc_rows: 0, credentials_used: false, provider_permissions: "NOT_VERIFIED" } };
    }
    throw new Error("unexpected diagnostic route " + route);
  };
  const diagnosticRender = new Function(
    "document", "workspace", "serverPermissions", "appRequest", "safeObject", "window",
    html.slice(diagnosticStart, diagnosticEnd) + "; return renderDeltaPublicCandleDiagnostic;",
  )(
    document, diagnosticWorkspace, ["market_data.configure"], diagnosticRequest,
    value => value && typeof value === "object" ? value : {},
    { confirm: () => true },
  );
  diagnosticRender();
  await new Promise(resolve => setImmediate(resolve));
  const diagnosticSelect = created.find(item => item.attributes["aria-label"] === "Delta Global symbol for public candle check");
  assert.ok(diagnosticSelect, "catalog-backed diagnostic symbol picker rendered");
  assert.deepEqual(diagnosticSelect.children.map(item => item.value), ["BTCUSDT", "ETHUSDT"],
    "diagnostic only offers current live operational perpetual products");
  assert.equal(diagnosticSelect.value, "ETHUSDT",
    "diagnostic prefers an instrument selected in the saved market-data profile");
  const diagnosticButton = created.find(item => item.textContent === "Check public 1m candles");
  assert.ok(diagnosticButton && diagnosticButton.disabled === false,
    "diagnostic enables only after profile and catalog load");
  await diagnosticButton.onclick();
  const candleRequest = diagnosticRequests.find(item => item.route === "/market-data/public-candle-check");
  assert.equal(JSON.parse(candleRequest.options.body).symbol, "ETHUSDT",
    "diagnostic checks the profile symbol rather than a hard-coded instrument");
  assert.match(diagnosticWorkspace.children[0].children[2].textContent,
    /does not check the running transport/,
    "diagnostic result does not imply runtime feed health");

  const staleCreated = [];
  const staleWorkspace = new Element("workspace");
  const staleRequests = [];
  const staleDocument = { createElement(tag) { const item = new Element(tag); staleCreated.push(item); return item; } };
  const staleRequest = async route => {
    staleRequests.push(route);
    if (route === "/market-data/profile") {
      return { data: { transport: "DELTA_PUBLIC_REST", symbols: ["DELISTEDUSD"] } };
    }
    if (route === "/market-data/products") {
      return { data: { products: [
        { symbol: "BTCUSDT", product_type: "perpetual_futures", state: "live", trading_status: "operational" },
      ] } };
    }
    throw new Error("stale profile must not send a candle request");
  };
  const staleRender = new Function(
    "document", "workspace", "serverPermissions", "appRequest", "safeObject", "window",
    html.slice(diagnosticStart, diagnosticEnd) + "; return renderDeltaPublicCandleDiagnostic;",
  )(
    staleDocument, staleWorkspace, ["market_data.configure"], staleRequest,
    value => value && typeof value === "object" ? value : {},
    { confirm: () => true },
  );
  staleRender();
  await new Promise(resolve => setImmediate(resolve));
  const staleSelect = staleCreated.find(item => item.attributes["aria-label"] === "Delta Global symbol for public candle check");
  const staleButton = staleCreated.find(item => item.textContent === "Check public 1m candles");
  assert.equal(staleSelect.value, "", "a stale saved symbol does not silently select another product");
  assert.equal(staleButton.disabled, true, "diagnostic stays disabled when no saved symbol is in the live catalog");
  assert.match(staleWorkspace.children[0].children[2].textContent,
    /No fallback symbol will be checked/);
  assert.deepEqual(staleRequests, ["/market-data/profile", "/market-data/products"],
    "stale-profile handling makes no candle-history request");

  const carryHtml = html.slice(html.indexOf("function renderData()"), html.indexOf("function capPill("));
  const carryWorkspace = new Element("workspace");
  const profilePanel = new Element("article"); profilePanel.id = "localMarketDataProfilePanel";
  const diagnosticPanel = new Element("article"); diagnosticPanel.id = "deltaPublicCandleDiagnosticPanel";
  const carriedPanels = [profilePanel, diagnosticPanel];
  let rebuiltProfile = 0, rebuiltDiagnostic = 0;
  const renderData = new Function(
    "workspace", "safeObject", "payload", "statusCard", "renderMarketTransportStatus",
    "marketDataPanelsToPreserve", "renderLocalMarketDataProfile",
    "renderDeltaPublicCandleDiagnostic", "sectionNote", "tableCard", "gateDecisionRows",
    carryHtml + "; return {renderData,carried(){return marketDataPanelsToPreserve}};",
  )(
    carryWorkspace,
    value => value && typeof value === "object" ? value : {},
    () => ({ subscriptions: { enabled: true } }),
    () => new Element("status"),
    () => carryWorkspace.appendChild(new Element("transport")),
    carriedPanels,
    () => { rebuiltProfile += 1; },
    () => { rebuiltDiagnostic += 1; },
    () => new Element("note"),
    () => new Element("table"),
    () => [],
  );
  renderData.renderData();
  assert.ok(carryWorkspace.children.includes(profilePanel), "refresh keeps the existing market-data profile form");
  assert.ok(carryWorkspace.children.includes(diagnosticPanel), "refresh keeps the existing public diagnostic state");
  assert.equal(rebuiltProfile, 0, "refresh does not recreate unsaved profile inputs");
  assert.equal(rebuiltDiagnostic, 0, "refresh does not discard diagnostic state");
  assert.equal(renderData.carried().length, 0, "carried panels are consumed for this render only");
  console.log("dashboard local market-data product selection smoke passed");
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
