# PAPER Policy Lifecycle Semantics — Implementation Record

**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO  
**Owner decision status:** D1–D10 approved by owner instruction dated 2026-11-22  
**Implementation scope:** selected PAPER lifecycle behavior only  
**Runtime-policy identity schema:** NOT APPROVED  
**OS crash / power-loss durability:** NOT CLAIMED

## Implemented behavior

- `PaperTradingEngine` captures one immutable `TradingPolicy` before the candle pipeline. `DecisionEngine`, `RiskEngine`, the PAPER gross R:R gate, and the post-cost fill gate use that same captured object. Policy manager changes publish only after their persisted write succeeds; a failed write restores the previously effective in-memory value.
- A PAPER intent is eligible for a fill attempt only on its creation candle and while its status is `NEW` or `PENDING`. The engine resolves a registered `order_id` back to the registry-owned object before processing; trailing promotion mutates that same object rather than a copy. Normal refusal uses the registry's guarded `mark_rejected` transition. A failed transition moves a pending registered intent to `UNRESOLVED`, halts processing, and records unresolved SQLite state rather than persisting a normal rejection. Repeated direct fill attempts against terminal orders are no-ops; an already halted engine rejects direct execution calls.
- Open `Trade` instances retain their existing copied stop, target, trailing, and other management terms. The Trade carries an opaque capture reference; this reference is not a digest. No policy update rewrites an open Trade.
- `auto_exit_on_opposite_signal` remains unused in canonical PAPER. No emergency overlay was added.
- The optional `PaperLifecycleStore` provides one SQLite persistence source for PAPER state, context records, decisions, order outcomes, and positions. Combining it with either legacy JSON state path is rejected. The store records separate TradingPolicy state, execution-gate attestation, PAPER decision context, and optional bounded research-run context records.
- At the original implementation milestone, lifecycle integration applied only to `PaperTradingEngine`; the realtime `RealTimeEngine → PaperRuntime → BrokerEngine(dry_run=True)` route was not integrated. A later bounded H3 follow-up now wires an opt-in coordinator into the production `main.py` PAPER startup path. Do not generalize its limited guarantees to direct realtime callers without a configured store, `VerifiedPaperRuntime`, research queues, or LIVE. See `PAPER_RUNTIME_H3_IMPLEMENTATION.md`; H3 remains open because open-Trade recovery cannot yet restore shared portfolio reservations and the complete refusal/crash matrix is not verified.
- A crash or exception leaving a candle/order incomplete blocks recovery and automatic retry. Restart validates all decision/order rows, their candle and context links, every filled Trade/position relationship, and rejects rejected rows with any fill evidence before returning state. Conflicting data is not repaired or rewritten. Legacy JSON with an open Trade is refused because it cannot establish linked policy provenance. This is an expanded H1/H2 check, not proof that every possible database corruption or lifecycle relationship is covered.
- Policy state is not deleted. Archival requires an explicit owner-approved retention reference and a due date; no default retention period is assumed.

## Persistence and durability boundary

SQLite uses a single database file, `journal_mode=DELETE`, `synchronous=FULL`, foreign keys, and explicit transactions. The process-crash test verifies rollback of an uncommitted write on the local test filesystem. Mid-transaction exception injection and cross-record conflict tests also verify fail-closed behavior.

These checks do not prove OS-crash or power-loss durability, do not establish equivalent behavior on network/removable filesystems, and do not replace a platform-specific durability qualification. No such claim is made. SQLite committed transaction recovery is the bounded behavior tested here.

## Context and identity boundary

The SQLite records use opaque UUID references for linkage. The TradingPolicy values are stored as ordinary validated data, not canonical policy identity. Execution-gate state recorded today is limited to PAPER mode, kill-switch state, and account trading-enabled state. The PAPER candle context records symbol, timeframe, timestamp, fill-slippage setting, mark-to-market setting, and paper cost profile. A bounded research-run context may be separately recorded, but the engine does not claim this record is complete unless a caller supplies it. Dataset/code/software provenance and full gate coverage remain outside this implementation; no full research-run identity is computed.

