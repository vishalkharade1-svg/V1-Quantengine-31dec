# Local PAPER Workstation UI Upgrade

**Date:** 2026-11-28

**Status:** PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE ESTABLISHED.

## Scope and screenshot evidence

The supplied SNAPS.zip was inspected as user-provided evidence. Its four
screenshots show an authenticated local workstation, a RUNNING lifecycle
snapshot, BTCUSDT and ETHUSDT subscriptions, BTCUSDT reconnecting with zero
visible received events, no visible positions or completed trades, and the
17-record capability inventory. The screenshots also show large JSON panels
and clipped capability text. They are not a fresh measurement of runtime
health and do not establish strategy execution.

## Repository and preservation

The authentic checkout was C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT,
branch codex/production-hardening-next, HEAD
501014b59ce2d325846eb751ea2d407a42f5a49f. The targeted pre-edit preservation
snapshot is C:\Users\Admin\Projects\quantengine-workstation-ui-20261128-014727.
Its saved baseline used git status --short: 0 staged, 101 modified tracked,
and 35 untracked status entries (directories are collapsed by Git).

At closeout, git status --short has the same 136 entries and categories. With
--untracked-files=all, the final status contains 0 staged, 101 modified
tracked paths, 144 untracked files, 0 deleted, and 0 renamed paths. The new
report is inside an already-untracked docs/production directory. No baseline
status entry disappeared. Hash comparisons for the six snapshotted files
show only the intended task edits to the manifest, dashboard, workstation
module, workstation test, run guide, and workstation contract.

## Changes

- Replaced JSON-first Overview and Market Intelligence views with status
  cards, instrument feed cards, counters, event timestamps, reconnect status,
  positions/trade counts, and a recent-recorded-activity empty state.
- Recent activity combines only visible lifecycle events, order-intent
  snapshots, rejection/unresolved records, trade-open/close snapshots, and
  runtime errors. Strategy signal history is not exposed by this API.
- The feed summary is derived from per-instrument subscription evidence and
  reports reconnecting/zero-event conditions as a warning. It does not use
  monitoring API connectivity or the aggregated fresh field as a substitute
  for feed health.
- Account values are labelled as runtime-reported. Currency and reconciliation
  are not inferred when the snapshot does not expose them.
- Strategy, Research, Performance, Risk, Data, Audit, Operations, and
  Capability workspaces now use structured summaries, tables, empty states,
  or expandable developer details. Equity and derived drawdown charts render
  only from the canonical completed-trade equity curve. Research and
  unsupported data remain unavailable rather than receiving fabricated charts.
- The existing 17 capability records retain their old status field and now
  expose four separate fields: implementation, verification,
  runtime_availability, and data_readiness, with evidence text for the latter.
- The dashboard also has a compatibility mapping for a server process that
  still returns the previous capability schema. It derives conservative
  display dimensions from the legacy status and visible feed counters.
- The local launch guide now sets and displays the monitoring token before
  launching the process, which makes the token available for the dashboard
  connection form.

## Data and safety boundaries

The monitoring server, bearer-token requirement, GET-only API, local PAPER
mode, strategy policy, broker controls, and runtime execution behavior were
not changed. No prices, trades, candles, option data, or performance series
were synthesized. No candle timestamp or completeness history is shown when
the current API does not expose it. A RUNNING runtime and received market
events do not prove strategy execution or valid admitted candles.

The capability data-readiness dimension is intentionally conservative:
zero received events is EMPTY; previously received events combined with a
degraded subscription is STALE; unavailable evidence is UNKNOWN; and unwired
sources are UNSUPPORTED. These labels describe this monitoring snapshot only.

## Validation

- Python syntax check with python -B — passed.
- Node parsed the dashboard inline JavaScript using new Function(...) —
  passed; 10 workspace IDs found.
- A DOM-mock render smoke check rendered all 10 workspaces against an isolated
  synthetic API fixture. This checks renderer execution only, not browser
  layout or real runtime values.
