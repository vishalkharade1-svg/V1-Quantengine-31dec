# Canonical Strategy Identity Across Checkout Line Endings

**Date:** 2026-11-21  
**Repository:** `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (uncommitted worktree)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Finding

The read-only strategy digest recertifier normalized CRLF bytes to LF, but the Phase17, Phase18, and Phase19 artifact builders hashed raw bytes. A Windows checkout with line-ending conversion could therefore produce a different strategy identity from an LF checkout even when source text was identical. The current workspace uses LF bytes, so the old and canonical procedures produced the same current digest; this was a latent cross-checkout reproducibility defect.

## Change

- Extended the existing `core/research/strategy_identity.py` module as the shared authority for the frozen nine-file ordered source set and digest construction, preserving its Phase165 APIs and frozen-era risk constants.
- Centralized the documented representation: raw source bytes with CRLF normalized to LF; per-file SHA-256 values concatenated in frozen order; SHA-256 of the concatenated hex string.
- Updated the read-only recertifier, Phase17–19 artifact builders, and Phase64 recertification audit to use that shared procedure.
- Added a fixture test proving LF and CRLF trees produce the same digest and a wiring test proving the Phase17–19 builders call the shared digest.
- Historical strategy digests and research artifacts were not changed. Artifact builders were not run; they can write results and require historical inputs that are incomplete in this checkout.

## Verification

Focused command:

```text
python -m pytest tests/test_strategy_identity_cross_platform_phase9.py tests/test_digest_recertification_phase8.py tests/test_authoritative_path_phase7.py -q
```

Result: **16 passed, 1 skipped**, exit code 0, 4.56 seconds. Snapshot guard reported 2,698 covered files, a pristine start, and no test-created files. Strict manifest verification passed before the run.

The three artifact-builder digest functions were exercised by the wiring test and matched the shared current-source digest. The read-only command `python scripts/recertify_strategy_digest.py` reported canonical digest `63c712f9d4d6a3966a58fb71ed8db3c0e66b6e2d3b75303a1dad65938ba566b3`, `MATCHES_RECORDED: False`, and `STATUS: BLOCKED` with the existing historical-evidence reasons. No research artifact or historical pin was written.

An additional compatibility command, `python -m pytest tests/test_strategy_identity_separation_phase165.py tests/test_strategy_identity_cross_platform_phase9.py tests/test_digest_recertification_phase8.py -q`, completed with **12 passed, 1 failed** in 2.93 seconds. The sole failure is the already documented unregistered historical strategy-core identity (`2fab896a09532bdacc36c3c2fc568f441494af2ad4254de36612fec4a888a678` versus pinned `f79aa68f87002fb692d4fa985dfa5da23ba46ab77dbbf348e94232069ec4879e`); the dedicated CRLF-invariance, builder-wiring, and recertification tests passed. This matches the known full-suite identity failure and was not changed or repinned.

## Research identity status

Canonical line-ending handling removes one source of environment-dependent digest drift. It does not resolve the existing mismatch between current strategy source and historical pins, establish historical replay reproducibility, or satisfy the missing Phase-7 input requirement. No performance conclusion follows from this change.

## Changed files

- `core/research/strategy_identity.py` — shared canonical strategy identity function and ordered source list.
- `scripts/recertify_strategy_digest.py` — use shared digest implementation.
- `scripts/build_phase17_artifact.py`, `scripts/build_phase18_artifact.py`, `scripts/build_phase19_artifact.py` — use the same canonical digest as the recertifier.
- `scripts/audit_phase64_strategy_recertification.py` — use the shared digest implementation.
- `tests/test_strategy_identity_cross_platform_phase9.py` — LF/CRLF invariance and builder wiring regression tests.
- `docs/production/RESEARCH_IDENTITY_LINE_ENDING_MILESTONE.md` — this evidence record.
- `BUILD_MANIFEST.sha256` — canonical regeneration.