Sensitive-looking fields are rejected from context payloads. This key-name guard is a defense-in-depth filter, not a general secret detector; callers must provide only approved non-secret context.

## Verification evidence

The original implementation verification below predates the H1/H2 remediation. The remediation evidence is recorded separately after it.

```text
python -m py_compile core/paper_trading/paper_trading_engine.py core/paper_trading/paper_lifecycle_store.py core/risk/trading_policy.py core/risk/risk_engine.py core/setup/decision_engine.py core/backtesting/accounting.py core/backtesting/trade.py core/backtesting/trade_simulator.py core/risk/order_intent.py core/risk/costs.py core/pipeline/pipeline_context.py tests/test_paper_policy_lifecycle_store.py
python -m pytest tests/test_paper_policy_lifecycle_store.py tests/test_paper_trading.py tests/test_paper_economics_unified_13.py tests/test_trading_policy.py tests/test_phase206_all_paper_entrypoint_gates.py tests/test_trade_boundary_hardening.py tests/test_level4_rr_exit_policy.py tests/test_versioned_economics_phase6.py tests/test_policy_symbol_threading_phase132.py tests/test_paper_runtime_boundary_certification.py tests/test_hardening_stage123.py tests/test_backtest_runtime_boundary_certification.py -q
```

At the original implementation milestone the compile command completed without errors and pytest reported **158 passed**. That result is not a verification result for the H1/H2 remediation below.

## H1/H2 remediation verification (2026-11-22)

- H1 exercises five normal refusal branches (same-candle expiry, kill switch, invalid geometry, gross R:R rejection after trailing promotion, and simulator refusal through the slippage adapter), with SQLite disabled and enabled. It checks the registry-owned intent becomes `REJECTED`, the SQLite decision/order agree where enabled, no Trade is created, and a repeated direct fill call does not re-enter the terminal intent. A separate injected registry-transition failure verifies the intent and durable records become unresolved and processing halts.
- H2 uses isolated SQLite databases for the rejected-plus-tampered-filled-order reproduction, missing position, malformed/missing Trade identity, position without order, rejected phantom trade ID, missing candle, missing/wrong-kind context, contradictory rejected-plus-position state, and valid rejected/open/closed lifecycle recovery. Conflicting records are not repaired.
- The full canonical repository suite was not run. The two OOS identity failures and the identity-separation failure remain unchanged and are reported separately.

The final exact commands, durations, pass/fail counts, manifest result, worktree counts and known identity failures are in the accompanying `PAPER_POLICY_LIFECYCLE_ADVERSARIAL_AUDIT.md` remediation section.

## Remaining constraints and risks

- The owner-approved retention duration and archival policy have not been supplied; archival is unavailable without an explicit reference and elapsed due date.
- The store is opt-in. Deployments requiring restart recovery must configure `lifecycle_store_path` and must use it as the sole state source. In-memory runs provide same-process semantics only.
- Operator reconciliation tooling for unresolved/corrupt state is not implemented. Recovery deliberately pauses instead of resolving records automatically.
- Bounded research-run context completeness and execution-gate attestation completeness are not approved identity schemas and are not claimed here.
- Process-crash test evidence is limited to the current local test environment. Filesystem and OS power-loss guarantees remain unqualified.
- No live broker, credential, execution authority, historical pin, research artifact, or strategy threshold behavior was changed intentionally.

## Changed implementation paths

- `core/execution/order_registry.py`: guarded registry-owned rejection and unresolved transitions.
- `core/paper_trading/paper_trading_engine.py`: canonical intent resolution, fill-eligibility guard, no copied trailing intent, refusal transition failure handling, and registry-owned fill linkage.
- `core/paper_trading/paper_lifecycle_store.py`: complete decision/order/candle/context/Trade relationship validation before recovery state is returned.
- `tests/test_paper_policy_lifecycle_store.py`: focused H1 and H2 regression/tampering tests.
- `BUILD_MANIFEST.sha256`: canonical manifest refresh required by repository policy.

No commit or push was made.
