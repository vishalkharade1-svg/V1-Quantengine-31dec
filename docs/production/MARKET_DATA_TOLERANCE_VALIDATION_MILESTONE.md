# Market-Data Freshness Tolerance Validation

**Date:** 2026-11-21  
**Repository:** `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (uncommitted worktree)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Finding

`core/exchanges/market_data_validation.py::validate_quote` compared quote age with caller-supplied `max_age_seconds` and `future_tolerance_seconds` without checking that the values were finite. IEEE NaN comparisons return false, so a stale quote with `max_age_seconds=NaN` or a future quote with `future_tolerance_seconds=NaN` could pass the corresponding time check. Positive infinity could also disable a bound. Booleans were accepted as numbers (`True == 1.0`).

## Change

- Added shared validation requiring both tolerances to be numeric, finite, non-negative, and not boolean.
- Invalid tolerance inputs now return a failed `MarketDataValidationReport`; they do not raise through the quote validator.
- Quote batches validate evaluation time and age tolerance before iteration, including for an empty batch.
- The paper quote gate maps malformed age tolerances to its existing stable `AGE_TOLERANCE_INVALID` reason code.
- Opt-in `GatedPaperTradingEngine` and `GatedVerifiedPaperRuntime` constructors now use the shared gate-config validator. Previously, their duplicate constructor checks accepted boolean values as one or zero seconds even though the standard paper runtime rejected booleans.
- `GatedPaperTradingEngine` no longer treats the incoming candle's own symbol as its expected symbol. If neither an explicit configured symbol nor the pipeline's market symbol is available, the wrapper rejects the candle as `EXPECTED_SYMBOL_REQUIRED` before invoking the paper engine.
- `VerifiedStrategyDispatcher` now requires the delivered candle symbol to exactly match the authoritative market state's instrument identity. Missing or mismatched identities are rejected before callback delivery as `MARKET_DATA_INSTRUMENT_MISMATCH`.
- No venue authenticity, data freshness policy, or caller integration claim is added. This validates arguments to the existing quote and paper-data gates only.

## Verification

The affected test group covers Phase203 quote/bar validation, Phase204 paper quote gating, and option-chain phases 465–472.

Command:

```text
python -m pytest tests/test_phase203_market_data_validation.py tests/test_phase204_paper_data_quality_gate.py tests/test_option_chain_phase465.py tests/test_option_chain_phase466.py tests/test_option_chain_phase467.py tests/test_option_chain_phase468.py tests/test_option_chain_phase469.py tests/test_option_chain_phase470.py tests/test_option_chain_phase471.py tests/test_option_chain_phase472.py -q
```

After adding authoritative-state instrument matching, the combined focused command was:

```text
python -m pytest tests/test_phase203_market_data_validation.py tests/test_phase204_paper_data_quality_gate.py tests/test_phase205_paper_runtime_quality_gate.py tests/test_phase206_all_paper_entrypoint_gates.py tests/test_phase207_realtime_orchestrator_gate_config.py tests/test_phase208_canonical_realtime_gate.py tests/test_option_chain_phase465.py tests/test_option_chain_phase466.py tests/test_option_chain_phase467.py tests/test_option_chain_phase468.py tests/test_option_chain_phase469.py tests/test_option_chain_phase470.py tests/test_option_chain_phase471.py tests/test_option_chain_phase472.py tests/test_verified_strategy_dispatch_phase5.py tests/test_verified_data_quality_gates_phase3.py tests/test_delta_strategy_runtime_e2e_27.py tests/test_delta_evidence_conformance_phase2.py -q
```

Result: **120 passed, 11 subtests passed**, exit code 0, 12.69 seconds. Snapshot guard reported 2,695 covered files, no start problems, and no test-created files. Strict manifest verification passed before the run.

The canonical suite was run on the current application/test tree before the two validation follow-ups with:

```text
python -m pytest tests/ -q
```

That earlier result was **5,335 passed, 59 failed, 67 skipped, 2 warnings, 462 subtests passed**, exit code 1, 2,673.27 seconds (44:33), with 5,461 collected tests. Snapshot guard reported 2,695 covered files, no start problems, and a pristine start. Complete output: `C:\Users\Admin\Projects\quantengine-baseline-logs\market-data-full-suite.txt`.

Failures comprise 43 known Windows Phase206/207 capture failures due to fail-closed platform limits, 15 unregistered identity/historical release-record failures, and one multiprocess lock-contention timeout under host load. The targeted market-data and dispatcher tests passed within this same tree. Strict manifest verification passed after the code changes.

The lock-contention test was rerun independently after the suite and passed: **1 passed**, exit code 0, 5.03 seconds, with a pristine snapshot-guard start. This supports treating the full-suite timeout as host-load-sensitive; it does not remove it from the canonical run's failure count.

Secret scanning after the current-tree full suite:

- `python scripts/security/scan_secrets.py` — `SECRET_SCAN_PASS`.
- `python scripts/security/scan_secrets.py --check-staged` — `SECRET_SCAN_PASS`.
- `python scripts/security/scan_secrets.py --check-history` — `SECRET_SCAN_PASS` across the available 617-commit Git history.

These repository scan results do not close the separate P0 provider-side credential revocation/rotation confirmation requirement.

## Limitations and risks

- The validators only protect callers that invoke them. This patch does not prove every market-data ingress or strategy decision path uses these gates.
- Quote timestamps are checked against the caller-supplied `now`; this does not verify clock synchronization or venue timestamp authenticity.
- Missing sequence-gap recovery, feed provenance verification, and full-ingress gate coverage remain separate work.
- The whole canonical suite remains red; this change does not imply platform-wide data-path certification.
- Historical Delta credential exposure remains an open P0 pending independent owner confirmation of provider-side revocation or rotation.

## Changed files for this milestone

- `core/exchanges/market_data_validation.py` — reject invalid/non-finite age tolerances and booleans.
- `core/exchanges/paper_data_quality_gate.py` — map malformed tolerances to the stable paper-gate reason.
- `core/runtime/gated_paper_entrypoints.py` — share strict configuration validation and require independently configured or pipeline-derived symbol identity.
- `data/delta/verified_strategy_dispatch.py` — bind closed-candle symbol to the authoritative state's instrument before callback delivery.
- `data/delta/market_events.py` — preserve provider publish timestamps exactly instead of converting through binary floating point; reject fractional/non-finite values.
- `data/delta/candle_session_gate.py` — reject boolean candle-start values that Python would otherwise treat as integers.
- `tests/test_delta_market_events_phase1.py` — verify adjacent nanosecond publish timestamps remain ordered and fractional timestamps fail closed.
- `tests/test_candle_session_gate_phase1.py` — verify boolean starts cannot establish post-reconnect synchronization.
- `tests/test_phase203_market_data_validation.py` — regress non-finite and boolean tolerance bypasses.
- `tests/test_phase204_paper_data_quality_gate.py`, `tests/test_phase206_all_paper_entrypoint_gates.py`, `tests/test_verified_strategy_dispatch_phase5.py` — verify stable reason mapping, strict wrapper-constructor validation, and independent state/candle instrument identity.
- `docs/production/MARKET_DATA_TOLERANCE_VALIDATION_MILESTONE.md` — this evidence record.
- `BUILD_MANIFEST.sha256` — canonical regeneration.

No credential was used, no trading authority changed, and no commit or push was made.

## Exact provider-timestamp precision follow-up

The event-normalization review found that `_provider_timestamp` converted provider values through `float` before `int`. Binary floating-point cannot represent every integer above 2^53, so distinct nanosecond timestamps could collapse and alter same-candle publish ordering. The parser now uses `Decimal` from the original string representation, accepts only finite integral values, and retains the exact integer. This does not recover precision already lost by an upstream producer that supplies a rounded float; integer and string inputs retain their exact value.

Focused command:

```text
python -m pytest tests/test_delta_market_events_phase1.py tests/test_delta_strategy_runtime_e2e_27.py tests/test_delta_evidence_conformance_phase2.py tests/test_verified_strategy_dispatch_phase5.py -q
```

Result after canonical manifest regeneration: **42 passed, 11 subtests passed**, exit code 0, 3.30 seconds. Snapshot guard reported 2,695 covered files, a pristine start, and no test-created files. Strict manifest verification returned `MANIFEST_PASS (0 problems)` before the run. An earlier attempt before manifest regeneration also produced 42 passing tests, but the snapshot guard correctly marked that run non-pristine because the two just-edited tracked files had not yet been added to the manifest; it is not counted as clean validation.

No historical identity pins were changed. Working tree remains uncommitted on the recorded baseline SHA.

## Post-reconnect candle-start type validation

Review of `CandleSessionGate.observe_candle_start` found that `bool` values passed its integer type check because `bool` subclasses `int` in Python. A malformed `True` start could therefore establish a baseline instead of being rejected. The gate now explicitly rejects booleans while preserving positive integer requirements and its existing reconnect/continuity behavior.

Command:

```text
python -m pytest tests/test_candle_session_gate_phase1.py tests/test_delta_market_events_phase1.py tests/test_delta_public_event_stream_phase1.py tests/test_delta_evidence_conformance_phase2.py tests/test_verified_strategy_dispatch_phase5.py -q
```

Result after canonical manifest regeneration: **44 passed, 11 subtests passed**, exit code 0, 3.61 seconds. Snapshot guard reported 2,695 covered files, a pristine start, and no test-created files. `python scripts/generate_manifest.py --verify --strict` returned `MANIFEST_PASS (0 problems)`.

## Latest canonical full-suite run

Command: `python -m pytest tests/ -q` on Windows 10 Pro 22H2 (build 19045), CPython 3.12.10 x64, branch `codex/production-hardening-next`, HEAD `501014b59ce2d325846eb751ea2d407a42f5a49f` with uncommitted changes. Result: **5,339 passed, 58 failed, 67 skipped, 2 warnings, 462 subtests passed**, 5,464 tests collected, exit code 1, 2,384.03 seconds (39:44). Snapshot guard reported 2,695 covered files, a pristine start, and restored one test-mutated file (`data/runtime/risk_policy_overrides.json`) 20 times. Full output: `C:\Users\Admin\Projects\quantengine-baseline-logs\quantengine-current-final-suite.txt`.

The 58 failures are 43 Phase206/207 capture tests blocked by the Windows fail-closed `platform lacks no-follow directory operations` result (with some symlink cases additionally blocked by Windows privilege error 1314), plus 15 historical strategy/release identity assertions comparing current versioned core digest `2fab896a09532bdacc36c3c2fc568f441494af2ad4254de36612fec4a888a678` against the pinned historical digest `f79aa68f87002fb692d4fa985dfa5da23ba46ab77dbbf348e94232069ec4879e`. The prior single Phase192 contention timeout did not recur. The full exact failure-name list and tracebacks are preserved in the log above. These failures were not skipped or altered.
