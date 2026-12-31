# Milestone 8 — Targeted Integrity Remediation

**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**Research status:** NO EDGE ESTABLISHED; OOS INDEPENDENCE NOT ESTABLISHED  
**Implementation scope:** the four specifically authorized M7 findings only

## Repository and preservation record

- Repository: `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`
- Branch: `codex/production-hardening-next`
- Starting and ending HEAD: `501014b59ce2d325846eb751ea2d407a42f5a49f`
- Environment: Windows 10 build 19045, x64, CPython 3.12.10, pytest 9.0.3.
- Starting state: 0 staged, 88 modified tracked paths, 90 untracked files (per the M8 preservation baseline).
- Final state: 0 staged, 91 modified tracked paths, 91 untracked files (including this new report).
- External preservation snapshot: `C:\Users\Admin\Projects\quantengine-milestone8-preservation-20261124-003900`.
- The snapshot contains branch/HEAD/status, tracked-file SHA-256 inventory, untracked-file SHA-256 inventory and copies, the initial unstaged patch, and manifest hash.
- The pre-existing user work was retained. Two pre-existing untracked test files were intentionally extended for M8; one new audit document was added. No files were reset, cleaned, stashed, restored, or deleted.

The preservation baseline was captured before M8 edits. The initial test runs correctly triggered the repository's `SNAPSHOT_GUARD_TREE_NOT_PRISTINE` check because the authorized edits had not yet been added to the manifest. After canonical manifest generation, all final focused test sessions reported a pristine-at-session-start snapshot, zero test-written files, and zero guard restorations.

## Remediation summary

### M8-1 — Walk-forward fold state isolation

`core/validation/walk_forward.py` no longer treats a distinct runner callable or factory alone as proof of independent fold state. A pooled disjoint-fold aggregate now requires:

1. A `runner_factory` that returns a fresh callable for each execution.
2. A `state_isolation_validator` that explicitly returns `True` for the exposed state handles and prior handles.
3. No object-identity reuse among exposed account, account state, trade registry/container, or enumerated trade objects.
4. The existing conditions for disjoint test ranges, compatible starting balances, and closed fold outcomes.

Without all of these, fold metrics remain available as diagnostics, exposure-sum fields remain explicitly named, and independent aggregate fields remain `None`. The reproduced shared-account closure fails the identity check even when the validator returns `True`.

**Limit:** arbitrary mutable state hidden inside a runner closure cannot be introspected reliably. The validator is a caller contract that must enumerate/verify all mutable state used by the runner. This change blocks the reproduced aliasing defect; it is not a universal proof against a dishonest or incomplete validator. `DISJOINT_FOLD_SUM` is therefore only as trustworthy as that contract.

Regression: `test_shared_account_from_distinct_runner_closures_withholds_aggregate`.

### M8-2 — Order/Trade linkage failure

`core/execution/order_registry.py::mark_unresolved` now permits the exact registered order to transition from `FILLED` to `UNRESOLVED`, preserving any partial IDs and linkage evidence. `backtesting/backtester.py::_mark_unresolved_and_halt` checks whether the registry transition succeeded, records transition failure in the diagnostic reason, and always halts further in-process fill processing.

The injected failure after `mark_filled` partially changes the registry order now leaves the order `UNRESOLVED`, not falsely `FILLED`; the Trade/link evidence is retained and a repeated direct fill attempt is blocked.

Regression: `test_partial_registry_fill_transition_becomes_unresolved_not_filled`.

**Limit:** the halt and unresolved transition are in memory. No durable restart/re-entry recovery was added. If the registry cannot transition the order to unresolved, the engine halts but the registry may retain its conflicting state; this remains an operator-reconciliation risk and is not claimed crash-safe.

### M8-3 — Outcome-boundary certification

`core/research/ml/split.py` and `core/research/oos/period.py` now reject malformed completion flags, unsupported result strings, explicit incomplete outcomes, invalid/missing interval endpoints, and duplicate decision timestamps from certification. A completion flag must be the exact boolean `True`, or be absent with an exact `settled is True`; explicit `False` is contradictory and rejected. Supported settled result values are `WIN`, `LOSS`, `BREAKEVEN`, and `CLOSED`.

Feature availability must have an explicit `feature_available_through` or `feature_end_bar`; `window_size` is no longer converted into a fabricated boundary. Empty or unusable partitions return `NO_EVALUABLE_OBSERVATIONS`, never `CERTIFIED`. Split serialization reports `no_temporal_leakage` only when outcome boundaries are certified and includes an explicit diagnostic-only interpretation otherwise.

Callers that do not supply actual outcome interval evidence remain diagnostic-only:

- `core/research/researcher/experiments.py`
- `core/research/discovery/discovery_runner.py`
- `core/research/conditional_ml/engine.py` (via split metadata)
- `core/research/oos/engine.py` (through partition/report boundary metadata)

`OosPartition.to_dict()` exposes `outcome_boundary_review`. `core/research/oos/report.py` carries this review in report metadata while removing it from the existing content-derived report-ID payload. This preserved the existing Phase 9M report ID assertions.

Regressions cover malformed completion flags, empty splits, missing feature-availability evidence, duplicate decision timestamps, and diagnostic-only reporting when OOS partition evidence is absent.

