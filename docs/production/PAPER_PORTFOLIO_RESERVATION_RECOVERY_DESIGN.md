# Shared PAPER Portfolio Reservation Recovery Design

**Milestone:** design and adversarial review only  
**Design status:** DESIGN READY FOR OWNER REVIEW  
**Implementation:** NOT AUTHORIZED OR PERFORMED  
**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**Runtime-policy identity:** NOT APPROVED  
**OS-crash / power-loss durability:** NOT ESTABLISHED

## 1. Executive verdict

The current startup refusal for an open Trade with a portfolio callback is correct. The portfolio reservation is not persisted, the in-memory reservation APIs do not share a stable identity, and the realtime stores are per instrument. Reconstructing a reservation from only a Trade's risk and notional fields is not enough to prove the reservation's original owner, current portfolio configuration, equity basis, accounting history, or whether another instrument store is missing or stale.

**Recommendation:** use one portfolio-scoped SQLite database as the sole authoritative lifecycle and reservation ledger for all coordinated realtime PAPER instruments. It should own portfolio identity/configuration version, reservations, reservation events, decisions/orders, Trade lifecycle references and the recovery checkpoint. Per-instrument databases, if retained for compatibility or query performance, must become explicitly non-authoritative projections with source sequence/checkpoint references. The first safe implementation may instead remove instrument databases from the coordinated lifecycle and store all records in the single shared database. Do not use independently authoritative per-instrument and portfolio databases.

This is a technical recommendation only. **PR5 remains UNDECIDED**; the owner has not approved this topology. No authority or projection behavior described below is implemented by this document.

SQLite transactions can atomically update records in this one database. They cannot make a transaction atomic with the separate per-instrument SQLite stores. If separate authoritative instrument stores are retained, a transactional outbox/saga with durable operation IDs, idempotent replay and global startup blocking is required, and intermediate split states must remain unresolved. This is strictly more complex and still does not offer cross-database atomic commit.

Deterministic reconstruction from per-instrument Trade rows is a possible diagnostic or migration aid after completeness and integrity evidence exists; it is not a safe production authority today. The current `PortfolioRiskManager` and `PortfolioState` differ materially, and the existing portfolio snapshot records are observability dictionaries, not persistence or recovery formats.

No runtime behavior is changed by this document. Existing recovery continues to fail closed when it cannot establish reservation consistency.

## 2. Preservation baseline and sources

Repository: `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`  
Branch: `codex/production-hardening-next`  
HEAD: `501014b59ce2d325846eb751ea2d407a42f5a49f`  
Initial status: 0 staged, 72 modified tracked paths, 57 untracked paths.  
External preservation snapshot: `C:\Users\Admin\Projects\quantengine-portfolio-recovery-design-20261122-203139`.

The exact status, staged and unstaged binary diffs, modified tracked hashes, and untracked paths/hashes are in that snapshot. This milestone adds documentation only; prior uncommitted application/test changes were not modified.

Implementation facts below were checked in the current tree, including:

- `core/runtime/paper_lifecycle_coordinator.py`: `PaperRuntimeLifecycle.restore`, `before_pipeline`, `before_route`, `after_route`, `after_candle`, and `_unresolved`.
- `core/runtime/paper_runtime.py`: `PaperRuntime.__init__`, construction of `BrokerEngine`, and lifecycle restoration.
- `core/runtime/realtime_engine.py`: `RealTimeEngine.__init__`, `_reconcile`, `_lifecycle_store_path`, `_on_closed_candle`, `_portfolio_gate`, `_portfolio_release`, and `portfolio`.
- `core/runtime/paper_main.py::build_paper_engine` and `main.py` PAPER startup store-directory wiring.
- `core/live/broker_engine.py::run_candle`, `_route`, `_manage_paper`, and `_book_closed`.
- `core/paper_trading/paper_lifecycle_store.py::begin_candle`, `begin_order`, `finish_order`, `finish_candle`, `load_state`, and `_validate_lifecycle_ledger`.
- `core/risk/portfolio.py::PortfolioRiskManager`; `core/risk/portfolio_state.py::PortfolioState`; `core/risk/capital.py::SharedCapital`.
- `core/backtesting/trade.py::Trade`, `core/backtesting/trade_simulator.py::restore_trade_state`, and `core/risk/order_intent.py::OrderIntent`.
- Relevant tests: `tests/test_portfolio_risk_core.py`, `tests/test_portfolio_capital_8b.py`, `tests/test_paper_runtime_h3_lifecycle.py`, and `tests/test_paper_policy_lifecycle_store.py`.
- `docs/production/PAPER_RUNTIME_H3_IMPLEMENTATION.md`, `PAPER_POLICY_LIFECYCLE_IMPLEMENTATION.md`, and `PAPER_POLICY_LIFECYCLE_ADVERSARIAL_AUDIT.md`.

## 3. Actual architecture and verified gaps

### Current creation and release path

```text
RealTimeEngine._on_closed_candle
  -> one PaperRuntime for the instrument identity
  -> BrokerEngine.run_candle
  -> pipeline produces registered OrderIntent
  -> BrokerEngine._route calls RealTimeEngine._portfolio_gate
       -> PortfolioState.can_accept + reserve, OR
          PortfolioRiskManager.order_allows + register_open
  -> later gates / TradeSimulator fill
  -> _manage_paper -> _book_closed on close
  -> RealTimeEngine._portfolio_release
  -> PaperRuntimeLifecycle.after_candle commits instrument SQLite state
```

