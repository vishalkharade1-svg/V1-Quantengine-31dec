"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const downloads = [];
const objectUrls = [];
const revokedUrls = [];
const urlHarness = {
  createObjectURL(blob) { const url = "blob:diagnostic-" + (objectUrls.length + 1); objectUrls.push({ url, blob }); return url; },
  revokeObjectURL(url) { revokedUrls.push(url); },
};
class CaptureBlob { constructor(parts, options = {}) { this.parts = parts; this.type = options.type || ""; this.size = parts.reduce((total, part) => total + String(part).length, 0); } }
const html = fs.readFileSync(
  path.join(root, "core", "monitoring", "dashboard.html"), "utf8",
);
const start = html.indexOf("function compareDiagnosticMetrics(first,second){");
const end = html.indexOf("\nasync function renderDiagnosticBacktests", start);
assert.ok(start >= 0 && end > start, "comparison helper exists");
assert.ok(html.includes("Saved run configuration and provenance"));
assert.ok(html.includes("report.run_configuration"));
assert.ok(html.includes("report.reproducibility"));
assert.ok(html.includes("Add a local candle dataset"));
assert.ok(html.includes('appRequest("/research/datasets"'));
assert.ok(html.includes("dataset_json:datasetJson,confirm:true"));
assert.ok(html.includes("I have reviewed this local dataset"));
assert.ok(html.includes("Refresh failed:"));
assert.ok(html.includes("Immutable research candidate versions"));
assert.ok(html.includes("No imported 9A opportunity archive is available."));
assert.ok(html.includes("Required replay-only cost assumptions JSON"));
assert.ok(html.includes("execution_costs:costAssumptions"));
assert.ok(html.includes("Derive conditional BACKTEST opportunity archive"));
assert.ok(html.includes("let archives=[],availableExternalProviders=[]"));
assert.ok(html.includes("/research/opportunities/from-backtest"));
assert.ok(html.includes("not exchange events or a complete entry population"));
assert.ok(html.includes("function renderCandidateLineage(records,jobs,campaigns,host)"));
assert.ok(html.includes("async function renderResearchJobArchive()"));
assert.ok(html.includes('appRequest("/research/backtests/history/"+String(page)+"/"+encodeURIComponent(activeSearch)'));
assert.ok(html.includes("Searches current and archived job records."));
assert.ok(html.includes('input.setAttribute("aria-label",key+" ranking weight")'));
assert.ok(html.includes('evaluateWeights.textContent="Evaluate with these weights"'));
assert.ok(html.includes('appRequest("/research/ranking",{method:"POST"'));
assert.ok(html.includes('body:JSON.stringify({weights,min_trades:minimum})'));
assert.ok(html.includes("renderCandidateLineage(candidates,jobs,campaigns,candidatesRows)"));
assert.ok(html.includes("Full experiment lineage graph (research only)"));
assert.ok(html.includes('appRequest("/research/candidates/save"'));
assert.ok(html.includes("never registers or activates a production strategy."));
assert.ok(html.includes('["Parent candidate","parent_candidate_version_id"]'));
assert.ok(html.includes("Complete supported base strategy configuration"));
assert.ok(html.includes("Supported hypothesis template"));
assert.ok(html.includes("Add matching timeframe source pair"));
assert.ok(html.includes("Additional timeframe source pairs JSON"));
assert.ok(html.includes("hypothesisBody.timeframes=Object.keys(sourcePairs).sort()"));
assert.ok(html.includes("timeframe_sources:sourcePairs"));
assert.ok(html.includes('status.textContent="Bound "+timeframe+" to the selected candle'));
assert.ok(html.includes('appRequest("/research/templates")'));
assert.ok(html.includes("campaignVocabulary.supported_axes"));
assert.ok(html.includes("schema_axes_without_campaign_semantics"));
assert.ok(html.includes("no-op variations are not generated"));
assert.ok(html.includes("Volume, regime-label and SMA period/distance variations are research-only. Detector labels and indicator thresholds are not validated as predictive. Cost fields are hypothetical user assumptions, not venue-verified."));
assert.ok(html.includes("SMA mean-reversion and SMA band-reversal templates use rolling deviation bands and next-bar-open fills in research replay; no template is approved or activated."));
assert.ok(html.includes("SMA and ATR use candles through the decision bar."));
assert.ok(html.includes("function renderExpirySqueezeResearch()"));
assert.ok(html.includes('appRequest("/research/expiry-squeeze/journals")'));
assert.ok(html.includes('appRequest("/research/expiry-squeeze/evaluate"'));
assert.ok(html.includes('appRequest("/research/expiry-squeeze/evaluations")'));
assert.ok(html.includes("Persisted SENSEX research observations"));
assert.ok(html.includes("Unreadable or changed SENSEX research files"));
assert.ok(html.includes("observation persisted as "));
assert.ok(html.includes("No default thresholds are supplied."));
assert.ok(html.includes("source authenticity is not"));
assert.ok(html.includes('appRequest("/research/candidates/holdout"'));
assert.ok(html.includes("Candidate chronological holdout diagnostic"));
assert.ok(html.includes("independence NOT CERTIFIED"));
assert.ok(html.includes('appRequest("/research/candidates/validation-suite"'));
assert.ok(html.includes('appRequest("/research/candidates/validation-version"'));
assert.ok(html.includes("Save validation lineage version"));
assert.ok(html.includes("Add selected pair to validation suite"));
assert.ok(html.includes("Run multi-period validation suite"));
assert.ok(html.includes('appRequest("/research/holdout-reservations")'));
assert.ok(html.includes("One-use holdout reservations:"));
assert.ok(html.includes("strategy_parameters:JSON.parse(strategyParameters.value)"));
assert.match(html, /function tradeTimeUtc\(value\)/);
assert.match(html, /Entry time \(UTC\)/);
assert.match(html, /Exit time \(UTC\)/);
const tradeTimeStart = html.indexOf("function tradeTimeUtc(value){");
const tradeTimeEnd = html.indexOf("\n", tradeTimeStart);
const tradeTimeUtc = new Function(
  html.slice(tradeTimeStart, tradeTimeEnd) + "; return tradeTimeUtc;",
)();
assert.equal(tradeTimeUtc(1_700_000_000), "2023-11-14T22:13:20.000Z");
assert.equal(tradeTimeUtc(0), "UNKNOWN");
assert.equal(tradeTimeUtc("invalid"), "UNKNOWN");
for (const match of html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)) {
  if (match[1].trim()) new Function(match[1]);
}

