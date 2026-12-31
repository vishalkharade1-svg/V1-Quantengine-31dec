# OOS Fill and Order Consistency

**Date:** 2026-11-22  
**Branch:** `codex/production-hardening-next`  
**HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (unchanged)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Finding and change

OOS classification and aggregation validated non-negative integer orders and completed trades separately but accepted more completed trades than orders. The frozen OOS executor counts registered orders and closed trades, while `OrderRegistry.mark_filled()` changes an order to FILLED exactly once and refuses to fill a terminal order again. The report boundary now rejects `completed_trades > orders`, both per-period and across aggregates.

Phase 30's shared aggregation adapter inherits this validation. No thresholds, statuses, strategy source, historical pins, or research artifacts changed.

## Verification

```text
python -m pytest tests/test_oos_validation_18.py::TestSampleAndRR -q
14 passed, 34 subtests passed; exit 0.

python -m pytest tests/test_phase30_oos_evidence.py::TestPhase30Isolation -q
2 passed; exit 0.

python scripts/generate_manifest.py --verify --strict
MANIFEST_PASS (0 problems), 2718 entries before this report was added.

git diff --check
exit 0.
```

Both test commands reported a pristine snapshot start and no test-created files. The artifact-writing Phase 30 `main()` was not run. The full OOS module and canonical repository suite were not rerun; two known strategy identity assertions remain unresolved as detailed in `OOS_REPORTING_BOUNDARY_CONSOLIDATION.md`.

## Changed paths

- `core/research/oos_validation/report.py` — per-period and aggregate fill/order consistency checks.
- `tests/test_oos_validation_18.py` — impossible fill/order combinations rejected.
- `scripts/build_phase30_oos_evidence.py` — Phase 30 uses the shared aggregator.
- `tests/test_phase30_oos_evidence.py` — adapter rejects over-counted fills.
- `docs/production/OOS_REPORTING_BOUNDARY_CONSOLIDATION.md` — records the registry guarantee.
- `docs/production/OOS_FILL_ORDER_CONSISTENCY_MILESTONE.md` — this record.
- `BUILD_MANIFEST.sha256` — canonical regeneration after changes.

No commit or push was made. PAPER / RESEARCH ONLY; LIVE remains NO-GO.

## Open risks

- **P0 OPEN:** historical Delta credential exposure lacks independent provider-side revocation/rotation confirmation.
- **P1 OPEN:** worktree strategy identity remains unregistered against the Phase 206 observation; historical pins remain unchanged.
- **P1 OPEN:** Windows Phase 206/207 capture persistence remains fail-closed.