The reservation is taken before BrokerEngine's geometry, R:R, post-cost, Trade-validation and simulator-fill checks. A normal gate refusal after the portfolio reservation does not have a corresponding portfolio cancellation callback. This can leave an in-memory phantom reservation even before restart. This is a verified current path-ordering gap, separate from the restart defect.

On a close, `_book_closed` updates the local account and closed-trade registry, then calls the portfolio-release callback. The instrument lifecycle store's `finish_candle` commits the CLOSED Trade and account snapshot later in the same candle path. There is no transaction spanning portfolio mutation and the SQLite store commit.

### Existing reservation representations are not interchangeable

| Component | Current representation | Recovery limitation |
|---|---|---|
| `PortfolioRiskManager` | `open_by_symbol[symbol] = {risk, notional, direction, group}`; entries aggregate by display symbol; realized and daily P&L are in-memory fields. | No reservation ID or instrument-store/trade linkage; two venue instruments with the same symbol can merge. `release_closed` removes by symbol. Snapshot is diagnostic and omits enough configuration/history for recovery. |
| `PortfolioState` | `open[res-N] = {symbol, direction, group, risk, capital}` plus `SharedCapital.reservations[res-N] = {capital}`; `_seq`, realized P&L and equity basis are in memory. | IDs restart from `res-1`; record lacks exchange/instrument/timeframe/trade/order/decision/capture references. `release` and `cancel` are permissive for missing IDs. |
| `RealTimeEngine._reservation_by_symbol` | `symbol -> reservation_id` for `PortfolioState`. | Process-local and keyed only by symbol; restart loses it, collisions overwrite, and a close with no mapping silently skips release. |
| Per-instrument `PaperLifecycleStore` | Each instrument file holds its candles, contexts, orders, positions, per-runtime account, bars and Trade JSON. `load_state` validates local ledger relations. | No portfolio ID, reservation ID, global sequence, global completeness marker, portfolio configuration snapshot, or shared reservation ledger. Valid local state does not prove all other stores were discovered or are current. |
| `Trade` | Contains `trade_id`, `order_id`, `setup_id`, `symbol`, `direction`, `quantity`, entry/stop, `risk_amount`, P&L and `policy_capture_id`. | No exchange, instrument ID, timeframe, portfolio/account ID, reservation ID, or portfolio-risk/capital capture reference. Notional may need to be reconstructed and risk may reflect requested or finalized quantity depending the path. |
| Local `AccountState` | One account object per `PaperRuntime`, persisted in that instrument's DB. | It is not the shared `PortfolioState` equity/P&L ledger. Summing local balances is not necessarily the defined portfolio accounting basis. |

`PortfolioRiskManager.register_open(order)` stores risk/notional by symbol and sums repeated registrations; `release_closed(trade)` removes the whole symbol entry. `PortfolioState.reserve(candidate)` creates `res-N`, registers it in `open` and `SharedCapital`; `RealTimeEngine` separately records the ID by symbol. No locking was found around the complete `can_accept` then `reserve` sequence or the portfolio object. Subscription workers call their callback directly; the transport may invoke callbacks asynchronously, so correctness cannot assume serial per-instrument delivery unless a transport contract explicitly guarantees it.

### Startup behavior today

`RealTimeEngine._reconcile` creates each newly active `PaperRuntime` independently. Each runtime opens its own instrument store and calls `PaperRuntimeLifecycle.restore`. If it finds an open Trade and the engine has a portfolio-release callback, restore raises `LifecycleConflict`. There is no “discover all stores, validate all, then publish one recovered portfolio” phase. Other runtime instances may have been restored or constructed before a later instrument fails, so orchestration must stage runtimes without enabling subscriptions or PAPER decisions until global recovery succeeds.

## 4. Authority alternatives

| Design | Source of truth | Benefits | Material risks / limitations | Assessment |
|---|---|---|---|---|
| A. Single shared portfolio reservation ledger, separate from instrument DBs | Portfolio DB owns reservation and portfolio aggregate state; instrument DB owns order/Trade lifecycle. | Stable global reservation IDs; one serialization point for concurrent risk decisions; central discovery. | Reservation plus Trade fill/close spans databases. Crash can commit one side only. Needs event/outbox protocol, operation IDs, replay, global pause and reconciliation. | Safer than current memory state, but not atomic end-to-end. Use only with an explicit durable saga contract. |
| B. Portfolio DB linked to per-instrument DBs, all authoritative | Each DB owns its current records; references cross files. | Retains the current per-instrument local model and adds portfolio history. | Cross-file atomicity does not follow from either SQLite transaction. A valid link does not prove another file is current. Backup/restore can regress one file. | Not recommended as two-peer authority. |
| C. Deterministic reconstruction from open Trade records | All discovered instrument DBs are authoritative; reservations rebuilt from OPEN Trades. | Removes process-local reservation mapping and can rebuild aggregate exposures when records are complete. | No global completeness proof, no versioned portfolio config/equity history, no exact reservation identity or adjustments, stale backups can omit or resurrect trades, account/daily P&L can diverge. Cannot safely distinguish missing DB from empty portfolio. | Diagnostic/migration-only; not sufficient to resume today. |
| D. Hybrid event ledger with validated reconstruction | A shared append-only event ledger owns reserve/adjust/release and links to instrument lifecycle records; projections rebuild from events. | Idempotent operations, audit history, explicit unresolved operations and replay. | If events and instrument DB writes are separate, still needs a transactional outbox/saga; dual ledgers remain split until replay completes. | Viable if shared event DB becomes sole lifecycle authority or if outbox/recovery blocks globally until all projections reconcile. |
| E. One portfolio-scoped lifecycle database for all coordinated PAPER instruments | One DB owns policy/context references, decisions, orders, Trades/positions, reservation events, shared account state and recovery checkpoint. Instrument DBs are removed from authority or are rebuildable projections. | One transaction can coordinate fill/order/Trade/reservation state; one startup scan; global unique constraints and locking; no cross-DB commit for authoritative records. | Schema migration and refactor; single-writer coordination/locking; database availability becomes portfolio-wide dependency; backup and filesystem scope still matter. | **Recommended target** for the current single-process PAPER engine. This is the only option here that can establish a single transactional source for all portfolio lifecycle facts without distributed commit. |