const safeObject = value => value && typeof value === "object" ? value : {};
const helpers = new Function(
  "safeObject",
  html.slice(start, end) + "; return { compareDiagnosticMetrics, compareDiagnosticConfiguration };",
)(safeObject);
const compare = helpers.compareDiagnosticMetrics;
const compareConfiguration = helpers.compareDiagnosticConfiguration;
const configurationRows = compareConfiguration(
  { strategy_id: "strategy-a", selected_rr: "0.5:5", dataset_sha256: "a",
    start_timestamp: 1_700_000_000, software_environment: { python_version: "3.12.1" } },
  { strategy_id: "strategy-a", selected_rr: "0.5:10", dataset_sha256: "b",
    start_timestamp: 1_700_000_000, software_environment: { python_version: "3.12.2" } },
);
const bySetting = Object.fromEntries(configurationRows.map(row => [row.setting, row]));
assert.equal(bySetting.strategy_id.match, "SAME");
assert.equal(bySetting.selected_rr.match, "DIFFERS");
assert.equal(bySetting.dataset_sha256.match, "DIFFERS");
assert.equal(bySetting.start_timestamp.run_a, "2023-11-14T22:13:20.000Z");
assert.equal(bySetting.end_timestamp_exclusive.match, "UNKNOWN");
assert.equal(bySetting["environment.python_version"].match, "DIFFERS");
const costRows = compareConfiguration(
  { execution_assumptions: { slippage_bps: 0, commission_rate: 0.001 } },
  { execution_assumptions: { slippage_bps: 5, commission_rate: 0.001 } },
);
const costBySetting = Object.fromEntries(costRows.map(row => [row.setting, row]));
assert.equal(costBySetting["execution.slippage_bps"].match, "DIFFERS");
assert.equal(costBySetting["execution.commission_rate"].match, "SAME");
const rows = compare(
  { metrics: { net_profit: 10, count: 4, label: "same", infinite: Infinity, nan: NaN, only_a: 9 } },
  { metrics: { net_profit: 15, count: 2, label: "changed", infinite: Infinity, nan: NaN, only_b: 7 } },
);
assert.deepEqual(rows, [
  { metric: "net_profit", run_a: 10, run_b: 15, delta_b_minus_a: 5 },
  { metric: "count", run_a: 4, run_b: 2, delta_b_minus_a: -2 },
]);
assert.equal(JSON.stringify(rows).includes("pooled"), false);
assert.deepEqual(compare({ metrics: { metric: "12" } }, { metrics: { metric: 12 } }), []);
assert.deepEqual(compare({ metrics: { metric: 1 } }, { metrics: {} }), []);
assert.deepEqual(
  compare({ metrics: { metric: Number.MAX_VALUE } }, { metrics: { metric: -Number.MAX_VALUE } }),
  [{ metric: "metric", run_a: Number.MAX_VALUE, run_b: -Number.MAX_VALUE, delta_b_minus_a: null }],
  "overflowing arithmetic is not rendered as a finite delta",
);

