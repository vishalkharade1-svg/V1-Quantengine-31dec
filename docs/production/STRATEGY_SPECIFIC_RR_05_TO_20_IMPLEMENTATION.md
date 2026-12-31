# Active strategy-specific R:R implementation

**Date:** 2026-11-24  
**Repository:** `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`  
**Branch / HEAD:** `codex/production-hardening-next` / `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO; NO EDGE ESTABLISHED

## Owner policy and math

The active policy is the literal selected value `0.5:N`, with fixed numerator `0.5`, integer denominator `N ∈ [1,20]`, and default `0.5:20`. The repository calculates R:R as reward distance divided by initial risk distance. Therefore the selected reward/risk multiple is `N / 0.5 = 2N`, and target distance is:

`abs(entry - initial_stop) × (N / 0.5)`

For entry 100 and initial stop 90, selected `0.5:1`, `0.5:5`, `0.5:10`, and `0.5:20` produce long targets 120, 200, 300, and 500. The mirrored short geometry is calculated from a stop above entry. The initial stop remains the risk reference; this change does not modify trailing-stop behavior.

`core/research/strategy_identity.py::FROZEN_ERA_MIN_RR = 6.0` and explicit frozen-runtime branches remain unchanged. Historical pins, frozen Phase 33 data, and historical reports are not retargeted to the new active policy.

## Configuration, identity, and legacy migration

`core/risk/trading_policy.py` now stores schema version 2 policy state: a `0.5:20` global default, stable strategy IDs, optional strategy overrides, and configuration audit records. A valid stable ID is exactly `strat_` plus 32 lowercase hexadecimal characters. The built-in active pipeline uses `strat_00000000000000000000000000000001`; the key is separate from display symbol and entry mode. `PipelineContext`, setup candidates, OrderIntent, Trade, runtime pipeline constructors, and captures carry strategy identity. Invalid/missing identity blocks active lookup. A captured PAPER policy must match the OrderIntent strategy ID.

New strategies can be registered through `TradingPolicyManager.register_new_strategy`; they receive the approved 0.5:20 default. Overrides are independent, survive restart, and reset to the default. API writes validate denominator and numerator, retain existing authentication and PAPER-capability checks, and append an audit event with previous/new values, source, timestamp, and validation result.

The existing `data/runtime/risk_policy_overrides.json` is legacy format. Its `min_rr` and `max_rr` fields are not treated as a selected target. An unregistered existing strategy remains blocked until an explicit setting is written. On the first v2 write, the exact original legacy bytes and SHA-256 are retained in the v2 record. Legacy global trailing and opposite-exit settings are preserved. A legacy instrument record containing trailing/opposite-exit settings cannot be mapped to a strategy automatically; the write requires explicit strategy-scoped management values. The live saved JSON was not changed during this milestone.

Writes use a same-directory temporary file and atomic replace. This establishes the file-replacement boundary only; it does not establish OS-crash or power-loss durability. No credentials, provider configuration, database schema, or live setting was touched.

## Active integration points

- `core/setup/trade_setup_builder.py`: derives a selected target from entry and initial stop using the strategy policy. It retains the existing entry-mode input to setup fingerprint construction; policy identity is carried separately.
- `core/setup/decision_engine.py` and `core/risk/risk_engine.py`: resolve the candle capture when present, verify strategy identity, and validate the selected target. RiskEngine stamps the strategy ID on the resulting OrderIntent.
- `core/backtesting/accounting.py`: provides target geometry and checks that a fixed target matches exactly the effective selected multiple.
- `backtesting/backtester.py`: uses strategy ID on active pending/actual-entry checks and recalculates the active target from actual entry and initial stop. Frozen branches retain the dedicated historical threshold.
- `core/risk/costs.py`, `core/backtesting/trade_simulator.py`, `core/paper_trading/paper_trading_engine.py`, and `core/live/broker_engine.py`: thread strategy identity through cost/fill validation. The broker adapter remains disabled/unauthorized; no live execution was enabled.
- `core/runtime/paper_lifecycle_coordinator.py` and `core/paper_trading/paper_lifecycle_store.py`: retain and cross-check strategy identity in the existing PAPER capture provenance.
- `core/monitoring/api_server.py` and `core/monitoring/dashboard.html`: expose the exact 20-value dropdown and strategy-scoped save/reset; show effective backend values and warn when a legacy strategy selection is unresolved.

Repository search found no active source consumer for the old `config.risk_settings.MIN_RISK_REWARD` / `TRADING_MIN_RISK_REWARD` declarations or `core/execution/economics.py::TRADING_MIN_RISK_REWARD`; they were left unchanged because `config/risk_settings.py` participates in historical digest inputs. The comment beside the preserved `config.risk_settings.TRADING_MIN_RISK_REWARD` declaration still calls it an active minimum; that wording is stale, but the value has no active source consumer in the searched tree. `config/trading_profile.py` min-R:R declarations have no production source consumer found. `core/execution/protective_bracket.py` has a separate 1–20 geometry bound but no production call site was found; it remains an unwired compatibility component and would need review before any future activation because the new literal policy maps up to 40 reward/risk. `core/execution/economics.py::recheck_rr` is documented as not wired. `core/execution/friction_hurdle_gate.py` retains an independent default 1.25 post-fee hurdle, below the smallest active selected gross multiple of 2; it is not the removed 6.0 floor.

## Tests and verification

The focused tests are in `tests/test_strategy_rr_policy_m10.py`, `tests/test_trading_policy.py`, `tests/test_api_server_9pf.py`, `tests/test_paper_runtime_h3_lifecycle.py`, `tests/test_backtester_breakout.py`, and the updated `tests/test_level4_rr_exit_policy.py`. They cover all 20 values, invalid components, strategy isolation/reset, legacy evidence and ambiguity, geometry symmetry, policy-capture identity, RiskEngine target generation, API bounds/round trip, PAPER capture and refusal behavior, actual-entry target sizing, and frozen threshold separation.

Final focused commands on 2026-11-24, after the manifest was refreshed, were:

| Command | Result |
|---|---|
| `python -m pytest tests/test_strategy_rr_policy_m10.py tests/test_trading_policy.py tests/test_api_server_9pf.py -q` | 84 passed; exit 0 |
| `python -m pytest tests/test_paper_runtime_h3_lifecycle.py -q` | 6 passed; 6 subtests passed; exit 0 |
| `python -m pytest tests/test_backtester_breakout.py -q --tb=short` | 14 passed; exit 0 |
| `python -m pytest tests/test_level4_rr_exit_policy.py -q --tb=short` | 13 passed; exit 0 after updating its obsolete active 6–20 assertions to assert explicit selected `0.5:N` policy behavior |

Before the last test-module update, the same Level 4 command had 9 passed and 6 failed because those assertions still expected the retired global 6–20 range or omitted the required strategy policy. After updating the focused assertions to pass explicit active policy objects, all 13 passed. The earlier failed run is preserved here as evidence of stale test expectations; it was not hidden. Compilation was checked with `python -m compileall -q` for the changed implementation modules and tests (exit 0). The strict manifest verification and `git diff --check` were rerun after the final documentation update. The full canonical suite and artifact-writing tests were not run.

The readiness blocker section above records the state before this implementation addendum; the dated implementation addendum below it supersedes that earlier “no runtime implementation” status for the active strategy-specific R:R scope only.

## Scope and limits

This change does not alter trailing-stop mechanics or opposite-signal behavior, numeric portfolio limits, shared portfolio persistence, reservation recovery, historical frozen-policy evaluation, costs, strategy signals, broker integration, or live permissions. It does not claim OOS independence, profitability, a trading edge, or crash durability. Future strategy definitions must provide unique stable IDs and call explicit registration when appropriate; a general strategy-definition registry was not present in the inspected path. The legacy runtime policy requires an operator to select an explicit active strategy value before that existing strategy can enter.

**PAPER / RESEARCH ONLY — LIVE NO-GO.**  
**NO EDGE ESTABLISHED.**  
**RUNTIME-POLICY IDENTITY remains NOT APPROVED.**  
**Frozen historical OOS 1:6 logic, identity evidence, and artifacts remain unchanged.**