- A direct synthetic capability mapping check — passed; 17 records, a
  reconnecting subscription with zero events maps to EMPTY, research remains
  UNSUPPORTED, and live execution remains DISABLED.
- python scripts/generate_manifest.py --write BUILD_MANIFEST.sha256 wrote
  2,827 entries; python scripts/generate_manifest.py --verify --strict
  returned MANIFEST_PASS (0 problems).
- python -m pytest tests/test_paper_workstation_readonly.py -q ran in a
  disposable copy at
  C:\Users\Admin\Projects\quantengine-workstation-validation-20261128-020000:
  8 passed, 0 failed, exit 0. The copy's session guard reported 2,826 covered
  files, no starting mismatches, no restores, and no test-added files. Pytest
  was not run in the dirty source checkout because its session guard restores
  manifest-covered files.
- No browser session was restarted and no post-change screenshots were
  captured. Reloading the dashboard shell reads the updated HTML; restarting
  the PAPER process is needed for its API process to emit the new explicit
  capability fields and readiness reasons.
- git -c core.autocrlf=false diff --check -- BUILD_MANIFEST.sha256
  core/monitoring/dashboard.html returned exit 0. A separate changed-file
  whitespace and local Markdown link check passed for the six source, test,
  and documentation files.
- The canonical manifest contains 2,827 entries and strict verification
  returned MANIFEST_PASS (0 problems).

## Remaining gaps

- No durable candle-series endpoint is available. Market Intelligence now
  charts only the bounded volatile processed-candle rows already present in
  the authenticated runtime snapshot; this does not provide a durable series
  or certify complete interval delivery.
- No confirmatory research result, option-chain, or backup-health service is
  connected. Local diagnostic backtesting remains a separate unverified
  local-cache workflow. Operator-auth audit metadata is connected only to the
  authenticated local `security.read` view.
- The existing API does not prove exchange-session correctness, complete
  market-data delivery, or account reconciliation.
- Strategy signal history and complete strategy configuration audit history
  are not exposed to this monitoring endpoint.
- Only the four user-supplied screenshots were reviewed. New screenshots of
  all ten workspaces remain outstanding.
- The local PAPER process was left running; refreshing its browser page alone
  displays compatibility-derived dimensions, while the explicit backend
  evidence fields appear after a process restart.

## Files changed for this UI task

- core/monitoring/dashboard.html
- core/monitoring/paper_workstation.py
- tests/test_paper_workstation_readonly.py
- docs/production/LOCAL_PAPER_LAPTOP_RUN_GUIDE.md
- docs/production/LOCAL_PAPER_WORKSTATION_CONTRACT.md
- BUILD_MANIFEST.sha256
- This report

No strategy, risk, execution, broker, or research artifact files were changed
for this UI task. No commit or push was made.

### Volatile processed-candle chart continuation — 2026-12-01

Market Intelligence now renders a responsive SVG candlestick chart using only
the existing PAPER runtime's bounded `processed_closed_candles` snapshot. The
chart retains the exact-value table, filters non-finite and inconsistent OHLC
rows, and draws no more than 120 bars per instrument. It identifies the data as
volatile and separates freshness-gate configuration from source trust. No
durable history, missing-interval completeness, provider authenticity, session
correctness, OOS independence, or profitability is implied. No runtime,
strategy, risk, broker, or research-artifact behavior changed.

Validation in the disposable checkout
`C:\Users\Admin\Projects\quantengine-local-platform-validation-20261201`:

- `node tests/dashboard_candle_chart_smoke.js` — exit 0; passed in 0.103
  seconds. It parses the dashboard inline JavaScript and checks valid-row
  rendering, the 120-bar bound, accessibility labels, malformed/open-row
  exclusion, negative-price acceptance, disclosures, and the empty state.
- The actual authenticated browser and running PAPER feed were not started or
  visually reviewed for this change.

### Operator authentication audit integration — 2026-12-01

