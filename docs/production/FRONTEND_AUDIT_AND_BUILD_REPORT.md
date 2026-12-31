# QuantEngine frontend audit and build report

PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE ESTABLISHED.

## Audit findings (before)
- `core/monitoring/dashboard.html` is a single 258 KB file with **13** workspaces, not 10. The repo's tests and contract pin the 13 names (e.g. `<h1 id="pageTitle">Command Center</h1>`, "Risk Management", "Analytics").
- Existing renderers were data-correct but visually JSON/table-first: old slate palette, emoji-glyph icons, no KPI strips, no charts beyond equity/drawdown/candles.
- Thin workspaces: Risk (one card + one table), Data (counters only), Performance (tables only), Strategy (table only), Audit/Operations/Capability (no summary layer).
- Baseline: 18/19 dashboard smoke tests passed; `dashboard_candle_chart_smoke.js` already failed (harness never passed `chartIndicatorDisplay`, then a stale volume-panel assertion).
- `BUILD_MANIFEST.sha256` already reported 30 "missing" entries (files listed in the manifest but absent from this upload) before my edits; my two edited files add 2 hash mismatches.

## What was built (only `core/monitoring/dashboard.html` changed in the product)
- Design system layer: navy/charcoal surfaces, cyan/blue accents, green/amber/red/grey state colours, mono tabular numerics, consistent cards, tables, pills, chips, empty states.
- Shell: grouped sidebar with SVG icons, collapsible, persistent PAPER / RESEARCH ONLY + LIVE NO-GO + NO EDGE footer; header chips for PAPER ONLY, LIVE NO-GO, monitoring-API state, last successful refresh, operator identity (only when a session exists; no tokens).
- Per-workspace KPI strips from real snapshot fields only. New views: Overview feed-monitoring + risk panels; Strategy cards; Data quality/identity table; Risk position table with derived initial-risk, target distance, planned R, trailing state, plus an Informational-vs-Enforced panel; Performance return histogram, trade attribution, monthly/daily counts; Capability dimension counts; upgraded equity/drawdown charts with axes.
- No new network calls, no write methods, no trading controls, no backend files touched.

## Deliberate honesty choices
- No pooled P&L across instruments; attribution shows counts/wins only.
- Audit "Integrity" shows NOT ASSESSED (no integrity endpoint exists). Option chain, OHLCV volume/breadth, order-book depth, experiment registry, walk-forward remain unavailable rather than fabricated.
- Monitoring chip is labelled as API reachability only.

## Update: workspaces renamed to the brief's names (owner direction)
Display names are now Overview, Market Intelligence, Strategy Lab, Performance Analytics, Risk Centre, System Operations (others unchanged). Workspace IDs, permissions and API are unchanged. Data Centre views remain inside Market Intelligence (still one merged workspace; splitting is a possible follow-up). Updated pinned tests: `dashboard_account_permissions_smoke.js`, `test_paper_workstation_readonly.py` (not executed: pytest unavailable here) and the contract doc.

## Conflict with the brief (superseded by the update above)
The brief names 10 workspaces; the repo has 13 and tests pin the names. I kept IDs/names and show the brief's name as the header eyebrow (e.g. "Risk Centre" above "Risk Management"). Renaming is a small follow-up if you want it, but several tests would need updating.

## Verification
- 19/19 JS smoke tests pass. The candle-chart test was failing at baseline because its harness omitted `chartIndicatorDisplay` and then counted the RSI panel; the harness now supplies that setting with RSI off. The renderer was correct and is unchanged.
- Real `PaperMonitoringServer` served `/dashboard`; Chromium captured all 13 workspaces at 1366x768, 1024, 768 and 390: no horizontal overflow, no JS errors.
- **Limitation:** the data behind the screenshots is a synthetic fixture API (`verification_harness/`) in the real snapshot schema, with a stub engine. It is not a live PAPER runtime. Please re-capture on your machine with `start_quantengine.ps1`.
- Not run: pytest (not installed here, no network), real application API/auth, Windows-only credential vault panels.

## Files changed
- `core/monitoring/dashboard.html` (product change)
- `tests/dashboard_candle_chart_smoke.js` (harness now passes `chartIndicatorDisplay` with RSI off; test passes)
- Manifest NOT regenerated: run `python scripts/generate_manifest.py --write BUILD_MANIFEST.sha256` in your checkout after review.

## Update 2: charts, indicators, P&L, tradebook (read-only)
Built in `dashboard.html`:
- **Chart tools** (Market Intelligence and Trading Terminal candle cards): crosshair + OHLCV tooltip, Bollinger (20, 2) and VWAP overlays (VWAP only when every shown bar has volume), ATR(14), last/range/change stats. Existing SMA/EMA/RSI and volume panels kept.
- **Pre-existing bug fixed:** the SMA/EMA/RSI indicator lines had no CSS in the original dashboard and rendered as black filled shapes; they now draw as coloured lines.
- **P&L panel** (Performance Analytics, Trading Terminal): realized P&L per instrument from the canonical analytics; derived unrealized estimate from the last processed close, clearly labelled as an estimate; never summed across instruments.
- **Tradebook** (same two workspaces): closed trades, open positions and order intents with R multiple, holding time, filter, and Export CSV (browser-side, spreadsheet-formula-safe).

Deliberately NOT built, because the owner brief forbids it and it would change LIVE NO-GO: order entry, exchange order routing, live execution.
Already present in the repo, not rebuilt: "real live paper trading" = the existing PAPER runtime on live market data (entry arming stays gated); "exchange login using API keys" = the existing Delta credential vault (encrypted local storage, signed read-only auth check and wallet-balance check; Windows-only vault).
Verified in Chromium: hover tooltip, both overlays, CSV download (36 lines for 34 trades + header). 19/19 smoke tests pass. Data is still the synthetic fixture.
