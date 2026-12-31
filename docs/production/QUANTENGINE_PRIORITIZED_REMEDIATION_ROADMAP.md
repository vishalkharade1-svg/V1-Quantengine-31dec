# QuantEngine Prioritized Remediation Roadmap

**Basis:** `QUANTENGINE_CURRENT_STATE_AUDIT.md` (2026-11-23) and the current owner decision records.  
**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO.  
**Implementation authorization:** follow each milestone's explicit gate; portfolio persistence remains NOT AUTHORIZED and runtime-policy identity remains NOT APPROVED.

## Priority 0 — Security evidence and baseline integrity

1. **Resolve the historical credential incident externally.** Account owner confirms provider-side revocation/rotation and reviews provider audit activity. Do not provide or use exposed material. Keep the incident blocked until evidence is independently reviewed.
2. **Resolve the secret-scanner canary failures.** The CLI passes current-tree/history checks, but three canonical tests fail synthetic history/staged detections. Preserve the current tests and scanner output; determine whether the failure is scanner behavior, test fixture assumptions, or repository-mode handling before any repair.
3. **Triage the full canonical failure set.** Preserve all 68 exact node IDs. Keep the 43 Phase 206/207 Windows failures fail-closed. Separate Git-evidence mode tests, strategy-identity pins, gate wiring, and Phase 33 determinism into distinct defect reports.
4. **Reproduce dependencies in an isolated environment.** Investigate the installed cryptography 50.0.1 versus repository pin 46.0.4 discrepancy; do not change dependency pins without evidence and regression review.

## Priority 1 — Research identity and decision provenance

1. Preserve Phase 14/22/206 pins and historical artifacts. Current identities are different from the recorded observation because current strategy threshold and policy-capture/runtime source changed.
2. Establish the exact intended current strategy behavior, then pre-register a new versioned research protocol with dataset, costs, fill assumptions, code revision, and chronological validation splits.
3. Recover missing historical inputs only with source provenance. If they cannot be recovered, keep the old evaluation blocked; do not substitute synthetic data or relabel a new run as historical.
4. Audit strategy and runtime identity boundaries so cost, policy, execution, and research-run context are not conflated.

## Priority 2 — Shared PAPER portfolio governance and blueprint

1. Keep PR1/PR3 approved semantics and PR2/PR4 approved direction exactly as recorded; do not infer remaining parameter choices.
2. Resolve PR2 units and bases: percentage versus absolute risk, initial capital versus reconciled equity, risk versus notional/margin, position/exposure limits, FX, loss windows, and local `Account` projection role.
3. Resolve PR3 cost evidence, partial-close and exactly-once semantics, rounding, deposits/withdrawals, FX, daily/weekly rollover, and account projection reconciliation.
4. Resolve exact PR4 evidence-to-outcome mapping; unknown fill/refusal/commit results remain unresolved and retain holds.
5. Obtain an explicit PR5 persistence topology decision. A one-database authority is a recommendation only. PR6–PR10 remain undecided.
6. Only after those decisions, review the portfolio implementation blueprint and adversarial acceptance suite. Implementation, test acceptance, and release authorization are separate gates.

## Priority 3 — PAPER lifecycle reliability

1. Keep H3 partial/open until portfolio-wide reservation ownership/recovery and all relevant routes are covered.
2. Resolve M1 duplicate candle idempotency; M2 missing order capture reference; M3 missing/zero initial stop; M4 schema/transaction/event integrity; and L1 context schema validation.
3. Test fail-closed recovery against missing/stale/corrupt stores and conflicting cross-record state. No automatic repair or current-default substitution.
4. Establish process-crash behavior before claiming it; require separate named platform/filesystem evidence for OS-crash or power-loss claims.

## Priority 4 — SENSEX research-only recorder completion

Existing Phase 208 is a storage journal, not a collector or strategy. The 2026-11-23 bounded update added a provider-neutral `NormalizedEventSource` protocol and read-only `JournalReplaySource`; it did not select a provider or implement features/labels. Continue in the existing package rather than duplicate it:

1. The normalized source protocol and verified offline event replay are implemented and have focused tests; add the instrument identity/schema validation needed for provider ingestion without selecting a credentialed provider.
2. Implement offline deterministic 1-minute-to-4-minute aggregation with a declared session anchor.
3. Enforce and test the 101 completed 4-minute bars required by the previous-100-bar volume comparison; do not shorten warm-up.
4. Preserve raw observations, features, candidates, rejections, quality incidents, and future-derived labels in separate records. Do not feed future labels into decision-time logic.
5. Add liquidity, spread, chain, and underlying confirmation features only when source fields exist; represent missing fields explicitly.
6. Keep the recorder disconnected from broker/order paths. Provider onboarding, paid access, or credential use requires separate owner approval.

The 101 completed 4-minute-bar volume requirement cannot fit within one regular BSE continuous session. Define cross-session carry/reset before implementing that feature. See `docs/research/SENSEX_CAUSAL_REPLAY_READINESS.md`. The Phase 208 journal/replay focused tests passed 16 tests; no genuine SENSEX session was collected or replayed.

