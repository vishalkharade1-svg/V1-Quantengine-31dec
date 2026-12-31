# Strategy Identity and Recertification Review

**Date:** 2026-11-21  
**Repository:** `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (worktree changes uncommitted)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Decision

**Recertification remains BLOCKED.** Do not replace historical strategy digests, authorize current findings for research use, or describe the current strategy as recertified. The current source identity is measurable, but the available data and replay do not reproduce the recorded historical fingerprint, and one required historical out-of-sample input is absent.

No historical pin, release record, or research artifact was changed by this review. The analysis below is read-only.

## Identity evidence

The read-only command `python scripts/recertify_strategy_digest.py` reported:

- Historical nine-file digest: `c52e648ca24fb03b9ba818ebb766e32b035b48df201d5a2a1b254d04f7f3d5a6`.
- Current nine-file digest: `63c712f9d4d6a3966a58fb71ed8db3c0e66b6e2d3b75303a1dad65938ba566b3`.
- Match: **false**; procedure status: **BLOCKED**.

The versioned identity calculation in `core/research/strategy_identity.py` reports:

- Strategy Core v1.1 digest: `2fab896a09532bdacc36c3c2fc568f441494af2ad4254de36612fec4a888a678`.
- Runtime Infrastructure v1.1 digest: `9bea86c9da66e09a6c84249e81aae08932e0410b0737428535e07e27f3f996cc`.

These are current working-tree measurements, not approved registrations. The policy floor work changes strategy eligibility, while the working tree also contains earlier lifecycle changes. Existing observations in `reports/PHASE206_RELEASE_GATES.json` describe a different source state. Their pins remain intact.

## Read-only Gate-A replay

The existing calculation in `scripts/audit_phase64_strategy_recertification.py` was invoked directly without calling its `main()` function; therefore it did not write `research/results/phase64_strategy_recertification.json`.

Dataset: `docs/audit/baseline_9s_delta_5000_raw.json`  
SHA-256: `c17ec3a2064eb257a9a5ee19cccf562731c369b752e5ce0fe47aff6b1ec9caeb`  
Rows: 5,000 BTCUSDT one-minute bars; timestamps 1788301500 through 1788601440.

| Measure | Recorded historical fingerprint | Current-source replay |
|---|---:|---:|
| Orders | 27 | 4 |
| Fills | 11 | 1 |
| Wins | 6 | 1 |
| Losses | 5 | 0 |
| Breakevens | 0 | 0 |
| Net | 0.117534 | 0.344788 |

Only the breakeven count matches. This replay does not reproduce the historical result and is not evidence of profitability or a complete OOS certification. The policy-floor milestone reports another, separate current-source canonical-suite replay; neither result overwrites the historical record.

## Research input availability

- Present: `research/phase11e/data/oos_fresh.json` (322,881 bytes), `research/results/phase18_oos_validation.json`, and `research/results/phase25_frozen_oos_validation.json`.
- Missing: `data/history/BTCUSDT_1m_oos.json`, the documented Phase-7 historical input used by the Phase-64 audit.
- Existing Phase-18 and Phase-25 result files do not establish that the current source was re-executed over the required protocol; they are preserved historical artifacts.

The Phase-64 script explicitly treats missing historical input, digest mismatch, and a changed Gate-A fingerprint as blockers. It writes an artifact if its `main()` is run; this review did not run that writer.

## Required evidence before recertification

1. Establish a deliberate, versioned identity for the changed strategy and runtime behavior while preserving Phase-14 and Phase-22 historical identities.
2. Recover the required historical inputs and verify their source, timestamps, symbol, timezone, integrity, and train/validation/test boundaries.
3. Pre-register the current-source evaluation protocol and cost/execution assumptions before examining final test outcomes.
4. Re-run the complete research protocol using the current source and record dataset identity, code revision, configuration, costs, slippage, fills, and reproducibility metadata.
5. Independently review the resulting report and then update only the current release gate; retain all historical records unchanged.

If the missing source data or provenance cannot be recovered, retain the blocked status. Do not infer missing observations or substitute synthetic data for historical evidence.

## Risk register

| Severity | Risk | Evidence | Required disposition |
|---|---|---|---|
| P0 | Historical Delta credential exposure remains unverified for provider-side revocation or rotation. | Prior audit and standing owner-confirmation requirement. | Keep credentials treated as compromised; owner must independently confirm revocation/rotation. No use or automatic rotation was performed. |
| P1 | Current strategy identity is unregistered and historical behavior is not reproduced. | Current digest differs; Gate-A fingerprint differs on five of six measures; Phase-7 input is absent. | Keep research/release gate blocked pending protocol-complete recertification. |
| P1 | Canonical suite is not green on the current Windows worktree. | Current `python -m pytest tests/ -q`: 5,335 passed, 59 failed, 67 skipped, 2 warnings, 462 subtests, exit 1 in 44:33. Failures: 43 Windows capture fail-closed tests, 15 unregistered identity/historical record tests, and 1 lock-witness timeout under host load. Full log: `C:\Users\Admin\Projects\quantengine-baseline-logs\market-data-full-suite.txt`. The lock test passed in isolation (1 passed, 5.03s). | Keep Windows capture fail-closed; retain historical pins; treat the lock failure as a host-load flake unless it reproduces under isolated conditions. |
| P1 | Durable indicator recovery is incomplete. | `TestCrashDrills.test_drill_matrix` passes while retaining a direct k=400 setup-ID divergence assertion. | Do not claim warmup or strategy state is durably restored after restart. |

## Commands and scope

- `python scripts/recertify_strategy_digest.py` — read-only digest assessment; exit 0, reports `BLOCKED`.
- Direct import and invocation of `digest()` and `gate_a_fingerprint()` from `scripts/audit_phase64_strategy_recertification.py` — read-only current-source comparison; completed successfully.

No application code, test assertion, historical research artifact, strategy pin, or execution control was changed for this review. No commit or push was made.
