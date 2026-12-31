# Known Limitations — Integrity V1 (prioritized)

Confirmed limitations (verified behavior, documented model):
1. **Volume-blind fills (F-PF-01):** intent-price touch fills regardless of
   bar volume; production runtime quote-evidence path is stricter than the
   direct engine/backtester. Fill realism claims are limited to the
   documented touch model.
2. **No partial fills (F-PF-02):** all-or-nothing at managed quantity.
3. **Zero-cost defaults reachable (F-INT-02):** research submits without
   explicit overrides run gross-labelled results; qualification gate
   correctly refuses them (costs>0 required). **Update (continuation):**
   the workstation API now requires explicit `execution_costs` for new
   direct/walk-forward submissions (`explicit_cost_scenario_required`),
   and the dashboard prefills the canonical base scenario; saved
   configurations and reproductions keep recorded assumptions. Direct
   service callers remain responsible for explicit overrides.
4. **Legacy same-candle fill path (F-INT-03):** scripted/backcompat path
   only; canonical registered path enforces eligibility delay.
5. **/paper/account latency (F-AC-01):** >20s client timeout on relaunched
   instance; pre-existing, untouched endpoint.
6. **Accumulation index undercount (F-AC-02):** dashboard health index
   reports ~13 symbols-unique vs ~3,700 journal deliveries for BTC;
   admission measurement streams full journals and is unaffected.
   **Update (continuation):** root cause was repair skipping rows without
   `session_id`; repair now attributes by unambiguous session window or
   an explicit pre-session bucket (ambiguous overlaps still skipped).
   Verified on a copy of the real index/journal (see TEST_EVIDENCE);
   owner index backfills on the next natural restart/repair cycle.
7. **Historical batch drivers not retained:** evidence_v2* reproduction
   requires config reconstruction from evidence + preregistrations.

Unverified risks (suspected, not confirmed):
- RSI/ADX prefix causality beyond the HTF snapshot path (BT-01 covers the
  snapshot implementations actually used for HTF features).
- Indicator warm-up interaction with very short datasets (<200 bars blocked
  by admission/sample gates downstream).
- Concurrent multi-process writes to the admission SQLite beyond the
  BEGIN IMMEDIATE serialization tested in-process (ADM-17).

External/time-dependent:
- SENSEX data BLOCKED_BY_PROVIDER_ACCESS; NSE BLOCKED_BY_TERMS.
- ACCUM untouched window needs ~55h continuous accumulation to reach
  admission thresholds (currently accruing; instance relaunched during
  this task under explicit user authority after an owner-side stop).