The target does not imply power-loss durability. SQLite transaction semantics and selected PRAGMAs must be qualified separately for the supported local filesystem and deployment. A single database also does not make in-memory `PortfolioRiskManager` or `PortfolioState` safe to mutate independently: they must be restored from and committed through the same authority under one portfolio lock/transaction contract.

### Proposed authority hierarchy (subject to PR5 approval)

If PR5 later selects design E, the portfolio-scoped database is the only source of truth for coordinated PAPER facts. At minimum it owns:

- Stable portfolio identity/membership and the approved configuration/risk-contract version.
- Portfolio accounting capital, realized P&L, risk state, active reservations and reservation events.
- Decisions and decision contexts; order attempts, fills and terminal outcomes.
- Open/closed Trade lifecycle, close/accounting events and reservation linkage.
- Operation IDs, event sequences, schema version and portfolio recovery checkpoints.

Any retained instrument-level database/cache is a **projection only**, used for query/reporting or compatibility. It carries its source portfolio sequence/checkpoint and its local projection sequence. It:

- Cannot override the portfolio authority or independently authorize a decision, reservation, fill, close, P&L booking or release.
- Is not a second authoritative lifecycle database.
- Must be rebuildable from the portfolio authority. If missing, stale, corrupt or mismatched, rebuild it from that authority or block its consumer; never silently treat it as an empty portfolio.
- Must report source sequence, local sequence, staleness and mismatch. A projection cannot prove portfolio facts that belong to the authority.

### Proposed startup order for the single-authority target

1. Discover the configured portfolio namespace and complete member universe before publishing runtimes or enabling subscriptions.
2. Open and validate the portfolio database's integrity, schema, identity, configuration version, checkpoint and unresolved-operation state. Unsupported/corrupt state blocks globally.
3. Load the authoritative portfolio and lifecycle ledger read-only; validate order/fill/Trade/reservation/accounting relationships and the configured membership set.
4. If projections are retained, compare their source checkpoints to the authority. Rebuild from authority or block the consumer; never use a projection to establish that no open Trade or reservation exists.
5. Publish recovered in-memory views and only then enable any PAPER decisions/subscriptions. Any missing member database is not evidence of an empty portfolio.

If PR5 instead retains independent authoritative instrument databases, there is no cross-database transaction. That alternative requires a separately approved durable outbox/saga, globally unique operation IDs, idempotent replay, source watermarks and a global block during every incomplete reconciliation state. Do not describe separate SQLite commits as atomic across files.

## 5. Reservation identity and required records

Do not use the current sequential `res-N` as a globally stable identity. A future schema should persist a random opaque `reservation_id` once and enforce uniqueness. It should also store normalized, separately queryable ownership fields rather than hoping a hash can establish relationships.

Required linked fields (not all need be encoded in an identifier):

- `schema_version` and `portfolio_id` (stable non-secret account/simulation namespace; owner must decide whether separate strategies share a portfolio).
- Canonical instrument identity: exchange, instrument ID, timeframe. Keep display symbol separately; do not use it as a unique key.
- `setup_id`, `order_id`, `decision_id`, `trade_id`, and lifecycle-store/portfolio-run identity where applicable.
- Opaque policy-capture/context record reference and the risk/capital decision-context record reference. These references are linkage, not approved digests.
- Reservation ID; creation sequence; last state sequence; explicit lifecycle state; creation and terminal event IDs.
- Exact reserved risk, capital/notional amount, direction, correlation group, equity basis/reference, and the portfolio configuration/cap version used by the gate.
- For release/adjustment: matching reservation ID, prior version/sequence, amount before/after, reason, closing Trade ID and realized P&L event reference.

Never persist credentials, API keys, access tokens or secret configuration. Owner/account namespace should be opaque and non-secret.

### Required invariants