**Limit:** the change does not create missing evidence or make repository-wide OOS independence true. Callers without explicit feature/outcome intervals remain unverified; no OOS edge is established.

### M8-4 — Positive cost underflow

`backtesting/backtester.py::Backtester._validated_cost_pair` now checks the sign of an accepted numeric value before and after conversion to the accounting float representation. A positive value that converts to `0.0` (including `Decimal("1e-1000")`) is rejected instead of becoming a zero-cost fill. Negative values are rejected before conversion, including negative values that would underflow to signed zero.

Regression: `test_positive_decimal_cost_underflow_is_rejected_before_order_publication` verifies the registered order's original sizing/cost fields remain unchanged and the proven pre-fill refusal is terminal.

## Changed paths attributable to M8

The M8 edits were additive to the extensive pre-existing worktree:

- `backtesting/backtester.py`
- `core/execution/order_registry.py`
- `core/research/ml/split.py`
- `core/research/oos/period.py`
- `core/research/oos/report.py`
- `core/research/researcher/experiments.py`
- `core/research/discovery/discovery_runner.py`
- `core/validation/walk_forward.py`
- `tests/test_cost_resize_failure_m4.py` (pre-existing untracked test, extended)
- `tests/test_outcome_boundary_m6.py` (pre-existing untracked test, extended)
- `tests/test_research_ml_9g.py`
- `tests/test_walk_forward.py`
- `BUILD_MANIFEST.sha256`
- `docs/production/MILESTONE8_TARGETED_INTEGRITY_REMEDIATION.md` (new)

No credentials, risk limits, cost assumptions, strategy parameters, historical identity pins, frozen research artifacts, live controls, shared-portfolio persistence, or Phase 33 outputs were changed.

## Verification

All commands ran from `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT` on Windows 10 x64 / CPython 3.12.10. The full canonical suite was not run; this avoids the known artifact-writing tests and was not needed for this bounded verification.

| Command | Result |
|---|---|
| `python -m pytest tests/test_walk_forward.py tests/test_walkforward_overlap_m4.py -q` | Exit 0; 16 passed, 2 subtests passed; 2.10 s (final run) |
| `python -m pytest tests/test_cost_resize_failure_m4.py tests/test_backtester_breakout.py -q` | Exit 0; 33 passed, 13 subtests passed; 6.25 s |
| `python -m pytest tests/test_outcome_boundary_m6.py tests/test_oos_temporal_validation_phase1.py -q` | Exit 0; 27 passed; 3.53 s (final boundary run; includes invalid boolean and unrepresentable endpoint cases) |
| `python -m pytest tests/test_research_ml_9g.py tests/test_researcher_9m.py -q` | Exit 0; 82 passed; 7.65 s (final run; includes historical 9M report-ID assertions) |
| `python -m pytest tests/test_registry.py tests/test_order_lifecycle_phase26.py -q` | Exit 0; 9 passed; 81.05 s |
| `python -m pytest tests/test_accounting_9q.py tests/test_trade_simulator.py -q` | Exit 0; 35 passed; 5.86 s |
| `python scripts/generate_manifest.py --write BUILD_MANIFEST.sha256` | Exit 0; wrote 2,774 entries |
| `python scripts/generate_manifest.py --verify --strict` | Exit 0; `MANIFEST_PASS (0 problems)` |
| `git diff --check` | Exit 0; no whitespace errors |

Adversarial boundary tests exposed an `OverflowError` when an integer outcome endpoint could not convert to float; it is now rejected as invalid evidence. An earlier run of the 9G/9M group surfaced a report-ID mismatch after diagnostic partition fields were added to the hashed partition payload. The change was corrected so the diagnostic is carried in report metadata and excluded from the established identity payload. The exact 9M report-ID tests then passed without changing their expected IDs.

Not run: full canonical suite, strategy identity failure tests, Phase 33 artifact builder/tests, artifact generation, and live/PAPER runtime execution. No runtime behavior test establishes restart durability.

## Residual status

- **Walk-forward:** reproduced shared exposed state is detected; independent aggregation remains conditional on a validator contract. Hidden closure state cannot be proven absent by Python object identity checks alone.
- **Order lifecycle:** the in-process injected partial-link failure is blocked as `UNRESOLVED`; persistence/restart safety remains unestablished.
- **Outcome boundaries:** malformed, duplicate, missing, unsupported, and empty evidence cannot receive certification in the covered split paths. OOS independence remains NOT ESTABLISHED across the repository.
- **Cost conversion:** positive-to-zero float underflow is rejected; ordinary nonzero float rounding remains part of the documented float accounting representation.
- Historical strategy-identity failures remain untouched and were not rerun in this milestone.
- Phase 33 remains untouched; its previously recorded SHA-256 is preserved.
- Shared portfolio recovery remains unauthorized; runtime-policy identity remains not approved; OS-crash/power-loss durability remains unestablished.

**M8 result: targeted regressions implemented and focused verification passed, with the limitations above. No full-suite pass is claimed.**

**PAPER / RESEARCH ONLY — LIVE NO-GO. NO EDGE ESTABLISHED.**

No commit or push occurred.
