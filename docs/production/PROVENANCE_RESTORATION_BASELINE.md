# Provenance Restoration and Reproducible Baseline

**Date:** 2026-11-20 (Asia/Calcutta)  
**Purpose:** Record the completed provenance, reconciliation, baseline, and design milestone. No application behavior was changed.

## Repository identity

| Check | Verified result |
|---|---|
| Authentic repository | `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT.git` |
| Verified remote `main` | `501014b59ce2d325846eb751ea2d407a42f5a49f` |
| Starting `HEAD` | `501014b59ce2d325846eb751ea2d407a42f5a49f` |
| Branch | `codex/production-hardening-next` |
| Branch starting SHA | `501014b59ce2d325846eb751ea2d407a42f5a49f` |
| PR #59 | Merge commit `501014b59ce2d325846eb751ea2d407a42f5a49f` is an ancestor of `HEAD` (the same commit here). |
| Remote URL | `origin` fetch and push both point to the repository URL above. |
| Exact-SHA CI | 8 of 8 checks completed successfully: `full-repository-suite`, `phase206`, `repository-secret-scan`, `focused-execution-safety`, `Paper data gate` on Ubuntu and Windows, and `Option-chain validation` on Ubuntu and Windows. The API check-runs response was queried for this exact SHA. |

No commit was created. The branch remains based on verified `main`; it is not a claim that the worktree is clean.

## Preserved export and reconciliation

The original export at `C:\Users\Admin\Downloads\ORIGINAL-QUANTENGINE-30OCT-main\ORIGINAL-QUANTENGINE-30OCT-main` was not deleted, renamed, overwritten, or initialized as a Git repository. Its `docs/production/REPOSITORY_FORENSIC_BASELINE.md` and `BUILD_MANIFEST.sha256` remain preserved.

The file-by-file reconciliation and classifications A–E are in `EXPORTED_TREE_RECONCILIATION.md`. The 1,167 omitted generated/cache paths are enumerated in `EXPORTED_TREE_OMITTED_GENERATED_FILES.txt`. No local-only application source, configuration, script, or research changes were found. The forensic baseline was copied unchanged because it was absent from authentic `main`. The authentic branch manifest was regenerated with `python scripts/generate_manifest.py --write BUILD_MANIFEST.sha256` after retaining the report set; `python scripts/generate_manifest.py --verify --strict` passed with `MANIFEST_PASS (0 problems)` and 2,688 manifest entries.

## Reproducible environment and tests

- OS: Windows; Python `3.12.10`; pytest `9.0.3`.
- Direct dependencies pinned by `requirements.txt`: `httpx 0.28.1`, `websockets 12.0`, `python-dotenv 1.2.2`, `pandas 2.2.2`, `numpy 2.1.1`, `pyarrow 23.0.1`, and `pytest 9.0.3`. Full installed package inventory is preserved in the external `pip-freeze.txt` log.
- Collection command `python -m pytest tests/ --collect-only -qq --no-header`: 5,444 tests collected, exit 0; 2 existing `PytestCollectionWarning` notices.
- Canonical command from `pytest.ini`, `python -m pytest tests/ -q`: **5,316 passed, 61 failed, 67 skipped, 462 subtests passed, 2 warnings**, exit 1, 37m54s. Snapshot guard: 5,444 tests, `tree_pristine_at_session_start=true`, no files added by tests, no restores.
- Focused Phase206: **28 passed, 11 failed**, exit 1. Focused Phase207: **13 passed, 32 failed**, exit 1. Their captured logs are `C:\Users\Admin\Projects\quantengine-baseline-logs\phase206.txt` and `phase207.txt`.
- Full run log: `C:\Users\Admin\Projects\quantengine-baseline-logs\full-suite.txt`. Environment, package inventory, and collection outputs are in the same external log directory.

All 43 Phase206/207 failures have the same fail-closed error in `_open_capture_plan_directory`: Windows Python lacks `os.O_NOFOLLOW` or `os.O_DIRECTORY`. They are one confirmed platform-compatibility defect, not 43 independent defects. The remaining 18 failures are repository-state/integrity assertions in `test_researcher_11g_n.py` through `test_researcher_11g_u.py` (16), `test_researcher_15.py` (1), and `test_stage4_paper_certification.py` (1). These tests assert a prescribed clean tree, expected files, no production paths, or unchanged research bytes; the milestone’s required uncommitted reports and regenerated manifest violate those fixture expectations. The output retains each exact failing test name. No tests were skipped or weakened to obtain these results.

## Security scans and credential status

- Current-tree secret scan: `python scripts/security/scan_secrets.py` passed (`SECRET_SCAN_PASS`).
- History-aware secret scan: `python scripts/security/scan_secrets.py --check-history` passed on the complete authentic Git history (`SECRET_SCAN_PASS`). This does not prove provider-side credential revocation.
- The historical Delta credential remains treated as compromised until the account owner independently verifies rotation or revocation. No credential was used or rotated. QuantEngine remains PAPER/RESEARCH ONLY; LIVE is NO-GO.

## Updated P0/P1 defect register

| Priority | Status | Defect / evidence | Gate |
|---|---|---|---|
| P0 | Open, external evidence required | Historical Delta credential exposure. Repository scans do not prove provider-side revocation. | Account owner independently confirms provider-side rotation/revocation; continue to treat the credential as compromised. LIVE remains NO-GO. |
| P1 | Confirmed, implementation pending design review | Capture persistence refuses Windows because required POSIX flags are unavailable. 43/43 focused Phase206/207 failures share this cause; POSIX descriptor-relative symlink, traversal, exclusive-create, and immutable-publication protections must remain. | Review `WINDOWS_CAPTURE_DIRECTORY_SECURITY_DESIGN.md`; then implement and prove equivalent Windows handle-relative/reparse/ACL protections, or document and retain fail-closed platform limitation. |
| P1 | Open, independent follow-up | 18 full-suite repository-integrity failures caused by expected milestone worktree additions and manifest refresh. | Resolve test fixture/tree assumptions in a later approved engineering task; do not conceal with skips or weakened assertions. |

## Windows design review gate

`WINDOWS_CAPTURE_DIRECTORY_SECURITY_DESIGN.md` records existing POSIX guarantees, Windows limitations, a candidate handle-relative NT filesystem design, alternatives rejected as insecure, adversarial tests, and a fail-closed acceptance gate. It is a design only. No application-code change was made. Implementation awaits review and approval.
