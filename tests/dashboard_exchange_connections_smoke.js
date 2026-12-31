"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const html = fs.readFileSync(
  path.join(__dirname, "..", "core", "monitoring", "dashboard.html"),
  "utf8",
);
const start = html.indexOf("function renderExchangeConnections(){");
const end = html.indexOf("async function loadDeltaCredentialMetadata()", start);
assert.ok(start >= 0 && end > start, "Exchange Connections renderer exists");

class Element {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.id = "";
    this.textContent = "";
    this.className = "";
    this.value = "";
  }
  append(...items) { this.children.push(...items); }
  appendChild(item) { this.children.push(item); return item; }
  addEventListener(name, callback) { this["on" + name] = callback; }
  setAttribute(name, value) { this[name] = value; }
  replaceChildren(...items) { this.children = items; }
}

const workspace = new Element("workspace");
let publicTestRequested = false;
let selectedWorkspace = "";
const render = new Function(
  "feedRows", "feedVerdict", "statusCard", "feedTable", "workspace",
  "document", "serverPermissions", "sectionNote", "rawDetails", "section",
  "loadDeltaCredentialMetadata", "testDeltaPublicApi", "select", "appRequest", "safeObject",
  html.slice(start, end) + "; return renderExchangeConnections;",
)(
  () => [],
  () => ({ state: "NO EVENTS", detail: "No feed events." }),
  () => new Element("status"),
  () => new Element("table"),
  workspace,
  { createElement: tag => new Element(tag) },
  ["market_data.configure", "market_data.read"],
  () => new Element("note"),
  () => new Element("details"),
  () => ({}),
  () => {},
  () => { publicTestRequested = true; },
  id => { selectedWorkspace = id; },
  async route => {
    assert.equal(route, "/market-data/profile");
    return { data: { configured: true, transport: "DELTA_PUBLIC_REST", symbols: ["BTCUSD"] } };
  },
  value => value && typeof value === "object" ? value : {},
);

function findElement(root, id) {
  if (root.id === id) return root;
  for (const child of root.children || []) {
    const found = findElement(child, id);
    if (found) return found;
  }
  return null;
}
async function main() {
  render();
  await new Promise(resolve => setImmediate(resolve));
  const button = findElement(workspace, "deltaPublicTest");
  const environment = findElement(workspace, "deltaPublicEnvironment");
  assert.ok(button, "public connectivity control is rendered without credential management");
  assert.equal(environment.tag, "select");
  button.onclick();
  assert.equal(publicTestRequested, true, "public test control calls the operation handler");
  const configureFeed = findElement(workspace, "openMarketDataProfile");
  assert.ok(configureFeed, "local market-data profile link is shown to an authorized operator");
  configureFeed.onclick();
  assert.equal(selectedWorkspace, "market_data");
  const savedProfile = findElement(workspace, "exchangeMarketProfileStatus");
  assert.match(savedProfile.textContent, /DELTA_PUBLIC_REST · BTCUSD/);
  assert.match(savedProfile.textContent, /next full process start/);
  assert.match(html, /\/exchanges\/delta\/public-test/);
  assert.match(html, /deltaAccountRead/);
  assert.match(html, /\/exchanges\/delta\/account\/read/);
  assert.match(html, /Do not grant Trading, transfer, or withdrawal permission/);
  assert.match(html, /wallet_requires_trading_permission/);
  const walletStart = html.indexOf("function renderDeltaWalletSnapshot(");
  const walletEnd = html.indexOf("\nfunction clearDeltaAccountView", walletStart);
  assert.ok(walletStart >= 0 && walletEnd > walletStart);
  const renderWallet = new Function("document", "tableCard", html.slice(walletStart, walletEnd) + "; return renderDeltaWalletSnapshot;")(
    { createElement: tag => new Element(tag) },
    (title, rows, columns) => ({ title, rows, columns }),
  );
  const walletHost = new Element("host");
  renderWallet({ balances: [{ asset_symbol: "USD", balance: "100.00" }, { asset_symbol: "BTC", balance: "0.1" }] }, walletHost);
  const walletPanel = walletHost.children[0], search = walletPanel.children[2].children[0];
  assert.match(walletPanel.children[0].textContent, /Displayed at/);
  search.value = "btc";
  search.oninput();
  assert.equal(walletPanel.children[3].children[0].rows.length, 1);
  assert.equal(walletPanel.children[3].children[0].rows[0].asset_symbol, "BTC");
  assert.equal(walletPanel.children[2].children[1].textContent, "1 of 2 assets");
  search.value = "missing";
  search.oninput();
  assert.match(walletPanel.children[3].children[0].textContent, /No wallet assets match/);
  const emptyHost = new Element("host");
  renderWallet({ balances: [] }, emptyHost);
  assert.match(emptyHost.children[0].children[2].textContent, /no wallet asset rows/);
  assert.match(html, /saved profile applies on the next full process start/);
  console.log("dashboard exchange connectivity control smoke passed");
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
