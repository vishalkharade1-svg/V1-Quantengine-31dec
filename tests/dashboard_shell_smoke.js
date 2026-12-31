"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const html = fs.readFileSync(path.join(__dirname, "..", "core", "monitoring", "dashboard.html"), "utf8");
const script = [...html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)].map(match => match[1]).join("\n");
assert.ok(script.trim(), "dashboard has an application script");
new Function(script);

assert.match(html, /id="sidebarToggle"[^>]*aria-expanded="true"[^>]*aria-controls="nav"/);
assert.match(html, /<nav class="breadcrumb" aria-label="Breadcrumb"[\s\S]*id="breadcrumbCurrent" aria-current="page"/);
assert.match(html, /\.app\.sidebar-collapsed\s*\{\s*grid-template-columns:\s*76px/);
assert.match(html, /\.app\.sidebar-collapsed \.nav-label/);
assert.match(html, /@media\s*\(min-width:\s*761px\) and \(max-width:\s*1320px\)[\s\S]*?\.actions\s*\{[^}]*flex-wrap:\s*wrap/);
assert.match(html, /@media\s*\(max-width:\s*760px\)[\s\S]*?\.sidebar-toggle\s*\{\s*display:\s*none/);
assert.match(script, /button\.setAttribute\("aria-label",item\.name\)/);
assert.match(script, /sidebarToggle\.addEventListener\("click"/);
assert.match(script, /classList\.toggle\("sidebar-collapsed"\)/);
assert.match(script, /text\(document\.getElementById\("breadcrumbCurrent"\),item\.name\)/);

console.log("dashboard responsive shell smoke passed");
