"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const html = fs.readFileSync(path.join(__dirname, "..", "core", "monitoring", "dashboard.html"), "utf8");
const feedStart = html.indexOf("function feedRows()");
const feedEnd = html.indexOf("\n", feedStart);
const cardsStart = html.indexOf("function renderInstrumentCards()");
const cardsEnd = html.indexOf("\n", cardsStart);
assert.ok(feedStart >= 0 && feedEnd > feedStart, "feed row builder exists");
assert.ok(cardsStart >= 0 && cardsEnd > cardsStart, "instrument card renderer exists");

class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.textContent = ""; }
  append(...items) { this.children.push(...items); }
  appendChild(item) { this.children.push(item); return item; }
}

const runtime = {
  BTCUSDT: {
    exchange: "DELTA", instrument_id: "BTCUSDT", product_type: "PERPETUAL",
    provider_product_id: "84", provider_product_type: "perpetual_futures",
    contract_terms_verified: false, processed_bars: 12,
  },
};
const document = { createElement: tag => new Element(tag) };
const api = new Function(
  "payload", "safeObject", "lastSeen", "receiptAgeLabel", "document", "display", "pill",
  html.slice(feedStart, feedEnd) + "\n" + html.slice(cardsStart, cardsEnd) +
    "; return {feedRows, renderInstrumentCards};",
) (
  name => name === "runtime" ? runtime : { subscriptions: { symbols: ["BTCUSDT"], statuses: {} }, market: {} },
  value => value && typeof value === "object" ? value : {},
  () => "—", () => "—", document, value => String(value ?? "—"),
  status => Object.assign(new Element("pill"), { textContent: status }),
);

const row = api.feedRows()[0];
assert.equal(row.provider_product_id, "84");
assert.equal(row.provider_product_type, "perpetual_futures");
assert.equal(row.contract_terms_verified, false);
const grid = api.renderInstrumentCards();
const card = grid.children[0];
const header = card.children[0];
const identity = header.children[0].children[1].textContent;
assert.match(identity, /provider ID 84 \(perpetual_futures\)/);
const verification = card.children[1].children[0];
assert.equal(verification.children[1].textContent, "NOT VERIFIED");
console.log("dashboard runtime product identity smoke passed");
