"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const html = fs.readFileSync(
  path.join(root, "core", "monitoring", "dashboard.html"), "utf8",
);
const match = html.match(/async function refreshSnapshot\(\)\{[^\r\n]+\}/);
assert.ok(match, "the production snapshot refresh function exists");

function makeRefreshHarness(appRequest) {
  const connection = { querySelector: () => ({ className: "" }) };
  const metrics = { renderCount: 0, scheduleCount: 0 };
  const run = new Function(
    "appRequest", "connection", "text", "renderWorkspace",
    "scheduleDashboardAutoRefresh", "metrics",
    `let bearer="test-session",sessionGeneration=0,active="overview";`+
      `let snapshot=null,operatorSession=null,permissionSnapshot={},serverPermissions=[];`+
      `let snapshotRefreshInFlight=false;`+
      `const safeObject=value=>value&&typeof value==="object"?value:{};`+
      `${match[0]};return {refreshSnapshot,`+
      `setActive(value){active=value},invalidate(){sessionGeneration++;bearer=""},`+
      `state(){return {snapshot,operatorSession,permissionSnapshot,serverPermissions,`+
      `renderCount:metrics.renderCount,scheduleCount:metrics.scheduleCount,`+
      `bearer,sessionGeneration,active}}};`,
  )(
    appRequest,
    connection,
    () => {},
    () => { metrics.renderCount += 1; },
    () => { metrics.scheduleCount += 1; },
    metrics,
  );
  return run;
}

function makeAutoRefreshScheduleHarness({ active, hidden = false, bearer = "test-session" }) {
  const lines = html.split(/\r?\n/);
  const stop = lines.find(line => line.startsWith("function stopDashboardAutoRefresh()"));
  const schedule = lines.find(line => line.startsWith("function scheduleDashboardAutoRefresh()"));
  assert.ok(stop && schedule, "production auto-refresh scheduler functions exist");
  const state = { active, bearer, timerCount: 0, delay: null, cleared: [] };
  const run = new Function(
    "document", "setTimeout", "clearTimeout",
    "refreshSnapshot", "clearSession", "connection", "text", "state",
    "let dashboardPollTimer=null;const DASHBOARD_AUTO_REFRESH_MS=15000;" +
      "let active=state.active,bearer=state.bearer;" +
      stop + ";" + schedule + ";return {scheduleDashboardAutoRefresh," +
      "setActive(value){active=value},setBearer(value){bearer=value}};",
  )(
    { hidden },
    (_callback, delay) => { state.timerCount += 1; state.delay = delay; return state.timerCount; },
    id => state.cleared.push(id),
    async () => {},
    () => {},
    { querySelector: () => ({}) },
    () => {},
    state,
  );
  return { state, schedule: run.scheduleDashboardAutoRefresh };
}

function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}

async function main() {
  const gate = deferred();
  const requests = [];
  const delayed = async route => {
    requests.push(route);
    if (route === "/overview") return gate.promise;
    if (route === "/session") return { data: { application_role: "PAPER_ADMIN" } };
    return { data: { granted: ["workstation.read"] } };
  };
  const navigation = makeRefreshHarness(delayed);
  const pending = navigation.refreshSnapshot();
  await navigation.refreshSnapshot();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(requests, ["/session", "/permissions", "/overview"],
    "session identity and permissions load before the slower dashboard snapshot; overlapping refreshes are suppressed");
  navigation.setActive("strategies");
  gate.resolve({ data: { workspaces: { overview: { available: true } } }, response_at: "test-time" });
  await pending;
  assert.equal(navigation.state().snapshot.workspaces.overview.available, true,
    "completed response updates the current snapshot");
  assert.equal(navigation.state().renderCount, 1,
    "first snapshot response renders even when the workspace changed mid-flight, otherwise the new workspace sticks on the sign-in placeholder");

  // With a snapshot already loaded, a mid-flight workspace switch must
  // NOT rerender (form edits in the newly selected workspace survive).
  let gate2 = deferred();
  const delayed2 = async route => {
    if (route === "/overview") return gate2.promise;
    if (route === "/session") return { data: { application_role: "PAPER_ADMIN" } };
    return { data: { granted: ["workstation.read"] } };
  };
  const nav2 = makeRefreshHarness(delayed2);
  const firstLoad = nav2.refreshSnapshot();
  await new Promise(resolve => setImmediate(resolve));
  gate2.resolve({ data: { workspaces: { overview: { available: true } } }, response_at: "t1" });
  await firstLoad;
  assert.equal(nav2.state().renderCount, 1,
    "first load on the initiating workspace renders exactly once");
  gate2 = deferred();
  const secondLoad = nav2.refreshSnapshot();
  await new Promise(resolve => setImmediate(resolve));
  nav2.setActive("strategies");
  gate2.resolve({ data: { workspaces: { overview: { available: true } } }, response_at: "t2" });
  await secondLoad;
  assert.equal(nav2.state().renderCount, 1,
    "response does not rerender the newly selected settings workspace when a snapshot already existed");

  const logoutGate = deferred();
  const logoutRequests = [];
  const logout = makeRefreshHarness(async route => {
    logoutRequests.push(route);
    if (route === "/overview") return logoutGate.promise;
    if (route === "/session") return { data: { application_role: "PAPER_ADMIN" } };
    return { data: { granted: ["workstation.read"] } };
  });
  const logoutPending = logout.refreshSnapshot();
  logout.invalidate();
  logoutGate.resolve({ data: { workspaces: { overview: { available: true } } }, response_at: "stale" });
  await logoutPending;
  assert.deepEqual(logoutRequests, ["/session"],
    "session invalidation prevents subsequent requests with a stale token");
  assert.equal(logout.state().snapshot, null,
    "response from the cleared session is discarded");
  assert.equal(logout.state().renderCount, 0,
    "cleared session is not repopulated by a late response");

  const success = makeRefreshHarness(async route => {
    if (route === "/overview") return { data: { workspaces: { overview: { available: true } } }, response_at: "test-time" };
    if (route === "/session") return { data: { application_role: "PAPER_ADMIN" } };
    return { data: { granted: ["workstation.read"] } };
  });
  await success.refreshSnapshot();
  assert.equal(success.state().renderCount, 1,
    "refresh rerenders the workspace that initiated it");
  assert.deepEqual(success.state().serverPermissions, ["workstation.read"]);
  assert.equal(success.state().scheduleCount, 1,
    "refresh schedules the next bounded poll");
  for (const workspace of ["overview", "terminal", "market_data", "paper_account"]) {
    const scheduled = makeAutoRefreshScheduleHarness({ active: workspace });
    scheduled.schedule();
    assert.equal(scheduled.state.timerCount, 1, workspace + " receives a bounded refresh");
    assert.equal(scheduled.state.delay, 15000);
  }
  for (const workspace of ["strategies", "research"]) {
    const notScheduled = makeAutoRefreshScheduleHarness({ active: workspace });
    notScheduled.schedule();
    assert.equal(notScheduled.state.timerCount, 0,
      workspace + " does not receive unnecessary overview polling");
  }
  const hidden = makeAutoRefreshScheduleHarness({ active: "market_data", hidden: true });
  hidden.schedule();
  assert.equal(hidden.state.timerCount, 0, "hidden dashboard tabs do not poll");
  const signedOut = makeAutoRefreshScheduleHarness({ active: "market_data", bearer: "" });
  signedOut.schedule();
  assert.equal(signedOut.state.timerCount, 0, "signed-out dashboard does not poll");

  console.log("dashboard auto-refresh race smoke passed");
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