Audit & Evidence calls the existing `/security` GET endpoint only when the
server-provided permission list includes `security.read`. The UI displays at
most 100 event-metadata rows and explicitly omits `details_json`; users without
the permission see a restricted state and cause no audit API request. The
Capability Map reflects permission-dependent availability. Existing API tests
already covered admin access, resolver denial, and removal of `details_json`;
the focused regression group adds capability-state checks.

No authentication policy, role mapping, audit schema, lifecycle ownership, or
execution behavior changed. The browser was not started for this continuation.

Validation in the disposable checkout
`C:\Users\Admin\Projects\quantengine-local-platform-validation-20261201`:

- `python -B -m unittest tests.test_paper_workstation_readonly tests.test_workstation_application_api_phase1 -v` — exit 0; 26 passed, 0 failed in 25.097 seconds. This includes server-side admin capability availability, resolver capability withholding, and the existing `/security` response omission of `details_json`.
- `node tests/dashboard_security_audit_smoke.js` — exit 0; passed in 0.126 seconds. Unauthorized rendering makes no request; the authorized rendering maps only allowlisted fields and displays no more than 100 recent events.
- `node tests/dashboard_candle_chart_smoke.js` — exit 0; passed in 0.110 seconds.
- No browser or application process was started, and no live route was exercised.

The first Python run also executed 26 tests but failed one newly added
capability assertion because the expected limitation phrase did not exactly
match the documented capability text. The assertion was aligned to the
existing exact wording; the rerun above passed. No production code was changed
to address that assertion mismatch.

## Responsive layout repair continuation

The live 1366-pixel-wide browser view reproduced the reported card collapse.
The Overview appends `.status-grid` and `.instrument-grid` containers directly
inside `#workspace`, which is itself a twelve-column CSS grid. Those container
elements had no `grid-column` span class, so the outer grid placed each wrapper
in a single narrow track. Their inner grids then correctly divided that narrow
track, producing character-by-character wrapping and unused space to the right.

The dashboard stylesheet now makes the dynamic status and instrument grids,
top-level status cards, section notes, and expandable developer details span
the workspace width. Responsive `auto-fit` minimums control the inner card
widths, grid descendants may shrink safely, long feed errors wrap within their
own cards, and tables retain their own horizontal scroll containers. The
existing sidebar, ten workspaces, and dark navy visual identity are preserved.

The capability pill classifier now uses exact status values. `UNVERIFIED`,
`EMPTY`, `PLANNED`, `DISABLED`, and `UNSUPPORTED` remain neutral; `PARTIAL`,
`INCOMPLETE`, and degraded feed states are amber; only explicit verified or
healthy states are green; error, failure, and blocked states are red. This
prevents substring matches from coloring `UNVERIFIED` or `UNAVAILABLE` green.

Verification for this continuation reproduced the collapsed Overview in the
already-open PAPER browser at 100% zoom before the edit. After the edit, the
page was reloaded and a fresh screenshot showed the updated Overview shell and
full-width connection panel at 100%; the memory-only token cleared as designed,
so authenticated runtime cards were not available for post-edit visual review.
A 125% browser zoom check (a narrower CSS viewport on the same 1366-pixel
screen) showed no sidebar overlap or whole-page horizontal overflow. That view
also had no authenticated data. Therefore the actual data-backed KPI, feed,
strategy, Data Centre, and Capability Map cards still need a visual check after
the owner reconnects the local token. The CSS/JS source checks and focused
read-only workstation tests are reported in the current task closeout. No
backend, strategy, risk, lifecycle, authentication, or execution behavior was
changed.

## Narrow viewport follow-up

The authenticated Capability Map was inspected at 100% and 125% browser zoom.
At 150% and 200% zoom, representing progressively narrower CSS viewports on
the same display, the 200% view exposed a separate page-width overflow in the
header's token connection row. The mobile breakpoint now allows the header,
actions, connection panel, and input to shrink and wrap within the viewport.
The final narrow-shell screenshot was captured after reload, which cleared
the memory-only monitoring token. Existing authenticated checks at
100% confirmed the fixed Overview KPI grid, two readable instrument cards,
Strategy Lab status, Data Centre feed cards, and Capability Map status colors.