1. Every accepted/fill-eligible order has exactly one reservation before the portfolio approves capacity-consuming work, or an explicit no-reservation decision under a documented neutral-cap policy.
2. Every open Trade has exactly one ACTIVE reservation linked to the same portfolio, instrument, order, decision and Trade.
3. A definitively closed Trade has no ACTIVE reservation; exactly one matching release event exists and is applied once.
4. A reservation cannot be owned by multiple Trades; a Trade cannot have multiple ACTIVE reservations unless an explicitly approved multi-leg model says so.
5. Canonical instrument and portfolio identities cannot collide because of display-symbol equality or runtime discovery order.
6. Amounts and risk inputs match the authoritative filled Trade semantics and the persisted portfolio decision context; invalid, missing or unsupported inputs yield no accepted reservation.
7. Release requires an ACTIVE exact-ID reservation and matching closed Trade evidence. Unknown/repeated release is a conflict/no-op only if the event ID is an exact replay; it must not book P&L twice.
8. New PAPER decisions and fills are globally blocked until the complete portfolio recovery barrier succeeds. A single bad/unavailable instrument store prevents partial portfolio activation.
9. Recovery never infers relationships from amounts, symbols alone, or approximate timestamps and never substitutes current policy defaults for missing capture evidence.
10. A snapshot/checkpoint is usable only if its event sequence and all referenced lifecycle records are complete, monotonic and integrity-checked.

Current stored evidence cannot prove these invariants: Trade lacks full instrument/portfolio/reservation IDs; stores are separate; there is no global event sequence or completeness watermark; and releases/adjustments are not recorded in SQLite.

## 6. Proposed startup and recovery state machine

```text
DISABLED
   | configured portfolio DB + configured universe identity set
   v
DISCOVERING (no subscriptions / no decisions)
   v
VALIDATING_PORTFOLIO_DB + every expected instrument lifecycle record
   | any unavailable/corrupt/stale/incomplete/unsupported source
   +-------------------------------> BLOCKED_OPERATOR_RESOLUTION
   v
STAGING_RECOVERY (read-only decode; no mutation/publication)
   v
CROSS_VALIDATION (open Trades <-> active reservations <-> order/decision/context;
                  closed Trades <-> one release; account/portfolio totals)
   | any missing/duplicate/orphan/mismatch
   +-------------------------------> BLOCKED_OPERATOR_RESOLUTION
   v
ATOMIC_PUBLISH (publish the fully reconstructed shared state once)
   v
ACTIVE_PAPER
```

Required sequence:

1. Establish a stable configured `portfolio_id`, canonical universe cut and expected instrument-store identities before enabling subscriptions. Do not treat a failed/omitted instrument discovery as an empty instrument.
2. Open the one authoritative portfolio DB; validate integrity, schema, configuration compatibility, event/checkpoint sequence and no unresolved operation. Unsupported schema does not auto-migrate during production startup.
3. Enumerate every instrument lifecycle record referenced by the portfolio ledger and every configured instrument expected to participate. Missing referenced DB, unreferenced non-empty DB, duplicate identity/path, unknown timeframe or unreadable DB blocks recovery.
4. Read and validate each local record without restoring/publishing a runtime. Validate its local `load_state` predicates, plus global lifecycle/reference/sequence predicates.
5. Build a staged set of all OPEN Trades, terminal orders, closed Trades and account states. Require every open Trade to match exactly one active reservation; every active reservation to match exactly one open Trade (except only a separately specified in-flight reservation state); every closed Trade to match one applied release; no unresolved order/candle.
6. Verify reservation risk/capital values against the persisted fill and approved allocation basis; verify policy/context references and exact portfolio configuration version. Amount equality alone is insufficient.
7. Reconcile local account records with the defined portfolio accounting model. Do not sum per-instrument balances by assumption. Define whether shared equity is a starting basis plus portfolio-wide realized P&L, whether unrealized P&L is included, and how daily/weekly loss windows and timezone/day rollover work.
8. Check global count and aggregate totals from authoritative records against stored checkpoint totals. Independently recompute reserved risk, notional/capital, exposure, realized P&L and open count. Any disagreement blocks.
9. Only after all instruments validate, atomically publish the staged in-memory state and mark recovery ACTIVE. Then attach callbacks and start subscriptions.
10. If any instrument is missing/unavailable/corrupt/stale/incomplete, preserve evidence and block the whole shared portfolio. Do not allow healthy instruments to run in a partial portfolio because they share the same risk budget.

Repeated recovery against the same committed checkpoint must be read-only and deterministic. A prior interrupted recovery must not write partial reservations; a durable `RECOVERY_IN_PROGRESS` marker may be used only if restart behavior is explicit and idempotent.

## 7. Reservation lifecycle, transaction and concurrency contract

The design must first correct operation ordering. Current `_portfolio_gate` reserves before later BrokerEngine checks. A future implementation must put all non-reserving validations before a capacity reservation where possible; then atomically create a reservation attempt tied to the order. If a reservation is intentionally held while fill processing occurs, every normal refusal must atomically cancel that exact reservation with the terminal order result. Ambiguous fill or commit outcomes must remain `UNRESOLVED`; never release capacity based only on an exception.

Recommended state machine:

```text
NONE -> HELD_FOR_DECISION -> ACTIVE_OPEN_TRADE -> RELEASED
                     \-> CANCELLED (definitive no-fill refusal)
                     \-> UNRESOLVED (ambiguous fill/write/recovery)
ACTIVE_OPEN_TRADE -> ADJUSTED (explicit validated amount change)
ACTIVE_OPEN_TRADE -> RELEASED (one authoritative close)
```

Every transition needs a unique operation/event ID and expected prior state/version. Duplicate exact delivery is idempotent; a duplicate ID with different payload or an unexpected transition raises a conflict. Do not permit direct “pop by symbol.” `PortfolioRiskManager` and `PortfolioState` should become in-memory projections/adapters of an authoritative ledger, not independent authorities.

