# Local-first platform: acceptance status (code evidence only)

PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE ESTABLISHED.

**Method and limit.** This is a targeted code inspection (endpoint, launcher and dashboard-call greps). Nothing below was *executed*: the review sandbox is Linux with no network and without pytest/httpx/websockets, and the flows need Windows PowerShell, real Delta credentials and a live feed. "Present in code" is not "verified working". Each row needs the live check shown.

| # | Acceptance criterion | Code evidence found | Status | Live check you must run |
|---|---|---|---|---|
| 1-2 | PowerShell, one startup command | `start_quantengine.ps1` (221 lines): detects root, Python 3.12, one-time venv + `pip install`, `pip check`, duplicate-instance detection, 90 s health wait | Present, unexecuted | `.\start_quantengine.ps1` |
| 3-4 | Browser dashboard + login | First-run admin via `/setup/status` + `/session/bootstrap`; `/session/login`, `/logout`; SID derived from the current process automatically (`current_process_sid`) so no manual SID step | Present, unexecuted | Open the URL printed at startup, create admin, sign in |
| 5-7 | Select exchange, save read-only credentials, test | `/exchanges/delta/credentials/{save,delete,test}`, `/exchanges/delta/public-test`, signed read-only checks (trading preferences, wallet balances); machine-bound encrypted vault | Present, unexecuted. Delta only | Exchange Connections > save > Test |
| 8-9 | Verified market data in Trading Terminal | `/market-data`, `/market-data/profile`, `/market-data/public-candle-check`; feed-health and candle renderers | Present; needs real Delta evidence | Confirm feed verdict reaches EVENTS RECEIVED and candles appear |
| 10 | Evaluate an existing strategy | `/strategies/builtin/register`, `/strategies/configuration`, `/strategies/policy`, `/strategies/evaluation` with START_EVALUATION / STOP_EVALUATION | Present, unexecuted | Strategy Lab > register > evaluate |
| 11-12 | PAPER simulation, balance, orders, fills | `/paper/account`, `/paper/account/starting-capital`, `/paper/lifecycle`; `core/paper_trading/*` | Present, unexecuted | Confirm starting capital, then observe a lifecycle on live data |
| 13-14 | Backtest, inspect, save results | `/research/backtests` (POST + detail), `/research/configurations`, `/research/datasets`; dashboard calls them | Present, unexecuted | Research Lab > run on an available dataset |
| 15 | Close browser, backend keeps running | Backend runs as a separate process from the launcher | Architecturally plausible, unexecuted | Close the tab, reopen, confirm state |
| 16 | Stop safely with one command | `stop_quantengine.ps1`; launcher `finally` block and Ctrl+C notice | Present, unexecuted | `.\stop_quantengine.ps1` |
| 17 | Restart and recover state | `core/local_platform_backup.py`, lifecycle store | Recovery of PAPER lifecycle: present. Restore flow: CLI only | Restart and compare open positions/trades |

## Identified gaps (not yet implemented)
1. **No Backup / Restore control in the dashboard — by design.** Backup is an *offline* operation: it shares the launcher's instance lock and refuses to run while QuantEngine is running. A browser button would contradict that safety design, so it was not added. A one-command wrapper `backup_quantengine.ps1` was added instead (see below).
2. **Exchange support is Delta only** (as the prompt states for the start).
3. **Credential vault is machine-bound**, and backups exclude it by design. Moving to another laptop means re-entering API keys and re-creating the administrator. (Correction: portability is already documented in `LOCAL_FIRST_DEVELOPMENT_PLATFORM_PHASE1.md` and `LOCAL_PAPER_LAPTOP_RUN_GUIDE.md`; an earlier version of this file wrongly said no guide existed.)
4. **Real-data verification evidence** (criteria 8-9) depends on your Delta account and the existing public-socket evidence requirement; it cannot be established offline.

## Safety confirmation (code level)
- `place_order`, `LiveSafetyGate` and live-order references: 0 occurrences in `workstation_application_api.py`.
- No live execution route was added or enabled by any change in this work. Frontend changes only.

## Added in this pass
- `backup_quantengine.ps1`: backup (timestamped archive in `%USERPROFILE%\QuantEngine-backups`, then verify), `-Verify <archive>`, `-Restore <archive>`. **The PowerShell wrapper itself has not been executed** (no PowerShell here).
- Executed here (Linux, standard library): `tests.test_local_platform_backup` 10/10 pass; the underlying CLI backup, verify and refuse-to-overwrite flow ran successfully against a temporary data root.
- Not executed here: tests needing `httpx` (not installed); anything needing Windows, Delta credentials, or a live feed.
