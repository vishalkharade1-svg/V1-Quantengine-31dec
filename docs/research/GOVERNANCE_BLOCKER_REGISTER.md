# Governance Blocker Register

**Safety state:** PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED — NO EDGE ESTABLISHED.

Statuses: `VERIFIED_CLOSED` · `ENGINEERING_COMPLETE_OWNER_CONFIRMATION_REQUIRED` ·
`OWNER_DECISION_REQUIRED` · `OPEN` · `NOT_APPLICABLE_WITH_EVIDENCE`.

Last reviewed: Strategy Intelligence & Economic Diversity V2 pass.

| # | Item | Status | Evidence | Owner action required |
|---|---|---|---|---|
| 1 | Historical Delta credential exposure | ENGINEERING_COMPLETE_OWNER_CONFIRMATION_REQUIRED | No `.env` tracked (`.env.example` only); `.gitignore` covers `.env`, `*.key`, `*.secret`; CI secret scan (`.github/workflows/secret-scan.yml`) runs tree + staged + history modes; repo scanner passes tree and history by its rules (reports path/line/rule only, never values). History contains credential-named paths (incident runbook, phase179–183 reports, scanner/tests). Whether real values were ever committed under any name is unknown from metadata. | Owner: confirm rotation/revocation of runbook-referenced Delta credentials in the venue console; record confirmation + date here. **Not closed until then.** |
| 2 | Strategy-hash pin (`c52e648c…` vs current core digest `81617b7b…`) | OWNER_DECISION_REQUIRED | Pin minted over uncommitted Windows/CRLF tree; matches no reachable commit (extensively documented in repo). Current spec (`core/research/strategy_identity.py`, LF-normalized per-file SHA-256 over ordered file sets) recomputes deterministically across processes. Five change-detector tests stay red by contract. | Option A: retain historical pin + limitation (recommended default). Option B: formal re-registration from a clean identified source state with auditable old→new lineage. Do not silently re-pin. |
| 3 | Explicit zero production cost defaults | OWNER_DECISION_REQUIRED | `config/risk_settings.py`: COMMISSION/SLIPPAGE defaults explicitly `0.0` with in-file warnings; paper overrides via env still default 0.0. Research always injects explicit modelled costs; qualification gate `costs_modelled` fails closed unless modelled costs > 0. A zero-cost result can never qualify. | Owner decision only if production/paper defaults must change; no universal cost model will be invented. |
| 4 | Export signing | ENGINEERING_COMPLETE_OWNER_CONFIRMATION_REQUIRED | HMAC-SHA256 signing implemented (`sign_export_package`/`verify_export_signature`): canonical body incl. checksum, key ID, signing timestamp; keyring-by-key-ID rotation; unknown IDs/malformed/tampered rejected; tests pass; legacy checksum-only exports remain distinguishable and verifiable. No key configured by default → signing unavailable (explicit, by design). Keys never enter artifacts/logs. | Owner: configure `QE_EXPORT_SIGNING_KEY` (+ optional key ID) if signed exports are required, with a documented rotation process. HMAC is symmetric — not third-party non-repudiation. |
| 5 | `oos_topup` dataset designation | OWNER_DECISION_REQUIRED | Evidence: Phase31 frozen protocol labels it `SEEN_EXTENSION (not holdout)`; acquired post-Gate-A-boundary (`fresh_after=1788601440`) via Delta history; used as evaluation dataset in Phase25/26 frozen-OOS scripts, readiness tests, diagnostic replays, and (Dec 2026) autonomous discovery. Integrity: 185 estimated missing candles → qualification integrity gate fails on it. | Classification by evidence: **RESEARCH_ELIGIBLE + CONTAMINATED_FOR_OOS** (cannot support a clean untouched-holdout claim). Owner decision: (a) accept as seen research data and reserve a different untouched dataset as holdout, or (b) formally reserve this file going forward (knowing it is already seen — reservation would protect only future reuse). Do not label clean OOS until decided. |
| 6 | Live MTF candidate generation | VERIFIED_CLOSED | Derived 5m dataset catalogued (CLASS_C `8683e659…`); genuine source-provided 5m also catalogued (CLASS_B `b3821342…`, Delta public history, 32,961 bars) and assessed first; grammar v4 MTF inclusion; fresh live run `6091ff97…` generated and executed multi_timeframe (44 trades); Group-2 batch executed against the genuine dataset (snapshots `source=dataset`). | None. |
| 7 | Human manual browser click-through | OPEN | Automated authenticated browser (CDP) verification performed repeatedly (login, workspace navigation, discovery start, persisted-state rendering, 0 console errors). No human performed the clicks. | Human session when available; automated evidence must not be relabelled manual. |
| 8 | Scheduler throughput | NOT_APPLICABLE_WITH_EVIDENCE | Measured ~7 min/backtest (30k bars) and ~2–3 min (3k bars); sequential scheduler retained deliberately. No evidenced bottleneck justifying concurrency risk. | Revisit only with measurements if run volume grows. |

| 9 | HTF trend-override mechanism | NOT_APPLICABLE_WITH_EVIDENCE (dormant) | Group-4 replication (12 paired jobs, BTC+ETH): pooled Δnet −0.599, 1/4 units positive, stressed deltas negative — H1 not supported. Group-5 untouched-window replication (Amendment 1, recent genuine BTC/ETH): BTC-WA Δnet +3.343 (survives stress), BTC-WB Δnet −0.455, ETH units 0 trades; pooled trades 25/25 (<30), positive 1/4 — promotion criteria still not met; effect heterogeneous, driven by one unit. Mechanism remains implemented but **default-off everywhere**; scheduler/AI paths cannot enable it (guard test `test_scheduler_never_enables_trend_override`). | Reactivation requires a new preregistration on untouched data + owner approval. No default change. |

## Notes

- Item 1 status must not be upgraded on code inspection alone.
- Item 5: the scheduler's dataset selection is unchanged; the
  integrity gate already prevents qualification from this dataset
  (missing candles). Clean-OOS claims must not be made from it.
- Historical evidence (all workflows, jobs, artifacts, resolutions)
  is preserved append-only; none of the above items were "fixed" by
  editing history.