With the recommended single portfolio DB, one database transaction should atomically include, for each logical boundary:

- Candidate decision and reservation hold/decline.
- Order attempt and terminal refusal/cancel.
- Fill confirmation, Trade/position open record, reservation activation, and the instrument candle checkpoint.
- Trade close, account realization, reservation release and close event.
- Any approved reservation adjustment and its context/audit event.

No order/fill should continue if the transaction outcome cannot be determined. If commit returns an exception after the database may have committed, reopen and inspect the operation ID; if the operation cannot be proven exactly once, mark unresolved and block. Do not retry the fill.

Two instruments may race for the last risk capacity. The reservation transaction must serialize the capacity check plus insertion/update. `can_accept()` followed by an unlocked `reserve()` is not an atomic decision. Use one transaction/lock on the authoritative portfolio DB and re-evaluate caps inside that serialization boundary. A stale process or second engine using the same DB must be rejected or coordinated by explicit single-writer/process locking.

### Crash/durability distinctions

| Failure class | Required evidence / proposed behavior | What is not implied |
|---|---|---|
| Python exception before transaction | No committed partial transition; mark unresolved if outcome after side effect is uncertain; block the runtime. | Does not prove process termination handling. |
| Process termination between steps inside one DB transaction | SQLite rollback or commit outcome validated by operation ID on reopen; no automatic fill replay. | Does not prove hardware/OS durability. |
| Mid-write / commit failure | Preserve DB and logs; verify transaction outcome; unresolved if unknown. | Exception injection alone is not process-crash evidence. |
| Database corruption/schema mismatch | Integrity/schema check fails and all shared PAPER remains blocked. | Integrity check is not a backup or corruption-proof guarantee. |
| Cross-database write split | Not applicable to authoritative writes in the recommended one-DB model. If projections exist, reconcile their sequence against central DB and rebuild/block; never merge authorities. | Per-DB atomicity is not cross-DB atomicity. |
| OS crash | Requires platform/filesystem/journal/synchronous testing and a qualified deployment contract. Until then, report uncertainty and block on inconsistent recovery. | Process-crash tests do not establish OS-crash durability. |
| Power loss | Requires platform-specific storage/hardware evidence, filesystem and device-cache qualification, and recovery testing. | `Flush`/SQLite `FULL` alone is not proof of durable directory or device state. |

## 8. Adversarial scenario matrix

| Scenario | Detection point | Required state / PAPER resume? | Evidence and operator action |
|---|---|---|---|
| Open Trade with no reservation | Global cross-validation | BLOCKED | Preserve both ledgers; operator must identify authoritative state; no synthesized reservation. |
| Reservation with no open Trade | Cross-validation; distinguish a committed HELD attempt from orphan | BLOCKED unless exact matching in-progress attempt is supported by explicit state machine | Preserve event/order evidence; no automatic release. |
| Two active reservations for one Trade | Unique Trade ownership constraint / cross-validation | BLOCKED | Preserve both records; operator selects correction only with source evidence and explicit authorization. |
| One reservation linked to two Trades | Unique reservation ownership constraint | BLOCKED | Same; never duplicate or split by inferred amount. |
| Same instrument ID under different exchanges | Canonical identity uniqueness check | May resume only if each has distinct valid identity and paths/reservations | Exact tuple keys; display symbol is not identity. |
| Duplicate instrument-store registration/path | Discovery before runtime construction | BLOCKED | Report both canonical identities and path collision; no subscription. |
| One DB from older backup | Per-store sequence/checkpoint vs central latest committed sequence | BLOCKED | Preserve backup and current central evidence; no automatic roll-forward. |
| One instrument DB unavailable | Store discovery/open | BLOCKED portfolio-wide | Report unavailable identity; do not activate other symbols. |
| Portfolio reservation commit, instrument projection not committed | Operation/checkpoint reconciliation | BLOCKED until projection is replayed/validated | With shared authority, projection can be rebuilt; with dual authority, outbox replay or operator resolution. |
| Instrument fill commit, portfolio event absent | Same | BLOCKED; cannot infer release/reserve from Trade alone | Do not create replacement reservation automatically. |
| Crash after fill before reservation activation | Transaction outcome/operation record check | One-DB transaction yields either full commit or no committed fill; unknown commit => BLOCKED | No fill replay; inspect operation ID. |
| Crash after Trade close before reservation release | Transaction check | One-DB close/release transaction atomic; otherwise BLOCKED | No independent release retry without idempotent event evidence. |
| Repeated release | Unique event ID and expected reservation state | Exact duplicate replay has no second P&L effect; mismatched duplicate BLOCKED | Keep original and duplicate event payloads. |
| Concurrent reservations exceed cap | Serialized check+reserve transaction | One succeeds, other declines; never exceed configured limit | Deterministic barrier/race test and DB invariant check. |
| Corrupt/unsupported schema | Open/integrity/version check | BLOCKED | Preserve DB copy; migration is separate and explicit. |
| Tampered reservation amount | Recompute against authoritative fill/context and event chain | BLOCKED | Amount and reference mismatch displayed; no coercion. |
| Missing/mismatched policy context | Cross-reference validation | BLOCKED | Never use current defaults. |
| Conflicting account totals | Accounting reconciliation checkpoint | BLOCKED | Show local and portfolio totals with source sequence; no silent choice. |
| Retry after partial recovery | Recovery marker/checkpoint and immutable operation IDs | Remain BLOCKED until same deterministic recovery completes | No partial in-memory state is published; repeat recovery is read-only/idempotent. |
| Refused order after reservation gate | Order terminalization transaction | REJECTED + reservation CANCELLED atomically | This is already a current in-memory leak possibility because later BrokerEngine route checks return early. |

