# NSE MCP Provider Integration & Capability Probe V1

**Safety state:** PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED — NO EDGE ESTABLISHED.
**Data-use state:** `CAPABILITY_PROBE_ONLY` (terms gate closed; see below).

## Genuine probe results (2026-12-29, persisted metadata only)

Persisted report: `docs/research/nse_mcp_capability_report.json`
(tool schemas, latencies, call summaries — **no market-data payloads**).

| Endpoint | Reachable | Protocol | Tools | Latency (init/list) |
|---|---|---|---|---|
| `https://mcp.nseindia.in/cmmkt/mcp` (NSE_CM_MARKET) | YES | 2025-03-26 negotiated | 18 | ~250–560 ms |
| `https://mcp.nseindia.in/bhavcopy/cm/mcp` (NSE_BHAVCOPY) | YES | 2025-03-26 | 25 | ~234–406 ms |

Minimal genuine calls (transient, summarized):
- CM `cm_get_data_status` OK; `cm_get_index_quote("SENSEX")` →
  not-found class response (165 bytes); `cm_get_index_quote("NIFTY 50")`
  → real quote (~739 bytes, timestamped); `cm_get_live_indices`
  nameFilter=SENSEX → 0 results.
- Bhavcopy `get_index_history(SENSEX)` → empty-class response
  (230 bytes) vs NIFTY 50 → 5,663 bytes of daily history;
  `get_index_snapshot(filter=SENSEX)` → 169 bytes empty vs
  NIFTY 50 → 675 bytes. **No SENSEX on either official endpoint.**
- No derivatives/option tools exist on either official endpoint
  (full tools/list preserved in the report JSON).

## SENSEX capability matrix

| Capability | Status | Evidence |
|---|---|---|
| BSE SENSEX index identity | UNAVAILABLE | Official endpoints are NSE-only; SENSEX quote/filter/history empty-class |
| SENSEX historical daily | NOT_TESTED | Community `bse_index_historical` documented only; not run |
| SENSEX intraday / live snapshot | UNAVAILABLE | No BSE source probed supplies it |
| Expiry calendar / option universe / CE-PE / strike-expiry | UNAVAILABLE | No BSE options tools anywhere probed; contract-master download returns PDF |
| Option historical OHLCV, live quote, bid/ask, volume, OI, IV, Greeks, depth | UNAVAILABLE (BSE) | Community NSE F&O tools are NSE contracts (NOT_VERIFIED, not run) — never substituted for SENSEX |
| NSE index live + daily history (context) | VERIFIED (technical) | Genuine responses above; use blocked by terms gate |

Decision: **Option A + C** — NSE context only, probe-only; SENSEX
options unavailable; recorder remains BLOCKED_BY_PROVIDER_ACCESS.

## Community implementation (evaluated, not executed)

`github.com/bshada/nse-bse-mcp` (MIT per README): 60 documented
tools (38 NSE + 20 BSE + 2 document). BSE side is daily-index and
quote oriented — **no BSE options tools**. NSE option-chain tools
target NSE F&O symbols. Not installed/executed (unreviewed third-party
code; would require a Bun/Node runtime process) — capabilities are
DOCUMENTED_UNVERIFIED. No dependency was added to QuantEngine.

## Terms & data governance

Server tool descriptions carry the SEBI disclaimer restricting use
to educational/research purposes. No owner authorization record
exists, so the governed state is `CAPABILITY_PROBE_ONLY` +
`TERMS_REVIEW_REQUIRED` (`core/research/expiry_squeeze/data_governance.py`):
persistence into canonical datasets, backtesting, qualification,
OOS use, and AI/ML training are all fail-closed until an owner
authorization record matching provider terms is recorded. Probe
metadata (schemas/counts/latencies/timestamps) is persisted; market
payloads are not.

## Integration in QuantEngine

- Client: `core/research/expiry_squeeze/nse_mcp_client.py`
  (Streamable HTTP, JSON+SSE, bounded retries, session handling;
  stdlib only, no new dependencies).
- Governance: `data_governance.py` (state machine + authorization
  validation; AI/ML prohibited by default).
- Dashboard: Research Lab coverage panel shows provider reachability,
  tool counts, data-use state and SENSEX UNAVAILABLE line from
  persisted evidence (browser-verified).
- AI Operator: OBSERVE tool `inspect_nse_provider_status` (metadata
  only; cannot override terms or enable research use).

## Tests

`tests/test_nse_mcp_probe.py` — mocked-transport unit tests (JSON/SSE
parsing, bounded retry classification, governance fail-closed paths).
Mocked tests are not genuine-data evidence; genuine verification is
the probe report above.