(async () => {
class Element {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.style = {};
    this.listeners = {};
    this.attributes = {};
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.textContent = "";
  }
  append(...items) { this.children.push(...items); }
  appendChild(item) {
    this.children.push(item);
    if (this.tag === "select" && item.tag === "option" && !this.value) this.value = item.value;
    return item;
  }
  replaceChildren(...items) { this.children = items; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  async fire(name) { if (this.listeners[name]) await this.listeners[name](); }
  click() { downloads.push(this); }
}

const graphStart = html.indexOf("function renderCandidateLineage(records,jobs,campaigns,host){");
const graphEnd = html.indexOf("\nasync function renderHypothesisCampaigns", graphStart);
assert.ok(graphStart >= 0 && graphEnd > graphStart, "lineage graph renderer exists");
const renderGraph = new Function("document", html.slice(graphStart, graphEnd) + "; return renderCandidateLineage;")(
  { createElement: tag => new Element(tag) },
);
const graphHost = new Element("host");
renderGraph(
  [{ candidate_version_id: "candidate-1", lineage_type: "CANDIDATE_VARIATION", symbol: "BTCUSDT", timeframe: "1m", campaign_id: "campaign-1", variation_id: "variation-1", job_id: "job-1", result_sha256: "result-hash", metrics: { validation_report_sha256: "validation-hash", validation_classification: "DIAGNOSTIC", outcome_independence: "NOT_CERTIFIED" } }],
  [{ job_id: "job-1", campaign_id: "campaign-1", variation_id: "variation-1", status: "COMPLETED", result_sha256: "result-hash" }],
  [{ campaign_id: "campaign-1", hypothesis_id: "hypothesis-1", variations: [{ variation_id: "variation-1", fingerprint: "fingerprint-1" }] }],
  graphHost,
);
const graphText = (node) => [node.textContent, ...node.children.map(graphText)].join(" ");
const renderedGraph = graphText(graphHost);
for (const expected of ["HYPOTHESIS", "CAMPAIGN", "VARIATION", "JOB", "RESULT", "CANDIDATE_VARIATION", "VALIDATION", "generated variation", "executed variation", "persisted result", "saved from experiment", "validated by"]) {
  assert.ok(renderedGraph.includes(expected), `lineage graph includes ${expected}`);
}

const renderStart = html.indexOf("async function renderDiagnosticBacktests(datasets){");
const renderEnd = html.indexOf("\nfunction runtimePerformanceReports()", renderStart);
assert.ok(renderStart >= 0 && renderEnd > renderStart, "Research Lab renderer exists");
const renderHarness = new Function(
  "document", "workspace", "sectionNote", "display", "labeledField",
  "appRequest", "safeObject", "tradeTimeUtc", "tableCard", "performanceCurve", "drawdownCurve",
  "researchBacktestPoll", "setTimeout", "refreshSnapshot", "URL", "Blob",
  html.slice(start, end) + html.slice(renderStart, renderEnd) +
    "; return renderDiagnosticBacktests;",
);
const workspace = new Element("workspace");
const jobs = ["a", "b", "c"].map((job_id, index) => ({
  job_id, status: "COMPLETED", detail_available: true, strategy_id: "strategy-a",
  strategy_version: "1.0.0", policy_version: 2, dataset_name: "dataset-" + job_id,
  dataset_sha256: "a".repeat(64), dataset_status: "UNVERIFIED_LOCAL_CACHE",
  symbol: "BTCUSDT", timeframe: "1h", start_timestamp: 1_700_000_000,
  end_timestamp_exclusive: 1_700_003_600, software_environment: {
    capture_status: "DECLARED_INPUTS_ONLY", python_implementation: "CPython",
    python_version: "3.12.1", platform_system: "Windows", platform_release: "11",
    requirements_sha256: "b".repeat(64), build_manifest_sha256: "c".repeat(64),
  }, selected_rr: "0.5:20", created_at: `2026-12-0${index + 1}`,
  classification: "DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE",
  metrics: { net_profit: 100 + index, total_trades: 5 + index },
}));
let postCount = 0;
let submittedBody = null;
let importedBody = null;
let refreshCount = 0;
let savedConfigurationBody = null;
let configurationDeleteBody = null;
let configurationReadCount = 0;
let jobHistoryReadCount = 0;
let delayedReport = null;
let delayedHistory = null;
const diagnosticReport = {
  schema: "quantengine.diagnostic-backtest-result.v1", job_id: "a",
  classification: "DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE",
  metrics: { net_profit: 12, total_trades: 1 }, equity_curve: [],
  trades: [{ trade_id: "trade-1", strategy_id: "strategy-a", symbol: "BTCUSDT",
    direction: "LONG", entry_time: 1_700_000_000, exit_time: 1_700_003_600,
    entry: 100, initial_stop_loss: 90, stop_loss: 95, take_profit: 300,
    exit_price: 300, quantity: 1, pnl: 200, commission: 1, slippage: 0.5,
    funding: 0, exit_reason: "=SUM(1,1)", ambiguous: false, bars_held: 4 }],
  run_configuration: { strategy_id: "strategy-a", selected_rr: "0.5:10" },
  reproducibility: { status: "PARTIAL_CONFIGURATION_DATASET_AND_DECLARED_ENVIRONMENT",
    not_established: ["provider authenticity"] },
};
let savedConfigurationRows = [{
  configuration_id: "00000000-0000-4000-8000-000000000002",
  name: "Pinned morning replay", strategy_id: "strategy-a",
  strategy_version: "1.0.0", policy_version: 2, selected_rr: "0.5:20",
  dataset_sha256: "a".repeat(64), dataset_name: "dataset-a.json",
  symbol: "BTCUSDT", timeframe: "1h", start_timestamp: 1_700_000_000,
  end_timestamp_exclusive: 1_700_003_600,
}];
const render = renderHarness(
  { createElement: tag => new Element(tag), createTextNode: text => ({ tag: "text", textContent: text }) },
  workspace,
  text => Object.assign(new Element("p"), { textContent: text }),
  value => String(value ?? "—"),
  (label, control) => { const node = new Element("label"); node.append(control); return node; },
  async (route, options) => {
    if (route === "/research/datasets") {
      if (options && options.method === "POST") importedBody = JSON.parse(options.body);
      return { data: { name: "dataset-test.json", rows_declared: 2 } };
    }
    if (route === "/research/configurations") {
      if (options && options.method === "POST") {
        savedConfigurationBody = JSON.parse(options.body);
        return { data: { name: savedConfigurationBody.name,
          policy_version: 2, selected_rr: "0.5:20" } };
      }
      configurationReadCount += 1;
      return { data: { configurations: savedConfigurationRows } };
    }
    if (route === "/research/configurations/delete") {
      configurationDeleteBody = JSON.parse(options.body);
      savedConfigurationRows = [];
      return { data: { deleted: true } };
    }
    if (route.startsWith("/research/backtests/") && route.endsWith("/results")) {
      if (delayedReport && route.includes("/a/")) return delayedReport;
      return { data: diagnosticReport };
    }
    if (route === "/research/backtests" && !options && delayedHistory) {
      const pending = delayedHistory;
      delayedHistory = null;
      return pending;
    }
    assert.equal(route, "/research/backtests");
    if (options && options.method === "POST") {
      postCount += 1;
      submittedBody = JSON.parse(options.body);
      return { data: { job_id: "new-job" } };
    }
    jobHistoryReadCount += 1;
    return { data: {
      jobs,
      available_strategies: [{
        strategy_id: "strat_00000000000000000000000000000001",
        name: "InstitutionalPipeline",
        availability: "EXECUTABLE_DIAGNOSTIC_ONLY",
      }],
    } };
  },
  safeObject,
  tradeTimeUtc,
  (title, rows) => Object.assign(new Element("table"), { title, rows }),
  () => new Element("chart"),
  () => new Element("chart"),
  null,
  callback => callback(),
  async () => { refreshCount += 1; },
  urlHarness,
  CaptureBlob,
);
render([{ status: "UNVERIFIED_LOCAL_CACHE", sha256: "abc", timeframe: "1h", start_utc: "2026-01-01", end_utc: "2026-01-02" }]);
await new Promise(resolve => setImmediate(resolve));
function descendants(node) {
  return [node, ...(node.children || []).flatMap(child => child && child.children ? descendants(child) : [child])];
}
let nodes = descendants(workspace);
const refreshSetupsButton = nodes.find(node => node.tag === "button" &&
  node.textContent === "Refresh saved setups");
assert.ok(refreshSetupsButton, "saved setup catalog has an explicit refresh control");
const setupReadsBeforeRefresh = configurationReadCount;
await refreshSetupsButton.fire("click");
assert.equal(configurationReadCount, setupReadsBeforeRefresh + 1,
  "refreshing saved setups calls the real saved-configuration endpoint");
const refreshJobsButton = nodes.find(node => node.tag === "button" &&
  node.textContent === "Refresh job history");
assert.ok(refreshJobsButton, "diagnostic job history has an explicit refresh control");
const jobReadsBeforeRefresh = jobHistoryReadCount;
await refreshJobsButton.fire("click");
assert.equal(jobHistoryReadCount, jobReadsBeforeRefresh + 1,
  "refreshing job history calls the real diagnostic-job endpoint");
const strategySelect = nodes.find(node => node.tag === "select" &&
  node.attributes?.["aria-label"] === "Executable research strategy");
assert.ok(strategySelect, "Research Lab exposes backend executable strategy selection");
assert.equal(strategySelect.value, "strat_00000000000000000000000000000001");
assert.equal(strategySelect.children.length, 1, "metadata-only registrations are not offered as executable");
const checks = nodes.filter(node => node.tag === "input" && node.type === "checkbox" && node.listeners.change);
const comparisonChecks = checks.filter(node =>
  String(node.attributes?.["aria-label"] || "").startsWith("Include run "));
assert.equal(comparisonChecks.length, 3, "three completed runs are selectable");
const compareButton = nodes.find(node => node.tag === "button" && node.textContent === "Compare selected runs (2)");
assert.ok(compareButton && compareButton.disabled, "compare is disabled before selecting two runs");
comparisonChecks[0].checked = true;
await comparisonChecks[0].fire("change");
assert.equal(compareButton.disabled, true, "one selected run is insufficient");
comparisonChecks[1].checked = true;
await comparisonChecks[1].fire("change");
assert.equal(compareButton.disabled, false, "exactly two selected runs enable comparison");
assert.equal(comparisonChecks[2].disabled, true, "a third run cannot be selected");
await compareButton.fire("click");
nodes = descendants(workspace);
const configurationTable = nodes.find(node => node.tag === "table" && node.title === "Run configuration and provenance · independent");
assert.ok(configurationTable, "comparison shows configuration before metric deltas");
const configBySetting = Object.fromEntries(configurationTable.rows.map(row => [row.setting, row]));
assert.equal(configBySetting.selected_rr.match, "SAME");
assert.equal(configBySetting.dataset_sha256.match, "SAME");
assert.equal(configBySetting["environment.python_version"].match, "SAME");
const comparisonTable = nodes.find(node => node.tag === "table" && node.title === "Common finite numeric metrics · independent runs");
assert.ok(comparisonTable, "comparison renders the shared numeric metrics");
assert.equal(comparisonTable.rows[0].delta_b_minus_a, 1);
assert.ok(nodes.some(node => node.textContent.includes("no pooled totals")));
assert.equal(postCount, 0, "comparison does not start or rerun a backtest");

nodes = descendants(workspace);
assert.ok(nodes.some(node => node.textContent === "Saved diagnostic setups"));
assert.ok(nodes.some(node => node.textContent === "Pinned morning replay"));
const savedRunConfirmation = nodes.find(node => node.tag === "input" &&
  node.attributes?.["aria-label"] === "Confirm saved diagnostic run Pinned morning replay");
const savedRunButton = nodes.find(node => node.tag === "button" &&
  node.textContent === "Run saved setup");
assert.ok(savedRunConfirmation && savedRunButton && savedRunButton.disabled,
  "saved setup run requires a separate confirmation");
savedRunConfirmation.checked = true;
await savedRunConfirmation.fire("change");
await savedRunButton.fire("click");
assert.deepEqual(submittedBody, {
  configuration_id: "00000000-0000-4000-8000-000000000002", confirm: true,
});
const deleteConfirmation = nodes.find(node => node.tag === "input" &&
  node.attributes?.["aria-label"] === "Confirm saved setup deletion Pinned morning replay");
const deleteSetupButton = nodes.find(node => node.tag === "button" &&
  node.textContent === "Delete setup");
assert.ok(deleteConfirmation && deleteSetupButton && deleteSetupButton.disabled,
  "saved setup deletion requires a separate confirmation");
deleteConfirmation.checked = true;
await deleteConfirmation.fire("change");
await deleteSetupButton.fire("click");
assert.deepEqual(configurationDeleteBody, {
  configuration_id: "00000000-0000-4000-8000-000000000002", confirm: true,
});

const setupName = nodes.find(node => node.tag === "input" &&
  node.attributes?.["aria-label"] === "Saved diagnostic configuration name");
assert.ok(setupName, "saved setup name input exists");
setupName.value = "Unsubmitted draft";
await refreshSetupsButton.fire("click");
await refreshJobsButton.fire("click");
assert.ok(descendants(workspace).includes(setupName),
  "independent history refreshes do not replace the setup form");
assert.equal(setupName.value, "Unsubmitted draft",
  "unsaved setup input survives both independent refreshes");
const setupConfirmation = nodes.find(node => node.tag === "input" &&
  node.attributes?.["aria-label"] === "Confirm saving diagnostic configuration");
const saveSetupButton = nodes.find(node => node.tag === "button" &&
  node.textContent === "Save diagnostic setup");
assert.ok(setupName && setupConfirmation && saveSetupButton && saveSetupButton.disabled,
  "saving a named setup requires a separate confirmation");
setupName.value = "Smoke setup";
setupConfirmation.checked = true;
await setupConfirmation.fire("change");
await saveSetupButton.fire("click");
assert.equal(savedConfigurationBody.name, "Smoke setup");
assert.equal(savedConfigurationBody.strategy_id, strategySelect.value);
assert.equal(savedConfigurationBody.confirm, true);

const confirmation = nodes.find(node => node.tag === "input" && node.type === "checkbox" &&
  node.attributes?.["aria-label"] === "Confirm diagnostic-only backtest");
assert.ok(confirmation, "diagnostic confirmation control is present");
confirmation.checked = true;
const runButton = nodes.find(node => node.tag === "button" && node.textContent === "Run diagnostic backtest");
assert.ok(runButton, "diagnostic backtest action is available");
await runButton.fire("click");
assert.equal(postCount, 2, "one saved run and one direct diagnostic replay were submitted");
assert.equal(submittedBody.strategy_id, strategySelect.value,
  "the selected backend strategy ID is submitted with the replay request");
const fileInput = nodes.find(node => node.tag === "input" &&
  node.attributes?.["aria-label"] === "Local gate-a-raw-v1 dataset file");
const importConfirmation = nodes.find(node => node.tag === "input" &&
  node.attributes?.["aria-label"] === "Confirm local dataset source review");
const importButton = nodes.find(node => node.tag === "button" &&
  node.textContent === "Validate and add dataset");
assert.ok(fileInput && importConfirmation && importButton,
  "Research Lab exposes the local dataset import controls");
fileInput.files = [{ size: 20, text: async () => '{"schema_version":"gate-a-raw-v1"}' }];
importConfirmation.checked = true;
const refreshBeforeImport = refreshCount;
await importButton.fire("click");
assert.deepEqual(importedBody, {
  dataset_json: '{"schema_version":"gate-a-raw-v1"}', confirm: true,
});
assert.equal(refreshCount, refreshBeforeImport + 1,
  "the Research Lab catalog refreshes after import");

nodes = descendants(workspace);
const detailButton = nodes.find(node => node.tag === "button" &&
  node.textContent === "View trade detail and equity");
assert.ok(detailButton, "completed detailed runs expose the saved result viewer");
await detailButton.fire("click");
await detailButton.fire("click");
nodes = descendants(workspace);
assert.equal(nodes.filter(node => node.textContent === "Export full diagnostic report as JSON").length, 1,
  "opening the same report replaces the previous report");
await refreshJobsButton.fire("click");
nodes = descendants(workspace);
assert.equal(nodes.filter(node => node.textContent === "Export full diagnostic report as JSON").length, 1,
  "refreshing job history preserves the open report");
let resolveReport;
delayedReport = new Promise(resolve => { resolveReport = resolve; });
const slowerReport = detailButton.fire("click");
const secondDetailButton = nodes.filter(node => node.textContent === "View trade detail and equity")[1];
assert.ok(secondDetailButton);
await secondDetailButton.fire("click");
resolveReport({ data: { ...diagnosticReport, classification: "STALE_REPORT" } });
await slowerReport;
assert.equal(descendants(workspace).filter(node => node.textContent === "Export full diagnostic report as JSON").length, 1,
  "a late report response cannot append a second report");
delayedReport = null;
await detailButton.fire("click");
let resolveHistory;
delayedHistory = new Promise(resolve => { resolveHistory = resolve; });
const slowerHistory = refreshJobsButton.fire("click");
await refreshJobsButton.fire("click");
resolveHistory({ data: { jobs: [] } });
await slowerHistory;
assert.ok(descendants(workspace).some(node => node.textContent === "Export full diagnostic report as JSON"),
  "an older history response cannot clear the current report");
nodes = descendants(workspace);
const csvButton = nodes.find(node => node.tag === "button" &&
  node.textContent === "Export trade rows as CSV");
const jsonButton = nodes.find(node => node.tag === "button" &&
  node.textContent === "Export full diagnostic report as JSON");
assert.ok(csvButton && jsonButton, "both detail export formats are available");
await csvButton.fire("click");
assert.equal(downloads.length, 1, "CSV export triggers a browser download");
assert.equal(downloads[0].download, "quantengine-diagnostic-trades-a.csv");
const csvBlob = objectUrls[0].blob;
assert.equal(csvBlob.type, "text/csv;charset=utf-8");
assert.ok(csvBlob.parts[0].includes("'=SUM(1,1)"),
  "CSV export neutralizes formula-like text");
await jsonButton.fire("click");
assert.equal(downloads.length, 2, "JSON export triggers a browser download");
assert.equal(downloads[1].download, "quantengine-diagnostic-report-a.json");
const jsonBlob = objectUrls[1].blob;
assert.equal(jsonBlob.type, "application/json;charset=utf-8");
assert.equal(JSON.parse(jsonBlob.parts[0]).run_configuration.selected_rr, "0.5:10");
assert.deepEqual(revokedUrls, ["blob:diagnostic-1", "blob:diagnostic-2"],
  "temporary download URLs are released");
console.log("dashboard research comparison and export smoke passed");
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