## Final narrow viewport verification

After the additional mobile width constraints, the live dashboard was reloaded
at 200% browser zoom. The document-level horizontal scrollbar is gone; the
workspace fits the viewport. The navigation keeps its own horizontal scroll
area so all ten destinations remain reachable without widening the page. The
connection panel and its input fit the available width. This final screenshot
was unauthenticated because reload clears the token held in page memory; the
previous authenticated 100% and 125% screenshots remain the evidence for
runtime-backed cards. The PAPER process was not restarted or otherwise changed.

## Additional live-browser evidence reconciliation

This continuation supersedes the earlier validation note that said no fresh
post-change screenshots had been captured. At 100% zoom, live browser
screenshots were reviewed for Overview, Market Intelligence, Strategy Lab,
Data Centre, and Capability Map. Those views showed readable cards and the
expected conservative feed/status labels. A 125% zoom check showed no
sidebar overlap or page-level horizontal overflow. The 200% check and final
unauthenticated screenshot are recorded above. Screenshots were inspected in
the desktop session and were not saved as image files in the repository.

The remaining two workspaces (Audit & Evidence and System Operations) were not visually reviewed with authenticated
runtime data during this continuation. Their renderer functions were covered
by the earlier synthetic ten-workspace smoke check; that is not a substitute
for connected browser screenshots. The latest browser state is disconnected
until the operator enters the local monitoring token again.

## Premium terminal continuation

The shared application shell now keeps the desktop navigation visible while
the workspace scrolls, and keeps the global context header available during
long pages. The shell uses the existing navy, charcoal, blue, cyan, green,
amber, red, and neutral status palette with compact type, tabular numerals,
focus outlines, and smaller panel radii. Narrow-screen behavior continues to
use the existing responsive navigation and wrapping controls.

The global connection line now labels the timestamp as the last successful
refresh. Capability Map now has a status-category filter built from statuses
actually present in the returned records; its search covers the complete
capability/evidence record. All 17 capability records and the four distinct
implementation, verification, runtime-availability, and data-readiness
dimensions remain visible. Overview's zero open-position and completed-trade
counts are neutral informational values and are not presented as performance
success.

The existing ten workspace renderers remain specialized to the available API
evidence: Overview and Market focus on runtime/feed status; Strategy and Risk
on strategy/position snapshots; Research and Performance distinguish missing
research data from zero results; Data focuses on subscriptions and data
readiness; Audit and Operations expose read-only lifecycle/health evidence;
Capability Map retains its evidence dimensions and expandable records. No
market candles, research outputs, option-chain data, or operational health are
fabricated. No monitoring endpoints, authentication rules, or execution
behavior were changed.

This continuation has not captured new authenticated browser screenshots.
The local workstation API was listening on loopback at inspection time, but
the desktop browser automation surface was unavailable in this session and
the page-held monitoring token must not be extracted or reused. Consequently,
the latest shell and filter changes are source-validated, not visually
verified in the running browser. Authenticated screenshots for all ten views
at 1366 × 768 and a narrow viewport remain outstanding. Prior screenshot
observations remain limited to the views and viewport checks recorded above.

### Continuation verification record — 2026-11-28

- Repository remained on `codex/production-hardening-next` at
  `501014b59ce2d325846eb751ea2d407a42f5a49f`.
- `node -e '…extract inline script…; new Function(script)'` — exit 0; inline
  dashboard JavaScript parsed successfully. No browser rendering was implied.
- `python scripts/generate_manifest.py --write BUILD_MANIFEST.sha256` — exit
  0; canonical generator wrote 2,827 entries.
- `python scripts/generate_manifest.py --verify --strict` — exit 0;
  `MANIFEST_PASS (0 problems)`.
