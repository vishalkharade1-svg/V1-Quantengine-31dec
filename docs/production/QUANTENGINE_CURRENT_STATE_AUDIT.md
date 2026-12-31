# QuantEngine Current State Audit

**Assessment date:** 2026-11-23 (Asia/Calcutta)  
**Repository:** `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`  
**Branch / HEAD:** `codex/production-hardening-next` / `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Remote main at check time:** same SHA as local HEAD  
**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**Starting tree:** 0 staged; 72 modified tracked paths; 61 untracked files; 83 short-status entries.

## Evidence labels

- **Verified current:** checked against this checkout, exact tree, or a command completed in this audit.
- **Historical:** an earlier report/test observation, not a fresh guarantee for current runtime behavior.
- **User-reported/approved:** explicit project-owner choices recorded in the current owner decision register.
- **Source observation:** traced in source, but not by itself a runtime guarantee.
- **Unknown:** this audit did not establish the claim or required external evidence is absent.

## Repository provenance and preservation

The authentic Git checkout is at the path above. `origin` is `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT.git`. Local branch is `codex/production-hardening-next`; local HEAD is `501014b59ce2d325846eb751ea2d407a42f5a49f`. A read-only `git ls-remote origin refs/heads/main` returned that same SHA. The checkout is not shallow and contains 617 commits reachable from local refs. The starting status is dirty and contains extensive prior user work; this audit did not reset, clean, stash, switch branches, commit, or push.

Preservation snapshot: `C:\Users\Admin\Projects\quantengine-milestone0-preservation-20261123-130414`. It contains the initial porcelain status, branch/HEAD, staged and unstaged patches, modified tracked-file hashes, untracked-file hashes, Python environment, canonical suite log, and the exact failing node IDs. After the suite and focused checks, all 72 initially modified tracked files and all 61 initially untracked files remained present and hash-identical to the snapshot. No additional status paths appeared. One suite test invoked the Phase 33 artifact builder; the artifact's worktree Git blob remained identical to `HEAD` (`60499e579f02fe59d15c98ad803ce29f9cdc23df`), so no artifact content changed.

## Current checks and environment

| Check | Current result |
|---|---|
| `python scripts/generate_manifest.py --verify --strict` before test run | PASS, `MANIFEST_PASS (0 problems)` |
| Manifest entries | 2,744 |
| Current-tree secret scan | PASS, `SECRET_SCAN_PASS` |
| Reachable-history secret scan | PASS, `SECRET_SCAN_PASS`; scanner rule coverage is narrower than arbitrary binary/text secret search |
| Staged secret scan | PASS, `SECRET_SCAN_PASS`; no staged paths existed |
| Canonical command | `python -m pytest tests/ -q` |
| Canonical suite | FAIL, 5,455 passed, 96 skipped, 68 failed, 2 warnings, 502 subtests passed; 2,447.41 seconds reported by pytest (40:51 wall clock); exit 1 |
| Independent identity test: historical pin | FAIL, 1 failed in 4.85s; current strategy-core digest `a626762473c8c51a9163464142c851b655ad26489e0e2d7f8296ad70179d020e`, expected observation `f79aa68f87002fb692d4fa985dfa5da23ba46ab77dbbf348e94232069ec4879e` |
| Independent identity test: mutation after runs | FAIL, same observed/expected digest mismatch; 1 failed in 4.93s |
| SENSEX journal module | PASS, `python -m pytest tests/test_expiry_squeeze_recorder.py -q`: 10 passed in 7.41s |
| Current CI evidence for HEAD | GitHub combined status returned no status checks; PR-triggered workflow-run lookup returned no runs. This is **no attached CI evidence**, not a passing CI result. |

Exact full-suite failure node IDs are preserved in `canonical-failing-nodeids.txt` in the external snapshot. Failure groups: 43 Phase 206/207 capture/recovery tests; 15 historical/versioned strategy-identity tests; 4 Git-evidence-mode contract tests; 3 secret-scanner canary tests; 2 realtime gate-wiring tests; 1 Phase 33 artifact determinism test. The Phase 206/207 failures reach the fail-closed guard `platform lacks no-follow directory operations` on Windows. The artifact determinism test ran its builder but left the pinned artifact byte-identical to HEAD. The secret-scanner CLI passes, while tests that require it to detect synthetic history/staged canaries fail; the scanner contract is therefore not validated by CLI pass alone.

Runtime: Windows, 64-bit CPython 3.12.10, pytest 9.0.3. `requirements.txt` pins cryptography 46.0.4, but the installed environment has cryptography 50.0.1. The installed environment includes an unrelated editable package and many additional packages; no clean dependency installation was attempted. Other direct pins observed installed include httpx 0.28.1, websockets 12.0, python-dotenv 1.2.2, pandas 2.2.2, numpy 2.1.1, pyarrow 23.0.1, pytest 9.0.3. See the external `pip-freeze.txt` snapshot for the complete environment.

## Security evidence

The current-tree and reachable-history scanner commands completed successfully without printing credential values. The scanner code reports only path, line, rule, or commit IDs. Its current scope is known credential assignment patterns and recognized key labels; it is not a general proof that arbitrary bytes, backups, forks, exported archives, or every provider-side secret copy are clean.

Earlier security records, including `docs/stage123_final_report.md`, `docs/stage4_recertification_report.md`, and `docs/audit/QUANTENGINE_AUDIT_2026-09-14.md`, describe a historical Delta credential exposure and unresolved owner-side revocation/rotation. The current history scanner did not identify a matching known assignment in reachable history, which conflicts with those historical records. This discrepancy could reflect later history changes, scanner coverage, or a different exposure location; this audit does not infer which. The exact previously exposed credential is not reproduced. Provider-side revocation, rotation, account activity review, backup/archive purging, and the status of external clones remain **UNKNOWN**. Treat the credential as compromised. Required external action: the account owner independently confirms provider-side revocation/rotation and reviews account activity through the provider, without sharing the secret. No credential was accessed, rotated, or changed.

## Strategy identity and research reproducibility

`core/research/strategy_identity.py` uses a fixed ordered file list and hashes each file's bytes after CRLF-to-LF normalization. It then hashes the concatenated per-file SHA-256 strings. This identity is content-based, not a filesystem enumeration or JSON ordering digest.

The historical Phase 206 source observation at commit `5a539083bdcc0560bbe52ffea1793331889da2c5` reproduces exactly: strategy core `f79aa68f…`, runtime infrastructure `656c376a…`, and legacy nine-file `ab888553…`. Current worktree values are strategy core `a6267624…`, runtime infrastructure `e03310ba…`, and legacy nine-file `77110000…`. CRLF-to-LF normalization does not remove the mismatch. Compared with that source commit, current strategy-core bytes differ in `core/setup/decision_engine.py`, `core/risk/risk_engine.py`, and `config/risk_settings.py`; runtime-infrastructure bytes differ in `core/backtesting/accounting.py` and `core/paper_trading/paper_trading_engine.py`. The risk setting changes the active minimum RR from 1.0 to 6.0; the other listed source changes include captured-policy/lifecycle behavior. This is a substantive, unregistered strategy/runtime source change, not merely line-ending drift. The prior root-cause report's current digest `2fab896a…` is stale for this tree. Historical pins remain unchanged.

The separate legacy recertification command reports recorded `c52e648c…` versus current `77110000…` and status BLOCKED. This legacy composite is a different identity from the Phase 206 strategy-core observation. Existing OOS artifacts do not establish current-source recertification. No OOS calculation, artifact builder, or pin update was authorized as research validation.

## PAPER portfolio and lifecycle status

The current owner register records PR1 and PR3 approved; PR2 direction and PR4 lifecycle semantics approved with open details; PR5–PR10 undecided. One shared ₹2,000 portfolio and realized-net-P&L headline rules are approved at the recorded level. One portfolio-scoped SQLite database is a technical recommendation only; PR5 is not approved.

Current implementation documents and source show H3 only partially integrated. The canonical realtime route uses per-instrument PAPER runtimes/stores, and recovery with an open Trade requiring external portfolio reservation release fails closed because shared reservations are not durably authoritative/reconstructed. M1 duplicate completed-candle keys, M2 capture-reference ambiguity, M3 missing/zero initial-stop validation, M4 broader schema/transaction/event-integrity validation, and L1 context schema validation remain documented open findings. No global portfolio recovery barrier or cross-instrument shared reservation persistence is established. Process-crash tests do not prove OS-crash or power-loss durability.

## SENSEX expiry-squeeze recorder status

The repository already contains `core/research/expiry_squeeze/recorder.py`, `docs/research/PHASE208_EXPIRY_SQUEEZE_RECORDER.md`, and `tests/test_expiry_squeeze_recorder.py`; the focused test module passes. The current recorder is a provider-neutral, append-only JSONL journal with UTC timestamp normalization, strict JSON, event hash chaining, candidate/rejection records, explicit `action_authorized=false`, size/event limits, restart verification, and one-writer **documented** intent. It is not a provider connector, option-universe discovery engine, feature/candle pipeline, or future-label generator. No configured BSE/NSE SENSEX provider was identified. The 101-completed-4-minute-bar history requirement is documented; 4-minute aggregation, 101-bar enforcement, volume-baseline chronology, liquidity/index confirmation, future labels, and offline replay are not implemented in this package. The ₹8.90 price and 71400 PE remain examples only and must not become hard-coded rules.

## Cost-model status

`core/risk/costs.py` documents explicit zero-cost production defaults and a paper profile whose configuration also defaults to zero unless provisioned. `CostSpec` distinguishes known/unknown and describes explicit zero/configured simulation/venue-verified. Current config sets production commission-per-trade, commission rate, and slippage to zero; no venue source is attached by these defaults. `core/backtesting/accounting.py` subtracts commission and slippage; the simulator optionally accounts for funding. Research scenario ladders are separate. This audit does not validate the realism of any nonzero configuration. Default zero-cost results are not profitability evidence.

## Subsystem register

These statuses describe the scope of this audit, not module existence. No subsystem is marked VERIFIED unless the relevant contract was exercised end-to-end here.

| Subsystem | Status | Current evidence / gap |
|---|---|---|
| Indicators and numerical stability | UNKNOWN | No subsystem-specific numerical audit in this milestone. |
| Market structure and swing logic | UNKNOWN | No causal/edge-case audit completed. |
| Wyckoff and order-flow features | UNKNOWN | No SENSEX-specific verified order-flow source or current end-to-end audit. |
| Options analytics and option-chain data | PARTIALLY VERIFIED | Existing Phase 208/option components exist; no full provider-to-feature-to-label validation. |
| Exchange market-data adapters | PARTIALLY VERIFIED | Delta adapters exist; provider-independent SENSEX feed is not configured. |
| Execution lifecycle and write gates | PARTIALLY VERIFIED | PAPER H3 is open; canonical suite has route-gate regressions and historical-capture Windows failures. No fresh live-write certification. |
| Partial fills and reconciliation | UNKNOWN | Components and historical reports exist; current complete lifecycle contract not independently established. |
| Backtesting and look-ahead control | PARTIALLY VERIFIED | Causal-feature tests exist, but full historical protocol, costs, and current identity are not recertified. |
| Walk-forward/OOS validation | PARTIALLY VERIFIED | Type/provenance hardening exists; current strategy identity is unregistered and suite has identity failures. |
| Data provenance | PARTIALLY VERIFIED | Acquisition validation modules/tests exist; no global audit of all data sources and artifacts. |
| Cost/slippage realism | FAILED for defaults | Production/PAPER defaults are zero commission/slippage; real venue costs are not established. |
| Restart/recovery | PARTIALLY VERIFIED | Targeted lifecycle and recorder tests exist; shared portfolio recovery is missing and process durability is bounded. |
| Monitoring/dashboard wiring | UNKNOWN | APIs/monitoring modules exist; end-to-end data authority and UI behavior not audited. |
| Dependency/configuration reproducibility | PARTIALLY VERIFIED | Direct requirements exist; environment is not clean and installed cryptography differs from its pin. |
| Performance/resource use | UNKNOWN | No bounded performance or resource soak audit completed. |

## Prioritized findings

| Severity | Finding | Evidence | Next action |
|---|---|---|---|
| P0 | Historical credential exposure is not externally closed. | Prior security reports conflict with current pattern-limited history scan; no provider attestation. | Account owner independently confirms rotation/revocation and reviews provider activity; preserve no-secret handling. |
| P0 | Current canonical suite fails with 68 failures. | Full suite completed on this exact tree; 43 Windows capture failures, strategy identity failures, Git-evidence and scanner canaries, gate wiring, artifact determinism. | Triage failure families independently; do not skip, weaken, or rewrite pins. |
| P1 | Strategy source identity is unregistered and historical test pins fail. | Current `a626…` vs observed `f79…`; changed threshold and captured-policy/runtime files. | Pre-register a new evaluation protocol and separately review migration; keep historical evidence unchanged. |
| P1 | Secret scanner CLI pass is inconsistent with canary tests. | Three scanner canary tests fail in full suite. | Diagnose scanner/test contracts in isolation before relying on CI scan status. |
| P1 | Windows historical capture remains fail-closed. | 43 tests raise `platform lacks no-follow directory operations`. | Complete supported-platform security design; implementation requires separate authorization. |
| P1 | Shared PAPER portfolio reservations are not durably authoritative. | H3 record and current lifecycle wiring; PR5 undecided. | Resolve remaining portfolio decisions/architecture and acceptance criteria before implementation authorization. |
| P1 | Zero default costs do not support economic/profitability claims. | Current `risk_settings.py` and `CostSpec` defaults. | Obtain venue evidence or use preregistered explicit stress scenarios; preserve historical artifacts. |
| P2 | SENSEX recorder is journal-only. | Phase 208 code/tests lack provider, feature pipeline, 4-minute aggregation, replay, labels. | Define provider-neutral schemas and offline deterministic pipeline; no paid/credentialed provider without approval. |

## Audit limitations

This was not an exhaustive audit of every indicator, adapter, execution action, reconciliation path, artifact, or external backup. Current-tree secret scan success does not establish provider revocation. The GitHub lookup returned no attached checks/workflow runs for this SHA; CI is unknown rather than passing. The installed environment is not a clean reproduction. Strategy identity mismatches remain blocked. No profitability, production-readiness, live-safety, or live-authorization claim is made.

**Current release classification: PAPER / RESEARCH ONLY; LIVE NO-GO. NO EDGE ESTABLISHED.**

## Milestone 4 update — cost and validation evidence

The Milestone 4 source trace and characterization tests confirmed a cost-integrity failure under an injected calculator exception: breakout quantity is mutated before the broad-swallowed exception, and a later fill can use stale cost fields. A separate synthetic successful-path test showed that cost is computed after the first audit using actual entry, while a second `TradeSimulator.open_trade` allocation cap can reduce final quantity without recalculating costs. Both issues remain unfixed because the remediation may change fill eligibility/economics and requires a separate owner decision. No natural exception from the built-in `CostSpec` under valid normal inputs was demonstrated.

Synthetic `WalkForwardTester` tests confirm that when `step < test_size`, overlapping test observations are summed repeatedly; the tester does not deduplicate timestamps. For the test fixture (`train=4`, `test=3`, `step=2`), 12 fold exposures cover 9 unique indexes, and summed synthetic metric 96 exceeds the unique-index sum 72. This is test geometry, not a performance result.

The local Phase 17 and Phase 19 caches were read-only hashed and checked against the artifacts' canonical row digest. They match their recorded digests; structural/cadence checks find no malformed, duplicate or missing one-minute bars in those local files. Hash agreement does not establish source authenticity, row-level venue proof, a trusted chain of custody, or freeze-before-evaluation. Phase 17 is feasibility-only and did not run the fresh data through the strategy; Phase 18/19 report zero fresh/extended fills and completed trades. All three artifacts are `OOS_BLOCKED`; **OOS INDEPENDENCE NOT ESTABLISHED. NO EDGE ESTABLISHED.**

Purge/embargo values remain insufficient to prove all label horizons: 9G defaults to zero and does not carry row-level label-end metadata; 11F/11G's recorded feature/pending-order rationale does not bound structurally managed trade holding time. The existing 101-bar/404-minute expiry-squeeze owner gate and historical 59-failure classification remain unchanged. See the Milestone 4 evidence report and linked audits for exact hashes and commands.

## Milestone 5 decision-readiness supplement

Fresh source review confirms the M4 cost mismatch has two separate boundaries: `_resize_for_actual_entry` can swallow a calculator exception after mutating the order, and `TradeSimulator.open_trade` can apply a second actual-entry notional cap after cost calculation. The simulator assigns `current_trade` before persistence, so an exception after that point cannot be presumed to prove no fill. Focused characterization remains passing; no behavior changed. Generic `WalkForwardTester` also permits overlapping test windows and sums fold trade/P&L totals; the runner contract does not enforce per-fold account/position reset. The owner-facing alternatives and exact impact are in [Milestone 5 decision readiness](MILESTONE5_OWNER_DECISION_READINESS.md). OOS source authenticity, full experiment-history independence, freeze-before-evaluation, and outcome-horizon independence remain unestablished. No source, test, historical pin, or research artifact was changed.

## Milestone 2 research-integrity supplement

The bounded follow-up audit is recorded in [backtesting causality/OOS](BACKTESTING_CAUSALITY_AND_OOS_AUDIT.md) and [market-data integrity](MARKET_DATA_INTEGRITY_AUDIT.md). OOS rows are checked for ascending unique integer timestamps and valid finite OHLCV, but interval continuity, source authenticity, exchange session semantics, and complete feature-level look-ahead controls are not established by those checks. OHLC same-bar fill/exit ordering remains a model assumption. A non-positive `WalkForwardTester.step` could stall fold iteration and is now rejected with focused regression coverage. This fix does not establish OOS validity or an edge.

No real market source was contacted, no provider was connected, and no genuine SENSEX market session was established. Expiry-squeeze session-boundary choices remain unresolved. The previous canonical result remains historical: 5,499 passed, 67 skipped, 59 failed, 502 subtests passed, 2 warnings, exit 1. It is not a Milestone 2 final-tree result. The 43 Windows fail-closed failures, 15 historical identity differences, and one Phase 33 artifact compatibility failure remain open. No Phase 33 artifact builder was run in this milestone.

## Milestone 1 failure re-triage

This update supplements the earlier baseline; it does not rewrite historical results. At Milestone 1 start the tree was 0 staged / 74 modified tracked / 69 untracked (143 paths), on the same branch and HEAD. The previous snapshot comparison verified all 69 untracked files hash-identical, including the prior eight new files and original 61 inventory. A new complete external snapshot is at `C:\Users\Admin\Projects\quantengine-milestone1-preservation-20261123-142130`.

The original 68 exact node IDs are classified in [Milestone 1 failure triage](QUANTENGINE_MILESTONE1_FAILURE_TRIAGE.md). Evidence separates 43 Windows capture fail-closed cases, 15 stale strategy identity expectations, seven Git-backed canaries blocked by malformed inherited Git environment, two incomplete `__new__` test fixtures, and one Phase 33 frozen artifact mismatch. The latter is a real builder/artifact difference: new quality fields `invalid_volume` and `irregular_intervals` appear and `monotonic` changes true to false. The historical JSON artifact remains unmodified.

The gate fixtures now initialize the constructor's optional `lifecycle_store_dir=None`; the focused and adjacent gate groups pass. No production source changed. Exact current Windows and identity test reruns remain blocked/failing as detailed in the register. The clean-environment Git/scanner run passed 35, skipped one archive-only case, and passed 18 subtests. These results do not establish provider-side credential revocation or scanner coverage beyond tested canaries. The final canonical rerun completed after the fixture correction: 5,499 passed, 67 skipped, 59 failed, 502 subtests passed, 2 warnings, exit 1, in 43:02 wall; it ran with inherited Git config overrides cleared only for the child test process. It had the same 59 remaining failures and no new failure node. See the Milestone 1 register for exact nodes and interpretation.

## Milestone 6 implementation supplement

The authorized cost-integrity, fold-reporting, and outcome-boundary changes are summarized in [Milestone 6 remediation](MILESTONE6_COST_AND_RESEARCH_INTEGRITY_REMEDIATION.md). Actual-entry sizing and caps now precede validated cost calculation; the candidate is staged before publication, and post-mutation exceptions halt as unresolved. Overlapping walk-forward folds remain rolling diagnostics with fold-level metrics and explicit exposure sums; pooled independent totals are withheld unless disjointness and fold-state evidence are available. ML/OOS evaluation can exclude unresolved or cross-boundary outcomes using actual intervals. Focused groups passed (cost: 95 tests/13 subtests; walk-forward: 81/2; outcome/OOS: 140); the OOS validation module retains two known historical strategy identity failures. No full suite was run, and OOS independence or an edge is not established.

## Milestone 7 adversarial integration findings

The M6 focused cost, walk-forward, outcome/OOS, and Paper/order/accounting groups passed. Adversarial probes nevertheless reproduced a false independent-fold aggregate when distinct runner closures share one Account, an empty ML split marked `CERTIFIED`, and an unresolved string completion marker accepted as valid interval evidence. The canonical 9M OOS engine does not pass per-record outcomes into its new partition filter; other researcher/discovery/conditional-ML split callers also omit the outcome map. The partial `OrderRegistry.mark_filled` mutation probe left an inconsistent `FILLED` OrderIntent that `mark_unresolved` would not change. Details and exact test evidence are in [Milestone 7 audit](MILESTONE7_M6_ADVERSARIAL_INTEGRATION_AUDIT.md). No fixes were applied. OOS independence remains unestablished.
