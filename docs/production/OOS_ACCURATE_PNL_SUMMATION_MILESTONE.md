# OOS Accurate P&L Summation

**Date:** 2026-11-22  
**Branch:** `codex/production-hardening-next`  
**HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (unchanged)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Finding and change

Ordinary floating-point `sum()` can lose small period P&L values when large positive and negative values cancel. The shared OOS report aggregator now uses `math.fsum()` for gross and net P&L totals. Gross overflow remains a `ValueError`; if complete net inputs cannot be summed to a finite result, aggregate net remains unavailable (`None`). No classification, threshold, or decision-gate logic changed.

## Verification

```text
python -m pytest tests/test_oos_validation_18.py::TestSampleAndRR -q
16 passed, 34 subtests passed; exit 0.

python -m pytest tests/test_phase30_oos_evidence.py::TestPhase30Isolation -q
2 passed; exit 0.

python scripts/generate_manifest.py --verify --strict
MANIFEST_PASS (0 problems), 2720 entries before this report was added.

git diff --check
exit 0.
```

The new cancellation regression confirms gross and net totals preserve the unit term in `1e16 + 1 - 1e16`. Both test commands report pristine snapshot starts. The full OOS module and repository suite were not rerun for this arithmetic-only change; the last full OOS run had 40 passed, 2 known identity failures, and 34 subtests passed. No artifact builder was run.

## Changed paths

- `core/research/oos_validation/report.py` — accurate finite summation and gross overflow conversion.
- `tests/test_oos_validation_18.py` — cancellation precision regression.
- `docs/production/OOS_ACCURATE_PNL_SUMMATION_MILESTONE.md` — this record.
- `BUILD_MANIFEST.sha256` — canonical regeneration after adding this report.

No historical artifacts, pins, thresholds, credentials, or execution controls were changed. No commit or push was made.

## Open risks

- **P0 OPEN:** historical Delta credential exposure remains unresolved pending independent provider-side revocation/rotation evidence; LIVE remains NO-GO.
- **P1 OPEN:** strategy identity mismatch remains reproducible; do not rewrite historical pins without formal review.
- **P1 OPEN:** Windows Phase 206/207 capture persistence remains fail-closed.