- `git -c core.autocrlf=false diff --check -- BUILD_MANIFEST.sha256
  core/monitoring/dashboard.html` — exit 0.
- Whole-tree `git diff --check` — exit 2 with 7,196 diagnostics across the
  already-dirty worktree, beginning in unrelated `core/live/broker_engine.py`.
  These were not changed for this UI continuation. The scoped dashboard and
  manifest check above is clean; the global worktree check is not clean.
- Local Markdown link scan on this report — 0 links and 0 broken local links;
  trailing-whitespace scan — 0 lines.
- No pytest command was run during this continuation. The earlier recorded
  8-pass workstation test predates the current shell/capability polish and is
  inherited evidence only, not validation of these latest edits.
- Snapshot path:
  `C:\Users\Admin\Projects\quantengine-premium-terminal-preservation-20261128`.
  Its status inventory has 245 entries; final inventory also has 245, with no
  added, missing, or status-code-changed paths. Final counts are 0 staged,
  101 modified tracked paths, 144 untracked files, and 0 deletions. The
  dashboard, this report, and manifest hashes differ from their pre-edit
  snapshot copies as intended; other repository files were not written by
  this continuation.

No application backend, trading behavior, policy, credentials, or frozen
research artifact was changed. No commit or push was made. This UI work does
not change the project status: PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE
ESTABLISHED.

### Authenticated browser verification continuation — 2026-11-28

The actual local dashboard at `http://127.0.0.1:8788/dashboard` was inspected
in Edge with its existing authenticated page session. The browser was placed
in full-screen at 100% zoom, producing 1366 × 768 screenshots. All ten live
workspaces were captured in the conversation: Overview, Market Intelligence,
Strategy Lab, Research Lab, Performance Analytics, Risk Centre, Data Centre,
Audit & Evidence, System Operations, and Capability Map. These are screenshots
of the running application and connected runtime snapshot, not the earlier
design concept. No screenshot payload or token value was written to disk; the
token remained masked in the UI.

Responsive inspection used the same browser at 125%, 150%, 175%, and 200%
zoom. At 200%, the shell switches to horizontally scrollable navigation and
the page itself remains within the viewport. At 150% and 175%, the header
wraps and controls remain visible without page-level horizontal overflow. The
browser was returned to 100% zoom and the original Audit & Evidence workspace
was restored afterward.

The connected API evidence shown in those screenshots included a running
lifecycle snapshot, reconnecting BTCUSDT and ETHUSDT subscriptions with zero
received events, no registered strategy rows, no open positions or completed
trades, and unavailable research/operations details. These are observations
of that snapshot only and do not establish feed health, strategy execution,
or operational health.

After those screenshots, the Research Lab source was refined to make its
unavailable state more useful by explicitly listing the research evidence
categories not exposed by this monitoring API. This update does not add
research data. The already-connected browser page was deliberately not
reloaded after this source edit because reload clears its in-memory monitoring
token; therefore the latest Research empty-state refinement has source-level
validation but no live-browser screenshot yet. Its fresh JavaScript syntax
check and manifest verification are recorded in the continuation closeout.

### Unified workstation increment — 2026-11-29

Added first-class **Trading Terminal**, **PAPER Account**, and **Exchange Connections** views while retaining the existing ten monitoring workspaces. These pages use the current authenticated `/api/workstation` snapshot only:

- Trading Terminal shows observed subscription state, order-intent snapshots, and open positions. The local monitoring API does not expose a signal feed or authenticated order submission, so the page has no preview, submit, fill, cancel, or execution controls.
- PAPER Account shows only runtime-reported instrument account values. The workstation does not expose an authoritative append-only virtual-capital ledger, reservation reconciliation, or deposit/withdrawal operations; the page states these limits directly.
- Exchange Connections shows subscription observations only. Credential entry and exchange authentication remain unavailable; live broker connectivity is marked blocked.

