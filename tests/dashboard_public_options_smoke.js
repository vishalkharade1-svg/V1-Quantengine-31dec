"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const html = fs.readFileSync(path.join(__dirname, "../core/monitoring/dashboard.html"), "utf8");
const start = html.indexOf("let optionView=");
const end = html.indexOf('text(document.getElementById("eyebrow")', start);
assert.ok(start >= 0 && end > start);
assert.ok(html.includes('case"options":renderOptions();break;'));
assert.ok(html.includes('options:"market_data.read"'));

class Element {
  constructor(tag, text = "") { this.tag = tag; this.textContent = text; this.children = []; this.attrs = {}; this.events = {}; this._value = ""; }
  append(...items) { for (const item of items) this.appendChild(item); }
  appendChild(item) { this.children.push(item); if (this.tag === "select" && this.children.length === 1) this._value = item.value; return item; }
  replaceChildren(...items) { this.children = []; this._value = ""; this.append(...items); }
  setAttribute(key, value) { this.attrs[key] = value; }
  addEventListener(key, fn) { this.events[key] = fn; }
  set value(value) { this._value = value; }
  get value() { return this._value; }
}
const tick = () => new Promise(resolve => setImmediate(resolve));
async function main() {
  const created = [], requests = [], timers = new Map();
  let timerId = 0, delayed;
  const el = (tag, _cls, text) => { const e = new Element(tag, text); created.push(e); return e; };
  const workspace = new Element("workspace");
  const expiry = "2099-01-01T12:00:00+00:00";
  const appRequest = async route => {
    requests.push(route);
    if (route === "/market-data/options/global/catalog") return new Promise(resolve => { delayed = resolve; });
    if (route === "/market-data/options/india/catalog") return { data: { underlyings: [{ underlying: "BTC", expiries: [expiry] }] } };
    if (route.startsWith("/market-data/options/india/chain/BTC/")) return { data: {
      region: "DELTA_INDIA", underlying: "BTC", expiry_utc: expiry, observed_at: 1800000000,
      entries: [{ strike: "100", call: { symbol: "C", right: "call", expiry_utc: expiry, bid: "0", ask: "12" }, put: null }]
    } };
    throw new Error("Unexpected route " + route);
  };
  const tableCard = (title, rows, columns) => ({ title, rows, columns });
  const factory = new Function("el", "workspace", "appRequest", "safeObject", "tableCard", "document", "setTimeout", "clearTimeout",
    'let active="options";' + html.slice(start, end) + ';return {renderOptions,optionChainRows,optionView,setActive:v=>active=v};');
  const api = factory(el, workspace, appRequest, v => v || {}, tableCard, { hidden: false },
    fn => { const id = ++timerId; timers.set(id, fn); return id; }, id => timers.delete(id));
  api.renderOptions();
  const region = created.find(e => e.attrs["aria-label"] === "Option market region");
  region.value = "india";
  region.events.change();
  await tick();
  assert.equal(requests[2], "/market-data/options/india/chain/BTC/" + Date.parse(expiry)/1000);
  delayed({ data: { underlyings: [{ underlying: "ETH", expiries: [expiry] }] } });
  await tick();
  assert.equal(api.optionView.underlying, "BTC", "old region response ignored");
  const rows = api.optionChainRows([{ strike: "100", call: { bid: "0" }, put: null }]);
  assert.equal(rows[0].call_bid, "0");
  assert.equal(rows[0].put_ask, "Unavailable");
  assert.ok(workspace.children[1].children[0].columns.some(c => c[1] === "put_open_interest"));
  assert.ok(timers.size > 0, "visible workspace schedules quote refresh");
  const callback = [...timers.values()][0];
  api.setActive("overview");
  const count = requests.length;
  callback();
  await tick();
  assert.equal(requests.length, count, "leaving workspace stops polling");
  console.log("dashboard public option workspace smoke passed");
}
main().catch(error => { console.error(error); process.exitCode = 1; });
