# Policy Freeze Test Gap Assessment

**Status:** evidence assessment only. Runtime-policy identity remains **NOT APPROVED**; implementation remains **NOT AUTHORIZED**. PAPER / RESEARCH ONLY; LIVE NO-GO.

## Scope and method

This document maps existing test source to the required consistency invariants in `POLICY_FREEZE_ARCHITECTURE_DECISION.md`. This is a source-level coverage review only. No tests were run and no runtime behavior is claimed to pass. Existing uncommitted work was preserved.

## Existing coverage

| Area | Existing evidence | What it establishes | What it does not establish |
|---|---|---|---|
| Policy bounds/defaults and persisted input | `tests/test_trading_policy.py` (`test_default_bounds_and_trailing`, `test_bounds_fail_closed`, `test_duplicate_normalized_persisted_keys_fail_closed`, migration and setter tests) | Current manager defaults, bounds, key normalization and selected fail-closed cases. | Strict rejection of every ambiguous raw value, atomic version creation, no state change after persistence failure, or context identity. |
| Runtime policy affects consumers | `tests/test_policy_authority_guard_phase100.py`; `tests/test_policy_symbol_threading_phase132.py`; `tests/test_level4_rr_exit_policy.py` | Selected gross/post-cost gates, symbol overrides, trailing behavior and policy authority paths. | That related consumers in one decision use one identical policy generation under concurrent replacement. |
| Policy API | `tests/test_api_server_9pf.py` (`test_risk_policy_get_and_instrument_override`, `test_risk_policy_rejects_out_of_bounds`, `test_risk_policy_instrument_round_trip`, `test_risk_policy_mutation_refuses_live_process`) | Selected authenticated get/set/reset and refusal behavior in live-configured process. | Concurrent partial updates, stale read/merge/write races, version history, or durable/in-memory rollback consistency. |
| Byte-stable persistence | `tests/test_phase158_snapshot_neutrality.py` (`test_policy_persistence_is_platform_independent`) | Identical serialized policy state can produce stable LF bytes. | Immutable in-memory snapshots, run freeze, cross-consumer context propagation, or crash atomicity and policy-to-record linkage. |
| PAPER lifecycle and restart | `tests/test_paper_trading.py`; `tests/test_paper_runtime_boundary_certification.py`; `tests/test_stage4_paper_certification.py` (`test_drill_matrix`, partial-crash and reconciliation tests) | Selected fills, account/trade state, setup/order/trade factual identity, and recovery/reconciliation behaviors. `test_drill_matrix` explicitly runs a `Backtester` crash journal and `Reconciler`; it says PAPER has no partial-fill execution. | These are not a policy-version lifecycle proof. `PaperTradingEngine` persisted state does not contain policy context; those Backtester/Reconciler drills cannot prove its policy recovery semantics. |
| Journal identity and persistence | `tests/test_research_journal_9a.py` (`test_identity_preserved_no_rewriting`, lifecycle tests); `tests/test_phase47_journal_persistence.py` (`test_roundtrip_and_identity`, tamper/missing-identity/repeat-byte tests) | Existing instrument/setup/journal content identity and journal persistence integrity. | The term “identity” here is not runtime-policy identity; no policy context reference or generation is tested. |
| Research reporting | OOS and research validation modules | Selected OOS input and report consistency boundaries. | Historical artifacts do not gain runtime-policy provenance from current product defaults; no current test binds a bounded run to one captured policy context. |

## Gap assessment against required invariants

