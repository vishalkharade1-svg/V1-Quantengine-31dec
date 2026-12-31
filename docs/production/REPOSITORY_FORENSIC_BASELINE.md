# QuantEngine Repository Forensic Baseline

**Assessment date:** 2026-11-20 (Asia/Calcutta)  
**Assessment scope:** Initial repository baseline only; not a production certification.

## Provenance and environment

| Item | Status | Evidence |
|---|---|---|
| Local repository identity | **BLOCKED BY EXTERNAL EVIDENCE** | The supplied directory contains the source tree but no `.git` directory. `git status`, `git branch`, `git rev-parse`, `git remote`, and `git log` fail with “not a git repository”. It appears to be an exported/downloaded source tree. |
| Branch, starting SHA, remote, local modifications, tags | **UNKNOWN** | Cannot be established without repository metadata. Do not infer these from filenames, manifests, or reports. |
| PR #59 merge | **VERIFIED** | GitHub PR metadata reports PR #59 merged, merge commit `501014b59ce2d325846eb751ea2d407a42f5a49f`, base SHA `7a25157a809a5ffdf366d8ecaf58c5a05896e3f4`, head SHA `c885b504e84acde00c1c54ea0c3925180b1a3f43`. Remote current `main` HEAD could not be fetched during this assessment. |
| Local tree corresponds exactly to that merge | **PARTIALLY VERIFIED** | The tree contains the PR #59 option-chain and paper-data-gate files, and its strict manifest validates. Missing Git metadata prevents commit identity confirmation. |
| File inventory | **PARTIALLY VERIFIED** | `rg --files` reports 2,651 files. This is an exported-tree count, not a Git tracked-file count. |
| Runtime | **VERIFIED** | Python 3.12.10; pytest 9.0.3 installed. Full dependency installation state is **UNKNOWN**; no clean-environment install was attempted. |
| Test configuration | **VERIFIED** | `pytest.ini` names `tests/` and explicitly sets `python -m pytest tests/ -q` as the canonical command. |

## Inspected areas

- Root: `README.md`, `main.py`, `requirements.txt`, `pytest.ini`, `.env.example`, `.gitignore`, implementation-state and status documents.
- Core architecture: `core/` hierarchy, `docs/PIPELINE_DEPENDENCY_GRAPH.md`, Phase 208 real-time gate integration note, risk and execution references in `IMPLEMENTATION_STATE.md`.
- Quality and delivery controls: `.github/workflows/`, `scripts/security/scan_secrets.py`, strict source-manifest generator and `BUILD_MANIFEST.sha256`.
- Domain areas identified in the source tree: `core/{analytics,exchanges,execution,history,live,options,paper_trading,reconciliation,registry,research,risk,runtime}`, `backtesting/`, `config/`, `data/`, `research/`, `risk/`, and `tests/`.

This is an initial, targeted review. It does not claim that every execution call path, adapter, test, or research artifact has been manually audited.

## Baseline checks

| Check | Result |
|---|---|
| Strict manifest: `python scripts/generate_manifest.py --root . --verify --strict` | **PASS**, `MANIFEST_PASS (0 problems)` |
| Working-tree secret scan: `python scripts/security/scan_secrets.py` | **PASS**, `SECRET_SCAN_PASS` |
| History-aware secret scan: `python scripts/security/scan_secrets.py --check-history` | **BLOCKED**, `SECRET_SCAN_ERROR scan_incomplete refusing_to_pass`; this folder has no Git history. This says nothing about whether GitHub history is clean or credentials were revoked. |
| Test collection: `python -m pytest tests/ --collect-only -qq --no-header` | **PASS**, 5,444 tests collected; exit 0; two `PytestCollectionWarning` notices for dataclass names beginning with `Test`. |
| Canonical full suite: `python -m pytest tests/ -q` | **FAIL**, 5,305 passed, 96 skipped, 43 failed, 462 subtests passed, 2 warnings; 38m32s. The run completed with snapshot guard `tree_pristine_at_session_start=true`. All 43 failures are in `test_phase206_historical_capture_pipeline.py` / `test_phase207_durable_capture_resume.py` and share `CapturePersistenceError: platform lacks no-follow directory operations` from `_open_capture_plan_directory` because this Windows Python build does not expose `os.O_NOFOLLOW` / `os.O_DIRECTORY`. Classify as a confirmed Windows compatibility defect in this code path, not as 43 independent logic defects. |
| Strict manifest after adding/updating this report | **PASS**, `MANIFEST_PASS (0 problems)` after regenerating `BUILD_MANIFEST.sha256` (2,684 entries). |
| CI state for current remote `main` | **UNKNOWN**; GitHub API fetch was unavailable. PR #59's description reports 30 required checks passed on its exact head, which is not proof of current `main` CI. |

## Initial architecture map

The repository documents a candle-to-pipeline-to-decision flow in `docs/PIPELINE_DEPENDENCY_GRAPH.md`. Current code areas indicate separate ingestion/normalization (`core/exchanges`, `core/history`, `data`), pipeline and features (`core/pipeline`, `core/indicators`, strategy setup and decision modules), risk (`core/risk`, `risk`, `config`), live adapters and order handling (`core/live`, `core/exchanges/delta`, `core/execution`), paper/replay/backtesting (`core/paper_trading`, `core/replay`, `core/backtesting`, `backtesting`), and reconciliation/persistence (`core/reconciliation`, `core/registry`, `core/runtime`). This is a directory-level map, not proof that all runtime paths follow the documented sequence.

