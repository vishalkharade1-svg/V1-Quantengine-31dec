# Research Acquisition Provenance Validation

**Date:** 2026-11-21  
**Repository:** `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (uncommitted worktree)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Finding

The Phase17 `ProvenanceManifest` previously validated only that acquisition status belonged to a fixed vocabulary and that `int(row_count)` was non-negative. That admitted booleans, fractional values, and numeric strings for row counts, and did not validate required identity text, SHA-256 format, timestamp ordering/range, or consistency between empty/non-empty row counts and actual bounds. The lower-level `manifest_id()` accepted arbitrary mapping values and relied on JSON `default=str`, which could turn unsupported values into representation-dependent hashes.

## Change

- Validate identity/schema strings as non-empty strings.
- Require requested bounds and row count to be non-negative integers, excluding booleans; require requested end after requested start.
- Validate actual bounds as a pair of non-negative integers ordered within the requested range.
- Require non-empty row sets to carry actual bounds and empty row sets to omit them.
- Require `EMPTY` to have zero rows and `COMPLETE` to have rows.
- Validate dataset identity as exactly 64 lowercase hexadecimal SHA-256 characters.
- Validate `fetched_at` as a string while keeping it outside `canonical_dict()` and the manifest ID.
- Validate generic `manifest_id()` mappings through the same canonical field contract before hashing.
- Adjust the existing status-vocabulary test so its `EMPTY` fixture describes a valid empty acquisition.

Valid existing manifests retain the same canonical fields and hash algorithm. No research artifacts or historical identities were rewritten.

## Verification

```text
python -m pytest tests/test_research_provenance_validation_phase1.py tests/test_oos_feasibility_17.py -k 'provenance or manifest' -q
```

Result: **27 passed, 22 deselected**, exit code 0, 6.35 seconds. Snapshot guard reported 2,702 covered files, a pristine start, and no test-created files. Strict manifest verification passed before the run.

The Phase17 artifact builder was not run because it writes the research artifact and depends on local acquisition inputs. The latest canonical full-suite run predates this validation change and remains 5,339 passed, 58 failed, 67 skipped, 2 warnings, and 462 subtests passed; exit code 1.

## Risks and limitations

- `COMPLETE` denotes acquisition completion and does not itself prove gap-free market data; `audit_quality` provides separate measurements.
- Hash format validation does not prove the hash matches any dataset unless the caller recomputes and compares it.
- The canonical contract remains limited to the existing fields; it does not add venue authenticity or acquisition-signature evidence.

## Changed files

- `core/research/acquisition/provenance.py` — strict typed and cross-field manifest validation.
- `tests/test_oos_feasibility_17.py` — make the `EMPTY` status fixture semantically valid.
- `tests/test_research_provenance_validation_phase1.py` — malformed field, range, status, and generic mapping tests.
- `docs/production/RESEARCH_PROVENANCE_VALIDATION_MILESTONE.md` — this evidence record.
- `BUILD_MANIFEST.sha256` — canonical regeneration.