| Invariant | Existing test evidence | Gap / acceptance evidence needed |
|---|---|---|
| A decision cannot combine values from different policy versions | Individual gate and symbol-threading tests exist. | Barrier-controlled replacement between primary policy read and downstream gate; assert one supplied immutable context governs all policy-sensitive checks and fill terms. |
| Bounded run cannot observe replacement after freeze | No freeze/context propagation tests identified. | Start run with context A; replace manager with B at deterministic barriers; prove all run consumers and outputs refer only to A, or fail before output if capture is unsupported. |
| Each PAPER order lifecycle identifies policy used | Setup/order/trade factual identity is tested, but policy identity is absent from records/state. | Assert one explicit context reference follows candidate, risk checks, intent, simulated fill, position management, close and report. Missing reference must remain unavailable and never infer current defaults. |
| Missing/unsupported context cannot fall back to defaults | Current tests cover some malformed policy and bounds paths, not context construction. | Inject unsupported source/schema, missing context, malformed types and conflict; prove no context-bound decision/fill and no partial digest/report claim. |
| Report provenance does not exceed persisted evidence | Journal/research outputs are tested for other factual provenance. | Serialize report with absent, mixed or mismatched context links; enforce incomplete/unavailable semantics and reject claims of a single context. |
| Historical OOS remains distinct | Historical pins and artifacts have separate tests and preservation constraints. | Byte/hash preservation check around new context work; assert historical records remain explicitly legacy/incomplete rather than backfilled from current settings. |
| No credentials in context | No policy context schema exists to test. | Secret-shaped configuration corpus and serialization inspection; context schema allowlist must exclude credentials and tokens. |
| Concurrent updates are serialized or conflict | API round-trip tests exist. | Two concurrent partial updates with controlled interleaving; both values preserved or one explicit conflict; persistence failure leaves memory and disk in a documented consistent state. |
| Restart preserves lifecycle association | Recovery tests cover selected trade/order facts, without policy refs. | Crash at each lifecycle transition; recover exact durable context reference or surface unavailable and apply approved fail-closed semantics. |

## Recommended acceptance-test order

1. After schema and source-validation approval, test raw-input validation, normalization collisions, unknown fields/versions, numeric ambiguity, and unsupported input. Unsupported material input must yield no context.
2. Test atomic context capture and concurrent replacement with deterministic synchronization barriers.
3. Test bounded-run propagation across all actual policy consumers and report persistence.
4. Test one PAPER lifecycle from candidate through risk, intent, fill, management, close, and audit with a single referenced context.
5. Test policy update semantics for pending orders and open positions before permitting updates in those states.
6. Test crash/restart at every persistence boundary, including missing, stale, or mismatched references.
7. Test concurrent API updates and persistence failures for no lost update or memory/disk divergence.
8. Test report consistency, secret exclusion, and unchanged historical artifacts/pins.
9. Run focused tests, then full canonical suite on each explicitly supported platform; report actual command completion and collection/result counts.

These are proposals, not current passing tests. Partial-fill cases should only be added if the applicable PAPER execution contract supports partial fills; current `test_drill_matrix` documents that PAPER has no partial-fill execution.

## Source references inspected

- `core/risk/trading_policy.py`: `TradingPolicy`, `TradingPolicyManager`, `_load`, `get`, `snapshot`, setters, `policy_override`.
- `core/paper_trading/paper_trading_engine.py`: `_load_state`, `_persist_state`, `run_candle`, `_execute_signal`.
- `core/runtime/paper_runtime.py`: PAPER runtime/report boundary.
- `tests/test_trading_policy.py`.
- `tests/test_policy_authority_guard_phase100.py`.
- `tests/test_policy_symbol_threading_phase132.py`.
- `tests/test_level4_rr_exit_policy.py`.
- `tests/test_api_server_9pf.py`.
- `tests/test_phase158_snapshot_neutrality.py`.
- `tests/test_paper_trading.py`.
- `tests/test_paper_runtime_boundary_certification.py`.
- `tests/test_stage4_paper_certification.py`.
- `tests/test_research_journal_9a.py`.
- `tests/test_phase47_journal_persistence.py`.
- `docs/production/POLICY_FREEZE_ARCHITECTURE_DECISION.md`.

## Repository state and verification

At start, branch was `codex/production-hardening-next`, HEAD was `501014b59ce2d325846eb751ea2d407a42f5a49f`, and there were 0 staged, 61 unstaged tracked paths, and 44 untracked paths. Existing work was left intact. The only intended addition in this assessment is this report; the manifest is regenerated using the repository script because the report is covered by the strict manifest.

No tests were run. No application, test, policy, strategy, execution, credential, historical pin, or research artifact changes were made as part of this assessment. No commit or push was made.
