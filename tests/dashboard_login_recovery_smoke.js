"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const html = fs.readFileSync(
  path.join(__dirname, "..", "core", "monitoring", "dashboard.html"),
  "utf8",
);
const start = html.indexOf("async function connect(){");
const end = html.indexOf("async function checkInitialSetup()", start);
assert.ok(start >= 0 && end > start, "dashboard sign-in handler exists");
const requestStart = html.indexOf("async function appRequest(path,options={})");
const requestEnd = html.indexOf("function stopDashboardAutoRefresh()", requestStart);
assert.ok(requestStart >= 0 && requestEnd > requestStart, "dashboard API request handler exists");

class Element {
  constructor(value = "") {
    this.value = value;
    this.disabled = false;
    this.open = false;
    this.textContent = "";
    this.scrolled = false;
    this.classes = new Set();
    this.classList = {
      add: name => this.classes.add(name),
      remove: name => this.classes.delete(name),
      contains: name => this.classes.has(name),
    };
  }
  scrollIntoView() { this.scrolled = true; }
}

async function main() {
  const elements = {
    username: new Element("operator"),
    password: new Element("bad-password"),
    localAdminRecoveryHelp: new Element(),
  };
  const connectionParts = { dot: new Element(), message: new Element() };
  const signInButton = new Element();
  const document = {
    getElementById: id => elements[id],
    querySelector: selector => selector === "#connectForm button" ? signInButton : null,
  };
  let sessionMessage = "";
  const connect = new Function(
    "document", "connection", "appRequest", "text", "clearSession",
    "refreshSnapshot", "bearer", "sessionGeneration", "scheduleDashboardAutoRefresh",
    html.slice(start, end) + "; return connect;",
  )(
    document,
    { querySelector: selector => selector === ".dot" ? connectionParts.dot : connectionParts.message },
    async () => { const error = new Error("authentication_failed"); error.status = 401; throw error; },
    (element, message) => { element.textContent = message; },
    message => { sessionMessage = message; },
    async () => {},
    "",
    0,
    () => {},
  );

  await connect();
  assert.equal(elements.localAdminRecoveryHelp.open, true);
  assert.equal(elements.localAdminRecoveryHelp.scrolled, true);
  assert.match(sessionMessage, /already provisioned; do not recreate or replace it/);
  assert.equal(signInButton.disabled, false);
  assert.match(html, /python scripts\/recover_local_paper_admin\.py/);

  const authenticatedElements = {
    username: new Element("vish"),
    password: new Element("correct-password-placeholder"),
    connectForm: new Element(),
    logout: new Element(),
  };
  const authenticatedConnection = { dot: new Element(), message: new Element() };
  const authenticatedButton = new Element();
  let signedOutMessage = "";
  const authenticatedConnect = new Function(
    "document", "connection", "appRequest", "text", "clearSession",
    "refreshSnapshot", "bearer", "sessionGeneration", "scheduleDashboardAutoRefresh",
    html.slice(start, end) + "; return connect;",
  )(
    {
      getElementById: id => authenticatedElements[id],
      querySelector: selector => selector === "#connectForm button" ? authenticatedButton : null,
    },
    { querySelector: selector => selector === ".dot" ? authenticatedConnection.dot : authenticatedConnection.message },
    async route => {
      assert.equal(route, "/session/login");
      return { data: { session_token: "opaque-test-session" } };
    },
    (element, message) => { element.textContent = message; },
    message => { signedOutMessage = message; },
    async () => { throw new Error("Application API request timed out after 20 seconds"); },
    "",
    0,
    () => {},
  );
  await authenticatedConnect();
  assert.equal(signedOutMessage, "", "overview timeout must not clear a valid login");
  assert.equal(authenticatedElements.connectForm.classList.contains("hidden"), true);
  assert.equal(authenticatedElements.logout.classList.contains("hidden"), false);
  assert.match(authenticatedConnection.message.textContent, /session retained/i);
  assert.match(authenticatedConnection.message.textContent, /Use Refresh to retry/);

  const requestSource = html.slice(requestStart, requestEnd);
  let clearedSession = "";
  const appRequest = new Function(
    "fetch", "applicationApiBase", "clearSession",
    "let bearer='test-session';" + requestSource + "; return appRequest;",
  )(
    async () => ({ ok: false, status: 401, json: async () => ({ data: { error: "authentication_required" } }) }),
    "http://127.0.0.1:8789",
    message => { clearedSession = message; },
  );
  await assert.rejects(appRequest("/strategies/configuration"), error => error.status === 401);
  assert.equal(clearedSession, "Session expired or revoked. Sign in again.");

  clearedSession = "";
  const permissionDeniedRequest = new Function(
    "fetch", "applicationApiBase", "clearSession",
    "let bearer='test-session';" + requestSource + "; return appRequest;",
  )(
    async () => ({ ok: false, status: 403, json: async () => ({ data: { error: "permission_denied" } }) }),
    "http://127.0.0.1:8789",
    message => { clearedSession = message; },
  );
  await assert.rejects(permissionDeniedRequest("/strategies/configuration"), error => error.status === 403);
  assert.equal(clearedSession, "", "a permission denial must not sign out a valid session");
  console.log("dashboard login recovery guidance smoke passed");
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