## 9. Operator reconciliation workflow (design only)

1. Startup enters `BLOCKED_OPERATOR_RESOLUTION` for the portfolio and disables new PAPER decisions/fills across every instrument.
2. Produce a read-only incident package: portfolio ID/config version, database paths and schema versions, integrity results, record IDs, reservation and Trade links, event/checkpoint sequences, account totals, exact mismatch reasons, and hashes of database files. Redact secrets; do not print credentials.
3. Show original records side by side. The interface must label which source is authoritative by approved architecture. Never auto-merge or hide conflicting rows.
4. Permitted operator choices should be narrow: keep blocked; restore a verified backup; or request an explicitly authorized reconciliation operation based on independently verified evidence. “Release reservation,” “create reservation,” “mark filled/closed,” “use current policy,” and “discard row” are not casual UI toggles.
5. Any repair requires explicit owner/operator authorization, a reason, referenced evidence, before/after values, actor, timestamp, operation ID and immutable audit event. Preserve pre-repair DB copies; do not rewrite history in place without a migration/repair record.
6. Re-run the full validation from the beginning against all configured instruments and the portfolio ledger. Resume only when every invariant passes and the approved recovery checkpoint is published.
7. If evidence cannot uniquely establish the correct state, remain blocked. No automatic reconciliation timeout or best-effort continuation.

No such operator tool or audited repair procedure was found in the current code.

## 10. Proposed test matrix (not implemented or run)

| Test group | Target module | Required assertion |
|---|---|---|
| Empty and normal multi-instrument recovery | Future portfolio lifecycle store + `RealTimeEngine` | Empty state recovers; multiple open Trades map one-to-one to reservations; no callbacks/subscriptions activate before barrier completes. |
| Missing/orphan/duplicate reservation | Store recovery validation | Open Trade missing reservation, orphan reservation, duplicate reservation, duplicate Trade ownership all preserve evidence and block globally. |
| Canonical identity and store discovery | `RealTimeEngine` store discovery | Same display symbol across exchanges and same instrument ID across exchanges remain distinct; duplicate tuple/path and missing configured store block. |
| Refused order and held reservation | PAPER coordinator + broker adapter + store | Every early-return gate after hold writes order terminal and reservation CANCELLED atomically; no ghost reservation. |
| Fill/open/close transaction boundaries | Store + coordinator | Fill + Trade + reservation activation atomic; close + account P&L + release atomic; injected before-write/between-write/before-commit/after-commit outcomes recover exactly once or block. |
| Process termination | Isolated subprocess + temporary DB | Terminate subprocess at each transition boundary; reopen and assert one complete state or unresolved, never replay fill. |
| Concurrent reservation attempts | Portfolio store and gate | Deterministic barrier starts two symbols at remaining capacity; no cap overrun and one serial outcome. |
| Repeated events and recovery | Store | Same event ID/payload is idempotent; same ID/different payload conflicts; repeated startup produces identical state and no new writes. |
| Corruption/schema/backup regression | Store discovery/migration | Truncated DB, foreign-key issue, unsupported schema, older checkpoint/backup all block without mutation. |
| Account/portfolio reconciliation | Store/account adapter | Explicit equity basis, realized P&L, daily windows, open exposure and local-account relationship reconcile under documented arithmetic. |
| Operator-resolution evidence | Future operator tool | Conflict export is complete/redacted; resolution records preserve original values and requires authorization; failed revalidation remains blocked. |
| H1/H2 and unrelated route regression | Existing PAPER, OrderRegistry and live-boundary suites | Existing assertions stay unchanged; no live route invokes PAPER portfolio coordinator; known historical strategy identity failures remain visible. |

## 11. Migration and compatibility

- Existing per-instrument schema version 1 has no portfolio ownership or reservation records. It cannot be silently treated as a fully recoverable global portfolio.
- Existing stores with no open Trades can be imported only after all configured instrument stores are discovered, validated, and a portfolio configuration/equity basis is explicitly selected. Closed history and account totals must be checked for duplication and gaps.
- Existing stores with open Trades and no reservation provenance remain blocked by default. A separately approved migration may reconstruct candidate reservation records only if the owner accepts the evidence standard and an operator explicitly confirms each relation. Do not populate a confident reservation link from symbol/amount/time alone.
- The current `PortfolioRiskManager` symbol aggregate and `PortfolioState` reservation sequence are not byte-compatible or semantically equivalent. Migration must name which model is used and preserve its cap semantics, realized-P&L basis, correlation groups, deployment limits and daily-loss behavior.
- A new portfolio DB must be backed up and migrated as one authority. Any retained per-instrument DB becomes a projection labeled with source portfolio sequence; older projections are rebuildable from the authority or block use.
- No historical strategy identity pin, OOS artifact, or research result is updated by portfolio migration. Runtime-policy identity remains separate and unapproved.

## 12. Unresolved owner and architecture decisions

