"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const html = fs.readFileSync(path.join(__dirname, "../core/monitoring/dashboard.html"), "utf8");
const start = html.indexOf("function tableCard(");
const end = html.indexOf("\nfunction ", start + 1);
assert.ok(start >= 0 && end > start);

class Element {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.attributes = {};
    this.listeners = {};
    this.textContent = "";
    this.value = "";
  }
  append(...children) { this.children.push(...children); }
  appendChild(child) { this.children.push(child); return child; }
  replaceChildren(...children) { this.children = children; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(key, callback) { this.listeners[key] = callback; }
  querySelector(tag) { return this.children.find(child => child.tag === tag); }
  fire(key) { this.listeners[key](); }
}
const document = {
  createElement: tag => new Element(tag),
  createTextNode: value => ({ textContent: value }),
};
const tableCard = new Function("document", html.slice(start, end) + "; return tableCard;")(document);
function find(node, tag) {
  if (node.tag === tag) return node;
  for (const child of node.children || []) {
    const result = find(child, tag);
    if (result) return result;
  }
}
const card = tableCard("Results", [
  { name: "A", pnl: -2 }, { name: "B", pnl: -10 },
  { name: "C", pnl: 0.5 }, { name: "D", pnl: null },
], [["Name", "name"], ["P&L", "pnl"]]);
const headers = find(card, "thead").children[0].children;
const names = () => find(card, "tbody").children.map(row => row.children[0].textContent);
headers[1].children[0].fire("click");
assert.deepEqual(names(), ["B", "A", "C", "D"], "numbers sort numerically with missing values last");
headers[1].children[0].fire("click");
assert.deepEqual(names(), ["C", "A", "B", "D"]);
headers[0].children[0].fire("click");
assert.equal(headers[0].attributes["aria-sort"], "ascending");
assert.equal(headers[1].attributes["aria-sort"], "none");
assert.equal(headers[1].children[0].attributes["aria-label"], "Sort by P&L",
  "previous sort direction is removed from the accessible label");
console.log("dashboard table sort smoke passed");