PR #59 added `core/options/` analytics, option-chain assembly and normalized market-data/paper-data quality gate components. Its PR description explicitly states that these are analysis and paper-intake controls, options are not supported strategy products, and no live-write authority was added.

## Evidence-based findings

1. **DEFECT CONFIRMED — provenance cannot be certified from the supplied folder.** No Git metadata means no exact starting commit, worktree delta, remote state, history scan, or safe development branch can be established. Do not initialize a synthetic repository or claim a clean branch as a substitute.
2. **BLOCKED BY EXTERNAL EVIDENCE — historical credential remediation.** Current-tree secret scan passes, but history is unavailable and provider-side credential rotation/revocation cannot be proven locally. Treat the historically exposed credential as compromised until the account owner independently confirms rotation/revocation. Live remains NO-GO.
3. **PARTIALLY VERIFIED — option-chain and paper-data merge.** PR #59 is merged and its artifacts are present in the supplied tree. Its paper freshness gate is optional: `market_data_max_age_seconds=None` preserves legacy behavior in `docs/architecture/PHASE208_CANONICAL_REALTIME_ENGINE.md`. Therefore presence of the gate does not establish that all paper/realtime entrypoints enable it.
4. **PARTIALLY VERIFIED — cost assumptions.** Existing docs describe zero commission/slippage in some research/backtest evidence. Venue-specific production costs remain unverified; zero-cost results cannot support profitability or production claims.
5. **UNKNOWN — exchange-write and cancellation chokepoint coverage.** An end-to-end enumeration of all adapter writes/cancellations and proof of one authoritative gate has not yet been completed.
6. **UNKNOWN — restart/reconciliation completeness, partial fills, WebSocket gap recovery, market-data freshness coverage, strategy hash reproducibility, and untouched OOS evidence.** Historical documents report limitations, but each requires revalidation against exact current source and runnable evidence.
7. **VERIFIED — source manifest and current-tree secret scan pass.** These checks do not establish history cleanliness, provider revocation, safety of execution, or profitability.
8. **DEFECT CONFIRMED — Windows historical-capture/recovery tests fail closed before fixture work.** The shared no-follow-directory capability guard rejects the platform. Preserve the symlink/permission security property while designing a Windows-compatible implementation or an explicitly platform-scoped contract; do not weaken the security checks to obtain green tests.

## Release posture and initial gates

| Gate | Status | Reason |
|---|---|---|
| A. Repository integrity | **BLOCKED** | No Git metadata; no reproducible dependency-install evidence; full suite not yet finalized. |
| B. Security | **BLOCKED** | Historical exposure and independent revocation evidence unresolved; history scanner cannot run here. |
| C. Mathematical correctness | **YELLOW** | Existing RR/risk controls are documented, but independent end-to-end validation is outstanding; 6.0 research threshold must not be weakened. |
| D. Data integrity | **YELLOW** | PR #59 supplies validation components; optional-by-default activation means coverage is not universal. |
| E. Execution integrity | **BLOCKED** | Full write/cancel-path and recovery audit outstanding. |
| F. Paper realism | **BLOCKED** | Venue economics and full paper write-isolation verification remain incomplete. |
| G. Research validity | **BLOCKED** | No independently reproduced untouched OOS evidence established. |
| H. Operational reliability | **YELLOW** | Monitoring/recovery components exist, but completeness and bounded-resource behavior are not verified. |
| I. Release verification | **BLOCKED** | Exact commit, current-main CI, cross-platform results, dependency reproduction, and full-suite outcome unresolved. |

**Recommendation:** PAPER/research only, with live execution disabled. No evidence here establishes a trading edge.

## Prioritized defect register and plan

### P0 blockers

- Restore/use an authentic Git checkout on the intended branch, preserve any local changes, establish exact SHA and remotes, and create an isolated development branch before source edits.
- Complete history-aware secret scanning without printing secret material; obtain independent owner evidence of credential revocation/rotation. Do not attempt credential use or automatic rotation.
- Prove every account-exposure-changing exchange action, including cancellation, passes the same fail-closed safety gate; prove paper mode has zero exchange writes.
- Establish current CI and full-suite baseline tied to exact commit; triage rather than mask each failure.

### P1 work, sequenced after P0 provenance

1. Map entrypoints and all exchange write/cancel call sites; document the control flow and focused negative tests.
2. Revalidate risk geometry, independently recomputed RR, sizing/precision, non-finite rejection, fees/slippage/funding, and accounting.
3. Trace quality validation from each market-data source through paper and real-time entrypoints; test stale, future, duplicate, sequence-gap, malformed and recovery cases.
4. Audit reconciliation, durable journal and restart/crash states, especially unknown acknowledgements and partial fills.
5. Audit backtest causal alignment, fill assumptions, cost overlays, hash reproducibility, frozen artifacts and OOS evidence.
6. Audit PR #59 options analytics and define a separate SENSEX research recorder architecture with 101 completed four-minute observations for the stated prior-100-bar volume comparison.
7. Reproduce dependency install and Windows/Linux CI; update authoritative documentation only with observed evidence.

Acceptance criteria for the next milestone: exact Git provenance, full baseline results and failure classification, complete execution-path map, history scan result, and an owner-evidence record that keeps security status blocked until revocation is independently verified.