Owner decision update (2026-11-23): the owner approved PR1's one shared portfolio across configured instruments and all strategies using the same configured PAPER account, unless a separate portfolio is explicitly created and approved; PR3's ₹2,000 INR starting capital and realized net P&L headline semantics; PR2's direction to define one explicit risk contract with a single atomic reservation authority using `PortfolioState` concepts while explicitly preserving selected risk constraints; and PR4's held/same-candle/cancel-on-proven-no-fill/unresolved-on-ambiguity lifecycle direction. The full approval record is `PAPER_PORTFOLIO_RECOVERY_OWNER_DECISIONS.md`. These approvals do not authorize implementation and do not resolve the detailed questions below.

1. What stable, non-secret `portfolio_id` and account namespace are used across restarts? How are duplicate IDs, approved separate portfolios, and any strategy sub-budgets prevented from duplicating the ₹2,000 basis?
2. Which exact risk parameters and units are part of the approved PR2 contract: 3% risk cap application, notional/deployed capital, margin, maximum positions, direction/correlation limits, per-instrument limits, daily loss, and the currency/FX basis? Which `PortfolioRiskManager` constraints must be explicitly preserved?
3. What detailed portfolio equity/P&L rules apply across per-instrument Account objects? Are unrealized valuations allowed to affect risk without becoming reusable capital, and what timezone/window defines daily/weekly loss limits?
4. Is reservation amount capital/notional, risk amount, margin, or multiple separately constrained quantities, and which final Trade/order fields define each after sizing caps and simulator normalization?
5. PR4 semantics are approved: deterministic non-mutating validations first where possible; uniquely linked `HELD` reservation before the same-candle attempt; atomic cancellation only on proven normal no-fill refusal; unresolved retained hold on ambiguity; atomic fill/Trade linkage; and close/release/P&L exactly once after authoritative reconciliation. Which exact refusal/error classes and transaction/replay protocol establish those states?
6. Must realtime PAPER always require the shared DB, or may an explicitly volatile in-memory session remain supported? Production `main.py` currently supplies an instrument lifecycle directory, but API callers can omit it.
7. Is a single multi-instrument DB acceptable as a portfolio-wide availability and lock boundary? If not, owner must accept a saga model and global pause during incomplete cross-store reconciliation.
8. What filesystem/platform contract and backup/restore process will be supported? No OS-crash or power-loss guarantee follows from this design.
9. Who can authorize reconciliation, and what independent evidence is required for manual release, reservation creation, close confirmation, or database restore?
10. What audit retention duration applies to reservation/event records? No duration is inferred.

Technical recommendation is not owner approval. Approving this design does not authorize implementation, migration, operator tooling, or release.

## 13. Scope exclusions and non-guarantees

- No code, runtime behavior, tests, persistence schema, reservation semantics, or risk limits changed in this milestone.
- H3 remains **PARTIALLY IMPLEMENTED / OPEN**. Shared reservation persistence and recovery remain incomplete.
- M1 duplicate completed candle keys, M2 missing OrderIntent capture-reference ambiguity, M3 initial-stop validation, M4 schema/transaction/event-integrity gaps, and L1 context schema validation remain open.
- The full canonical suite has not been run for the current H3 milestone. Historical strategy identity failures remain unresolved and pins must not be rewritten to hide them.
- `VerifiedPaperRuntime`, research queue execution, and direct callers without a configured lifecycle store remain outside the coordinated H3 guarantee.
- No cross-database atomicity, OS-crash durability, power-loss durability, profitability, production readiness, live safety, or live authorization is claimed.

## 14. Future implementation acceptance criteria

Implementation requires a separate explicit authorization after owner decisions above. Before any release claim, it must:

1. Select and version one authority model; preferably one shared database for all authoritative portfolio and instrument lifecycle facts.
2. Define stable portfolio and instrument identities, reservation lifecycle, cap/equity/P&L semantics, and operation idempotency.
3. Stage all runtime/store recovery and publish no instrument until the whole portfolio passes.
4. Make check-plus-reserve atomic and coordinate concurrent instrument callbacks.
5. Make order refusal/cancellation, fill/Trade/reservation activation, close/account update/reservation release transactional under the chosen authority.
6. Reject missing, duplicate, orphan, stale, corrupt, unsupported, mismatched or unknown records without changing them.
7. Add migration and backup/restore procedures that preserve original evidence and block ambiguous legacy open Trades.
8. Implement authorized operator reconciliation or explicitly require manual offline recovery without a UI.
9. Pass the proposed deterministic concurrency, failure-injection, process-termination, restart, corruption and multi-instrument tests on the supported platform matrix.
10. Preserve H1/H2, D1–D10, live-boundary and historical identity assertions; full suite and any historical identity failures must be reported accurately.

## 15. Final decision gate

**DESIGN READY FOR OWNER REVIEW** — PR1/PR3 headline semantics and PR2/PR4 architecture directions are recorded as owner-approved. Stable portfolio identity, detailed risk and accounting parameters, exact PR4 outcome classification, PR5 persistence topology, operator-resolution authority, and platform/durability details remain unresolved. This design recommends one shared authoritative database; PR5 is still undecided. Deterministic reconstruction alone is insufficient evidence, and independent authoritative SQLite files cannot provide cross-file atomicity.

**NO IMPLEMENTATION AUTHORIZED OR PERFORMED.**  
**PAPER / RESEARCH ONLY — LIVE NO-GO.**  
**Runtime-policy identity remains NOT APPROVED.**