## Priority 5 — Causal replay and economic realism

Do not certify replay until complete trustworthy sessions exist. Use only data available at each historical decision timestamp, bid/ask-aware fills, conservative latency/missed-fill assumptions, and explicit cost scenarios. Separate development and validation sessions chronologically. Keep zero-cost results labeled theoretical, not realistic or profitable.

## Priority 6 — Strategy variants and ML

Evaluate trailing/exit variants on pre-registered development folds and untouched out-of-sample sessions. Do not select and certify on the same data. Consider ML only after enough real, complete, causal sessions exist; it may rank deterministic candidates but cannot submit orders or bypass gates.

## Priority 7 — Read-only observability

After authoritative data contracts exist, expose recovery state, data freshness, unresolved conflicts, recorder health, cost assumptions, and candidate/rejection counts. Never fabricate shared capital from per-instrument accounts; add no live-order controls.

## Stop gates

- No portfolio database, reservation persistence/recovery, migration, or operator repair tool until separate implementation authorization.
- No change to historical pins/OOS artifacts without a separate reviewed migration/evaluation authorization.
- No new provider credentials or paid feed without owner approval.
- No live order authority, live credential configuration, or risk-limit relaxation.
- Any unresolved state or test failure remains visible; no skips or weakened assertions to produce green results.

**No strategy edge is established.** The current engine remains **PAPER / RESEARCH ONLY; LIVE NO-GO**.

## Milestone 4 — cost integrity and research-readiness gates

See [cost resize/audit failure analysis](COST_RESIZE_AND_AUDIT_FAILURE_ANALYSIS_M4.md), [cost-failure policy choices](COST_FAILURE_POLICY_DECISION_M4.md), [walk-forward overlap audit](WALK_FORWARD_OVERLAP_AND_AGGREGATION_AUDIT_M4.md), [purge/embargo horizon audit](PURGE_EMBARGO_LABEL_HORIZON_AUDIT_M4.md), and [OOS evidence contract](OOS_EVIDENCE_CONTRACT_AND_ARTIFACT_ASSESSMENT_M4.md).

1. **High — cost/quantity integrity:** `_resize_for_actual_entry` swallows injected audit/cost exceptions after mutating quantity. A raising custom calculator can therefore leave old costs and still allow a fill. Separately, the resize audit observes the setup entry, then `TradeSimulator.open_trade` may apply a notional cap at the actual entry without recomputing costs. Both are characterized in synthetic tests; no natural exception from the built-in valid `CostSpec` was demonstrated. Require an owner decision before changing fill eligibility or economics.
2. **High — overlap-aware evaluation:** canonical `WalkForwardTester.run` sums fold trades/P&L even when `step < test_size`; deterministic fixtures show repeated timestamps and inflated pooled totals. Keep any aggregate explicitly non-independent until a no-overlap or deduplication policy is selected.
3. **High — OOS evidence:** local Phase 17/19 caches match their recorded canonical data hashes and pass the current one-minute structural/continuity checks. This does not authenticate their source or establish pre-evaluation freeze and independent selection. All three Phase 17/18/19 reports remain blocked with no fresh completed-trade evidence.
4. **High — label horizon:** the 11F/11G purge rationale covers feature lookback and pending-order geometry, but the strategy's structural exit has no stated finite holding horizon. The 150/25 geometry does not prove every label/Trade outcome ends before a fold boundary. 9G defaults purge/embargo to zero and lacks per-row label-end metadata.
5. Preserve the 101-bar / 404-minute expiry-squeeze rule pending the owner decision; the three session-history options remain unresolved. Preserve the historical 59-failure classification; do not rewrite identity pins or Phase 33 artifacts.

No production source, cost assumption, fold API, strategy rule, historical result, or portfolio lifecycle behavior was changed in Milestone 4. Required next gate: owner-select a cost-failure policy and overlap/reporting interpretation, then separately authorize any implementation or versioned historical evaluation.

## Milestone 2 research integrity update

See [the causality/OOS audit](BACKTESTING_CAUSALITY_AND_OOS_AUDIT.md), [market-data integrity audit](MARKET_DATA_INTEGRITY_AUDIT.md), and [Phase 33 compatibility analysis](PHASE33_ARTIFACT_COMPATIBILITY_ANALYSIS.md). A non-positive walk-forward `step` could make fold generation fail to terminate; a positive-step validation guard and focused regression case were added. Canonical OHLC backtesting applies the fill candle's full range to the new position, so same-candle target outcomes have unresolved intrabar ordering. OOS input checks chronological uniqueness and OHLCV shape but do not prove source authenticity, expected interval continuity, session correctness, or row completeness. No valid OOS edge is established.

