# OOS Numeric Type Allowlist

**Date:** 2026-11-22  
**Branch:** `codex/production-hardening-next`  
**HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (unchanged)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Finding and change

The OOS amount validator used `float(value)` after excluding strings and bytes. That also accepted arbitrary objects implementing `__float__`, although they are not necessarily numeric amount types. The accepted contract is now explicit: finite `numbers.Real` values and finite `decimal.Decimal` values, excluding booleans. This accepts standard `int`/`float`, `Fraction`, and NumPy real scalar types when available; the executor itself emits Python floats. Numeric strings, bytes, complex values, and arbitrary float-convertible objects are rejected. Values still convert to the established float report representation.

The consolidated OOS boundary documentation now records this compatibility contract. No thresholds, defaults, identity pins, or artifacts changed.

## Verification

```text
python -m pytest tests/test_oos_validation_18.py::TestSampleAndRR -q
15 passed, 34 subtests passed; exit 0.

python -m pytest tests/test_phase30_oos_evidence.py::TestPhase30Isolation -q
2 passed; exit 0.

python scripts/generate_manifest.py --verify --strict
MANIFEST_PASS (0 problems), 2719 entries before this report was added.

git diff --check
exit 0.
```

Both test commands reported pristine snapshot starts and no test-created files. The full OOS module and repository suite were not rerun for this type-contract change. The latest full OOS module result is 39 passed, 2 known identity failures, 34 subtests passed. No artifact builder was executed.

## Changed paths

- `core/research/oos_validation/report.py` — restrict P&L amounts to recognized real numeric types and `Decimal`.
- `tests/test_oos_validation_18.py` — reject arbitrary float-convertible objects while retaining integer acceptance.
- `docs/production/OOS_REPORTING_BOUNDARY_CONSOLIDATION.md` — update the type compatibility statement.
- `docs/production/OOS_NUMERIC_TYPE_ALLOWLIST_MILESTONE.md` — this record.
- `BUILD_MANIFEST.sha256` — canonical regeneration after the source and documentation changes.

No commit or push was made. Existing unrelated worktree changes remain intact.

## Open risks

- **P0 OPEN:** historical Delta credential exposure remains unresolved pending independent provider-side revocation/rotation evidence; LIVE remains NO-GO.
- **P1 OPEN:** strategy identity drift remains unregistered against the recorded Phase 206 observation; keep historical pins unchanged.
- **P1 OPEN:** Windows Phase 206/207 capture persistence remains fail-closed.