## 16. Implementation blueprint addendum (design only, 2026-11-23)

This section records implementation sequencing and acceptance boundaries in the existing canonical recovery design rather than creating a duplicate `PAPER_PORTFOLIO_IMPLEMENTATION_BLUEPRINT.md`. It does not select PR5 or authorize implementation.

### Authority and identity contract

If PR5 later selects the recommended single-database topology, that database is the sole authority for coordinated real-time PAPER portfolio facts. The authority must own a stable non-secret portfolio identity, configured membership/version, accounting/risk basis, decisions and contexts, order attempts, reservation records/events, fills, open/closed Trade lifecycle, P&L events, operation IDs, monotonically ordered event/checkpoint positions, and recovery state. No local `Account`, instrument database, cache, or display symbol may independently authorize a decision, fill, close, reservation, or release.

Every durable lifecycle event must bind to the approved portfolio namespace and a canonical ownership chain: exchange + stable instrument identity + timeframe where applicable + strategy/context reference where applicable + decision ID + order ID + Trade ID + reservation ID + operation/event ID + expected prior state/version. IDs must not contain credentials and must not rely on process-local sequences or display symbols for global uniqueness. The exact fields/schema remain subject to PR5 and identity-schema review.

### Target state transitions

```text
decision
  ├─ deterministic refusal ───────────────> terminal DECLINED (no reservation)
  └─ capacity accepted ───────────────────> reservation HELD
       ├─ proven no-fill ─────────────────> terminal REJECTED + CANCELLED
       ├─ confirmed fill + Trade commit ──> FILLED + ACTIVE_OPEN_TRADE
       └─ ambiguous outcome ──────────────> UNRESOLVED + hold retained

ACTIVE_OPEN_TRADE
  ├─ authoritative close/account commit ─> CLOSED + P&L booked + RELEASED
  └─ ambiguous close/commit ──────────────> UNRESOLVED + no duplicate booking
```

An exact duplicate operation ID/payload may be acknowledged idempotently. Reusing an ID with a different payload, observing an unexpected prior version, or being unable to prove a commit result is a conflict and blocks the shared portfolio. There is no automatic fill retry, guessed no-fill, release by symbol, or best-effort cross-store merge.

### Required transaction boundaries under a single authority

1. Deterministic decision record plus unique `HELD` reservation, with capacity check serialized in the same transaction.
2. Proven no-fill order terminalization plus exact reservation cancellation in one transaction.
3. Confirmed fill record plus Trade creation/link plus reservation activation in one transaction.
4. Authoritative close plus complete net-P&L event, account/portfolio update, and exact reservation release in one transaction.
5. Recovery checkpoint and event sequence advanced consistently with the committed lifecycle transition.

These are target invariants, not properties of the current per-instrument store. A transaction exception with unknown commit outcome is resolved only by read-only operation-ID inspection; absent conclusive evidence, remain blocked. Independent SQLite files cannot make these transitions globally atomic. If PR5 rejects one shared database, a separately designed/approved outbox or saga must represent split states and prevent all portfolio members from resuming until reconciliation completes.

### Global recovery and activation sequence

1. Load the approved portfolio identity/configuration and enumerate its complete configured instrument universe.
2. Open and validate the authoritative portfolio database/schema read-only; reject unsupported schema or incomplete transaction evidence.
3. Validate all decisions, order attempts, fills, reservations, Trades, closes, accounting events, operation IDs, references, and event/checkpoint sequences.
4. Reconcile configured membership and any projections against their source sequence; projection data cannot fill gaps in authority.
5. Prove one-to-one ownership between every applicable open Trade and one ACTIVE reservation; reject orphans, duplicates, mismatched amounts/context, and closed Trade holds.
6. Reconcile shared accounting totals against authoritative close events and explicit basis; do not sum local Account starting balances.
7. Publish the recovered in-memory shared state once, only if every invariant passes. Then create instrument runtimes and enable subscriptions/decisions.
8. On any missing, unavailable, stale, corrupt, conflicting, or unsupported member, preserve all evidence and keep the entire shared portfolio blocked. No healthy instrument may continue independently.

### Concurrency and acceptance contract

Capacity check and reservation write must serialize across all instruments. The initial single-writer recommendation still requires an enforceable process/portfolio lock; in-process callback serialization alone is insufficient. Acceptance must use deterministic barriers for two instruments competing for the final capacity and prove no over-reservation.

Before a separately authorized implementation can be accepted, the existing proposed matrix must additionally demonstrate: canonical identity uniqueness across exchanges/symbol collisions; duplicate and conflicting operation replay; each before/between/before-commit/after-commit failure point; process termination and reopen at every lifecycle boundary; missing/stale/corrupt member and backup regression; exact close idempotency; projection sequence mismatch; no activation before global recovery; and preserved original evidence for every blocked conflict. Full canonical tests must run on each supported platform, with existing identity pins unchanged. Process-crash evidence must not be described as OS-crash or power-loss durability.

### Gates remain separate

Owner semantic decisions do not by themselves approve an architecture or schema. PR5 persistence selection, architecture review, implementation authorization, test acceptance, and release authorization are separate gates. PR5–PR10 remain `UNDECIDED`; implementation remains **NOT AUTHORIZED**; H3 remains **PARTIALLY IMPLEMENTED / OPEN**.