The Phase 208 rule still requires 101 completed four-minute bars (404 minutes) versus a cited 375-minute BSE continuous session. The three alternatives in [SENSEX replay readiness](../research/SENSEX_CAUSAL_REPLAY_READINESS.md#session-boundary-decision-gate--unresolved) remain unselected. Windows capture remains fail-closed; the 15 historical strategy identity failures and one Phase 33 artifact discrepancy remain unchanged. No full canonical suite was rerun in Milestone 2.

## Milestone 1 triage update

The 68 original failure node IDs and their evidence are captured in [the Milestone 1 failure register](QUANTENGINE_MILESTONE1_FAILURE_TRIAGE.md). Keep the Windows capture path fail-closed: current Windows 10 / CPython 3.12 lacks the required POSIX no-follow flags, and symlink fixtures also hit Windows privilege error 1314. No Windows backend fix is justified without a bounded, reviewed native security contract.

Do not rewrite the 15 historical identity assertions: current hashes differ from the recorded observation because identity inputs changed. The seven Git-backed scanner/evidence failures are environment contamination from inherited Git config overrides; their modules pass in a clean child environment. The two realtime gate failures were incomplete test fixtures and now pass after initializing the optional constructor setting. Phase 33 artifact drift is confirmed; preserve the artifact and require a separate versioned migration review.

The canonical rerun finished at 5,499 passed, 67 skipped, 59 failed, 502 subtests, exit 1; the nine resolved baseline nodes are environmental Git/scanner failures under an isolated clean Git environment and two incomplete test fixtures. The 59 remaining nodes are unchanged: 43 Windows fail-closed capture tests, 15 historical identity mismatches, and one frozen artifact drift.

The SENSEX 101-bar/404-minute rule still exceeds the cited 375-minute BSE session. Choose no rule in code: owner/research-spec approval must select continuous-window requirement, prior-session carry semantics, or a new versioned research rule. Until then, causal replay is blocked. Continue the follow-up audit plan with unknowns explicitly marked.

## Milestone 3 — execution simulation and OOS evidence

See [intrabar execution semantics](INTRABAR_EXECUTION_SEMANTICS_AUDIT.md), [walk-forward independence](WALK_FORWARD_INDEPENDENCE_AUDIT.md), [OOS provenance and independence](OOS_DATASET_PROVENANCE_AND_INDEPENDENCE_AUDIT.md), [market-data completeness contract proposal](MARKET_DATA_COMPLETENESS_CONTRACT_PROPOSAL.md), and [expiry-squeeze session decision request](EXPIRY_SQUEEZE_SESSION_BOUNDARY_OWNER_DECISION.md). The registered-order path manages a newly filled Trade against the fill candle's full OHLC range; a both-level touch resolves stop-first and is marked ambiguous, but OHLC cannot establish event order. OOS shape/order validation is present, while cadence/session/source authenticity and experiment-history independence are not established. A separate reproduced cost-path exception defect is documented in the Milestone 3 evidence report; it was not fixed because changing the fill refusal boundary needs owner authorization. The 101-bar/404-minute expiry-squeeze requirement still exceeds the cited 375-minute continuous session and remains an owner decision. The historical 59-failure register is unchanged; Milestone 3 findings are separate.
# Milestone 5 decision gates (additive)

Before cost-path implementation, obtain separate owner choices for pre-fill calculator failure, final sizing/cost atomicity, and post-mutation ambiguity. Ensure the exact final capped quantity is the quantity used for cost calculation and consumed by the simulator. Preserve an unresolved state where a Trade may have been mutated; do not infer no-fill from an exception.

Before changing walk-forward behavior, decide whether overlap is rejected, retained as independent rolling diagnostics (current recommendation only), deduplicated under a specified trade/accounting identity, or followed by a separate untouched final holdout. Define fold capital/position reset and boundary-crossing outcome handling. Separately require label/outcome interval evidence before claiming purge/embargo sufficiency. Phase 33 migration requires a versioned output path and separate authorization. See [Milestone 5 decision readiness](MILESTONE5_OWNER_DECISION_READINESS.md). These are owner/design gates, not implementation authorization.

## Milestone 6 — bounded implementation status

The authorized changes address the M4 cost mutation/cost-basis defect, ambiguous pooling of overlapping walk-forward folds, and outcome-aware purge/exclusion boundaries. Implementation details, limitations, and focused evidence are in [Milestone 6 remediation](MILESTONE6_COST_AND_RESEARCH_INTEGRITY_REMEDIATION.md). Historical strategy identity failures remain open; no historical pins or frozen artifacts changed. The full canonical suite was not run. OOS independence and trading edge remain unestablished. Further policy changes, Phase 33 migration, PR5/shared portfolio recovery, and live execution remain outside authorization.

## Milestone 7 — M6 integration audit follow-up

Do not treat M6 verification as complete for independent aggregation or repository-wide outcome-boundary certification. The audit reproduced false fold-state independence, empty-input `CERTIFIED` status, malformed completion acceptance, incomplete interval propagation through 9M and other callers, and a partial fill-link transition that can remain inconsistently `FILLED`. Preserve the evidence and require a separately authorized narrow remediation. Full-suite execution was withheld because canonical artifact-writing tests are prohibited in this audit. See [Milestone 7 audit](MILESTONE7_M6_ADVERSARIAL_INTEGRATION_AUDIT.md).