The capability catalogue now contains 20 records, including the read-only terminal and account summary capabilities and the blocked exchange credential-management capability. The catalogue describes availability and limitations; it does not establish an end-to-end PAPER trading loop.

Changed in this increment: `core/monitoring/dashboard.html`, `core/monitoring/paper_workstation.py`, and `tests/test_paper_workstation_readonly.py`. A focused shell test assertion was updated from ten to thirteen workspace entry points and now checks that the new screens state their safety boundaries. No backend order, account, credential, strategy, risk, portfolio, or lifecycle behavior was changed. Two focused unittest cases were executed with `python -B -m unittest tests.test_paper_workstation_readonly.TestPaperWorkstationReadOnly.test_static_shell_has_thirteen_workspaces_and_no_persistent_token_storage tests.test_paper_workstation_readonly.TestPaperWorkstationReadOnly.test_mutation_methods_are_rejected -v`: 2 passed, 0 failed, exit 0, 1.695 seconds. The tests use an ephemeral loopback test server and dummy engine; they do not start the QuantEngine runtime. The build manifest was left untouched under the prompt's preservation rule, so strict verification reports four hash mismatches for the four files changed in this increment. Static JavaScript/Python parsing and a direct capability-catalogue check also passed.

This is a read-only UI integration increment, not completion of the unified application. A separate authenticated application API and real market-data-to-simulated-fill integration remain unavailable. No real or simulated order was submitted by these views.

### Authenticated market and signal snapshots — 2026-12-01

The local authenticated workstation now includes current PAPER pipeline signal
snapshots through the role-protected `/signals` read route. The Trading
Terminal renders candidate identity, direction, setup lifecycle, and available
entry/stop/target values from that backend snapshot. These are short-lived
current values, not a durable signal history, and they do not authorize or
submit an order. Empty signal data is reported as unavailable when no runtime
is active. The same route includes at most 25 latest in-memory decision
rejections per instrument, with the available direction, reasons, and candidate
geometry. The UI labels them as diagnostic snapshots, not a persisted or
complete rejection history.

Market snapshots and signals are serialized from engine-owned runtime
pipelines because the public detached runtime view intentionally omits mutable
pipeline handles. Only JSON-safe values cross the monitoring boundary; runtime
and candidate objects are not returned. The data workspace also shows the
last local receipt time for a closed-candle delivery, the runtime freshness
gate setting, rejected-candle count, and processed-bar count. Receipt time is
not the provider candle timestamp. The Market Intelligence and Trading
Terminal now show up to 120 closed candles per active instrument that completed
the PAPER processing path. This is a bounded in-memory view, not a durable
history; its freshness-gate indicator does not certify provider authenticity.

Focused validation in the disposable local-platform checkout covers current
signal and market snapshot serialization, role-protected signal-route
availability, dashboard rendering source, and existing workstation boundary
tests. This does not establish verified provider identity, exchange session
continuity, market-data authenticity, strategy activation, trade submission,
or a complete PAPER fill lifecycle.

### Audit evidence filters — 2026-11-29

Added client-side filters to the Audit & Evidence timeline for date range, runtime, event type, and free-text search over the currently loaded snapshot. Rows without valid timestamps do not match a date-bounded search. The view explicitly reports operator attribution as unavailable because the lifecycle snapshot lacks that field. This does not change retention, query scope, server authorization, or lifecycle state.

### Focused verification — 2026-11-29

- `python -B -m unittest tests.test_paper_workstation_readonly.TestPaperWorkstationReadOnly.test_static_shell_has_thirteen_workspaces_and_no_persistent_token_storage tests.test_paper_workstation_readonly.TestPaperWorkstationReadOnly.test_mutation_methods_are_rejected -v` — exit 0; 2 passed, 0 failed; 1.132 seconds. This exercises the static shell and confirms POST mutation is rejected by the dedicated workstation server; it does not exercise trading or the application runtime.
- Inline JavaScript syntax check — passed. Python 3.12.10 syntax check for the monitoring module and focused test — passed. Direct capability catalogue check — 20 entries.
- Scoped `git diff --check` — passed. Local Markdown link/whitespace validation on the contract and UI report — 0 broken links and 0 trailing whitespace.
- `python scripts/generate_manifest.py --verify --strict` — exit 1, `MANIFEST_FAIL (5 problems)`: dashboard, workstation catalogue, contract, UI report, and focused workstation test hashes differ from the preserved manifest. The manifest was not refreshed because this prompt forbids overwriting manifests.
- No full pytest suite was run. No QuantEngine runtime, browser, feed, broker, or exchange session was started by this increment.

