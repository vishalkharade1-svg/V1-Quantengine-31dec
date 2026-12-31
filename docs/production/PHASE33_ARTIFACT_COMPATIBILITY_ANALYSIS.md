# Phase 33 Frozen Artifact Compatibility Analysis

**Date:** 2026-11-23 (Asia/Calcutta)  
**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**Decision:** preserve the frozen artifact; migration is not authorized.

## Evidence retained from Milestone 1

The canonical failure register identifies one failing node:
`tests/test_phase33_oos_readiness_snapshot.py::TestPhase33Snapshot::test_rerun_preserves_canonical_content`.

The prior audit ran the builder with output redirected to an external temporary file, not to the historical artifact. The generated output differed from `research/results/phase33_oos_readiness_snapshot.json` in two ways:

1. It added `quality.integrity.invalid_volume: 0` and `quality.integrity.irregular_intervals: 0`.
2. It changed `quality.integrity.monotonic` from `true` in the frozen artifact to `false` in current output.

The prior audit recorded artifact SHA-256 `D5CB5F8B93E9A6E51279162B813DF82C5DDDA9EA2BECD38BCFE70C4B7C69E1C4` and an empty artifact Git diff after the snapshot guard. This milestone did not rerun the builder or rewrite the artifact; the statement above is inherited evidence, not a fresh reproduction.

## Compatibility assessment

The two new fields indicate an expanded quality schema. The monotonicity change is semantic: current quality analysis flags the supplied sequence as non-monotonic under its current ordering contract, while the frozen result recorded monotonicity as true. The difference cannot be called harmless schema growth until the timestamp ordering convention, frozen input bytes, and intended reader behavior are compared explicitly.

The frozen artifact and current builder therefore represent different contracts. Updating expected JSON or its hash would erase historical evidence and could make a changed quality rule appear backward compatible. No such change is made here.

## Required migration evidence

Before any separately authorized migration:

1. Record the exact input dataset hash, row order, timestamp units, and builder/code revision for both the frozen artifact and proposed output.
2. Explain why the monotonicity result changed and whether input bytes or quality semantics changed.
3. Define schema versioning and how old readers handle the added fields.
4. Preserve the old artifact byte-for-byte and produce a separately named/versioned new artifact.
5. Test deterministic repeated builds, compatibility readers, and a reviewable field-level diff.
6. Keep old and new research results distinct; do not present a migrated artifact as the historical run.

## Status

Classification: **HISTORICAL ARTIFACT COMPATIBILITY DIFFERENCE — confirmed by prior external-output comparison; not freshly reproduced in Milestone 2.** Confidence is high for the recorded difference and medium for its root cause. Artifact migration remains blocked pending a separate reviewed and authorized versioned migration. No artifact builder was run in this milestone.

## Milestone 3 status

The Phase 33 builder and frozen artifact were not rerun in Milestone 3 because the task prohibits rebuilding the historical artifact. The prior external-output comparison remains the evidence; no new reproduction is claimed. The frozen artifact hash and content are not intentionally changed by this milestone. Any future comparison must direct generated output to an isolated external path and must not overwrite the canonical artifact.

## Milestone 4 evidence

The checked-in artifact remains at SHA-256 `D5CB5F8B93E9A6E51279162B813DF82C5DDDA9EA2BECD38BCFE70C4B7C69E1C4`. The three read-only tests (`test_artifact_exists_and_is_blocked`, `test_snapshot_binds_current_dataset`, and `test_no_hypothesis_or_execution`) passed in 1.90 seconds on the current tree. The test `test_rerun_preserves_canonical_content` was not run: inspection confirms it invokes `scripts/build_phase33_oos_readiness_snapshot.py`, whose `OUT` constant points directly to the frozen artifact. Running it would rewrite that artifact before comparing bytes. No builder was run in Milestone 4, and the M3 external-output field/monotonicity difference remains inherited evidence rather than a fresh reproduction. The artifact hash above was recomputed after the safe tests and remained unchanged.