### Authenticated application API continuation — 2026-11-29

Implemented an opt-in, separate local application API at
`/api/workstation/v1/` for the dashboard's operator login and role-filtered
read views. The legacy monitoring surface remains bearer-authenticated and
GET-only. The API binds to IPv4 loopback, defaults to port 8789, requires an
explicitly provisioned operator-auth database, and does not expose economic
mutation routes. Credentials and session tokens are not printed or persisted
by the dashboard. Details and the route/role inventory are in
`WORKSTATION_APPLICATION_API_PHASE1.md`.

Fresh isolated-unit evidence on 2026-11-29:

- `python -B -m unittest tests.test_paper_workstation_readonly tests.test_workstation_application_api_phase1 -v` — exit 0; 17 passed, 0 failed; unittest duration 23.828 seconds. Tests use temporary SQLite stores, ephemeral loopback servers, and dummy runtime objects.
- `python -B -m unittest tests.test_api_server_9pf.TestAuthentication tests.test_api_server_9pf.TestControlEndpoints -v` — exit 0; 11 passed, 0 failed; unittest duration 3.420 seconds. These legacy API tests use test doubles.
- Scoped `git diff --check` on the workstation implementation and documentation files passed. Python AST parsing passed for nine changed Python files, and the dashboard inline JavaScript syntax check passed.
- `python scripts/generate_manifest.py --verify --strict` — exit 1, `MANIFEST_FAIL (14 problems)`: four newly added files are uncovered and ten tracked manifest entries mismatch. The manifest was deliberately not rewritten.

The pre-edit preservation snapshot for this continuation is
`C:\Users\Admin\Projects\quantengine-phase1-api-preservation-20261129`.
This continuation was source and test validated only; it did not start the
real runtime, a browser, market feeds, or broker connections. The application
API remains disabled by default and PAPER / RESEARCH ONLY — LIVE NO-GO.

### Research archive inventory continuation — 2026-11-29

The Research Lab now exposes a metadata-only inventory of top-level JSON/JSONL files in `research/results`: filename, byte size, filesystem modification time, SHA-256, and `UNVERIFIED_ARCHIVE` status. It does not return file contents or present archive entries as current experiment runs. It does not validate source authenticity, dataset lineage, reproducibility, OOS independence, or result correctness. The API response preserves explicit NOT VERIFIED states for those capabilities. No research artifact is written or regenerated.

The source-level inventory test uses a temporary directory and confirms the response contains metadata and a byte hash without returning JSON contents. This change has not been visually inspected in the authenticated browser. The list is limited to file metadata; no research metrics or profitability claims are made.
### Trading Terminal PAPER controls - 2026-12-16

The authenticated Trading Terminal now loads the built-in strategy's current
evaluation and entry-control state from the backend and exposes the existing
explicit start/stop evaluation and arm/disarm actions in the same workspace as
signals and positions. Evaluation remains separate from entry arming. The UI
displays the effective selected target and current gate state, provides a link
to Strategy Lab when registration or policy configuration is needed, and does
not create manual orders. Backend permission checks, confirmations, policy,
capital, and verified-contract gates remain authoritative. This improves
operator navigation; it does not establish trade admission or permit live
execution.
The Terminal also lists other registered strategy definitions returned by the
authenticated configuration API. Each card is keyed by stable strategy ID and
shows its definition version, selected target, evaluation mode, entry-arm state,
and active-runtime availability from the backend. Cards reuse the existing
strategy-ID-scoped control route; strategies without a matching active PAPER
runtime remain unavailable. No strategy is selected from display name or
instrument symbol.
The control summaries report runtime and open-position counts separately. An
unavailable control is labeled `UNAVAILABLE`, distinct from an available but
disarmed gate, so absence of a matching PAPER runtime is not mistaken for a
controllable strategy state.
The Terminal includes the same read-only local PAPER setup checklist shown on
Overview, including navigation actions for market-data setup, PAPER capital,
and strategy configuration. It reports saved next-launch settings separately
from the running feed and account state. The checklist does not save settings,
start evaluation, or arm entry controls.
### Entry-readiness blocker detail - 2026-12-16

The PAPER setup checklist now reports missing explicit starting capital,
missing verified contract terms, unavailable PAPER evaluation, and stopped
evaluation as separate states before showing a merely disarmed entry gate.
Contract blockers include the backend-reported instrument and refusal reason
where available. This remains a readiness display; it does not arm entries or
relax backend checks.

## Trading Terminal strategy filter

The Trading Terminal adds a strategy-ID selector beside the instrument selector. It filters strategy-owned indicator, signal, rejection, order-intent, and open-position snapshots by the stable `strategy_id` returned by the authenticated backend. Feed and processed-candle views remain instrument-scoped because they are not owned by an individual strategy. The selector changes only the displayed snapshot; it does not modify evaluation, admission, or trade state.

The selector includes registered strategy IDs returned by the authenticated strategy-configuration endpoint, even when a strategy has no current activity snapshots. If that endpoint is not authorized or unavailable, the selector remains limited to strategy IDs present in the visible snapshots.

## Shared workstation readability pass — 2026-12-16

The shared dashboard type scale and controls were increased for laptop viewing, including workspace headings, secondary text, tables, KPI values, and focus outlines. At narrow widths, navigation controls remain touch-sized and KPI cards collapse to one column on small screens. This is a presentation-only pass: data sources, permissions, calculations, strategy policy, and PAPER/Live boundaries are unchanged. Live visual verification was limited because the authenticated local API began returning `Failed to fetch` while changing workspaces; no claim is made that every workspace was captured or checked after this update.

### Collapsible workspace rail — 2026-12-16

The desktop workspace rail can now collapse to a compact icon strip to give data tables and charts more horizontal room. Navigation buttons retain screen-reader labels and hover titles, the toggle exposes its expanded state, and the compact layout is disabled on narrow screens where the existing horizontal navigation is used. This changes presentation only; all current workspace entries and their permission checks remain in place.

The sign-in/action header also stacks into a full-width action row at intermediate laptop widths so the title, status badges, and credentials do not compete for one line. The live workstation screenshot confirmed this width-specific collision; the new breakpoint is covered by the dashboard shell smoke check.

The global header now includes an accessible `Workspaces / current workspace` breadcrumb. It follows the selected workspace label and adds no data request or permission dependency.

### Live responsive recheck — 2026-12-16

The running local workstation was inspected in the connected Edge window at
80% zoom on the available 1024 × 768 desktop. On Command Center, the workspace
breadcrumb, title, status badges, sign-in/action row, sidebar, setup checklist,
and scrollable feed/account tables remained separated without visible overlap.
The screenshot was observed in the computer-use session; it was not saved as a
repository artifact. The browser zoom was returned to its original 50% setting
after inspection.

This was a one-workspace presentation check, not the requested all-workspace
1366 × 768 and narrow-viewport screenshot set. The available capture surface
does not provide a 1366-pixel-wide display or a mechanism to save screenshot
files, so those screenshot deliverables remain outstanding. During the
inspection the runtime reported a reconnecting feed, stopped PAPER evaluation,
no registered strategy definitions, and an explicit strategy target required.
No PAPER setting or strategy state was changed; no trade readiness or
execution behavior was established by this visual check.
