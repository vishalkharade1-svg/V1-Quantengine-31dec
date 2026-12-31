# Strategy Lab architecture

**Safety state:** PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED — NO EDGE ESTABLISHED.
This document describes the research-only Strategy Lab and reproducible
backtesting layer added on top of the Market Terminal contracts
(`market-candles/1`, `technical-series/1`). Nothing here can submit a
live order, activate a strategy, or promote a result.

## Component map

| Layer | Implementation | Role |
|---|---|---|
| Strategy spec | `core/research/strategy_lab.py` (`StrategySpec`, `builtin_spec`, `validate_strategy_config`, `create_pipeline`) | Versioned declaration of the one executable builtin strategy: required history (200 bars, EMA_200 warm-up), required indicators, supported timeframes, empty free-form config schema (risk target is owned by the captured TradingPolicy), implementation hash over `STRATEGY_CORE_FILES + RUNTIME_INFRA_FILES` via `strategy_identity.compute_composite_digest` |
| Registry | `core/risk/strategy_registry.py` + `core/risk/trading_policy.py` | SemVer definitions, metadata/policy versions, status machine, audit hash-chain. Registration is metadata only; it never grants execution |
| Experiments | `core/monitoring/research_backtest_service.py` (jobs, queue, cancel, retry, reproduce) | Async bounded diagnostic jobs over the canonical Backtester; content-addressed result artifacts; restart recovery; holdout reservations |
| Engine | `backtesting/backtester.py` + `core/pipeline/institutional_pipeline.py` + `core/backtesting/trade_simulator.py` | Deterministic candle-by-candle replay; prefix-only indicator/decision causality; eligibility-delayed fills; conservative stop-first ambiguity |
| Ledgers | `core/research/journal/` (`ResearchJournal`, `ResearchRepository`) | Per-bar observer of setups/orders/trades incl. rejections/expiries; attached to every canonical service run and persisted as `decision_ledger` in the result artifact |
| Data | `data/market_terminal.py` archives + service datasets (`data/history`) | Immutable content-addressed candle datasets (`dataset_reference`); service datasets are byte-identified local caches, classified Class B (below) |
| Metrics | `core/analytics/performance.py` (`PerformanceAnalytics`) | Closed-trade metrics, equity curve, drawdown, ambiguous triad, modeled-cost totals |
| Evaluation | `core/validation/walk_forward.py`, holdout reservations, preregistration | Fold separation with overlap disclosure; one-use holdout inputs; no automatic promotion |
| UI/API | Workstation API `/research/*`, dashboard Research Lab | Authenticated (`research.read` / local-admin `research.run`), confirm-gated mutations |

## Strategy interface

The executable strategy is the builtin `InstitutionalPipeline` created
per run by `create_pipeline(spec, context)` with a fresh
`PipelineContext` whose `policy_capture` is the job's captured policy.
There is no free-form user-code execution path and no strategy-supplied
execution instructions: decisions flow DecisionEngine → ExecutionEngine
→ RiskEngine, which independently validates geometry, exact selected
RR (`risk_reward_allowed`, RR = 2N for 0.5:N), post-cost survival, caps
and kill-switch/loss limits, then stamps versions and creates the
registered `OrderIntent`. The Backtester breakout-resize path prefers
the run's captured policy over the live singleton so operator edits
after submit cannot leak into a captured replay.

## Experiment identity and reproducibility

Every diagnostic job captures at submit: dataset SHA-256, strategy and
policy versions, full policy snapshot, execution assumptions (costs
explicit, provenance-labelled), software-environment digest
(LF-normalized hashes over the declared replay file list, now including
setup builder, accounting, indicators, order registry, strategy_lab
and `config/risk_settings.py`), and:

- `config_fingerprint` — SHA-256 over canonical JSON of the
  volatile-free input payload (excludes job_id, timestamps, capture_id).
- `data_timing_class` — Class B for current local-cache datasets.

Result artifacts additionally store `output_fingerprint` over
metrics/trades/equity/folds/outcomes/decision-ledger identity
(excluding `run_configuration`, which embeds job_id/created_at), so an
exact rerun can match despite new job identity.

Reproduction: `POST /research/backtests/reproduce {job_id, confirm}`
re-submits from the captured snapshot as a new linked job
(`reproduces`); `GET /research/backtests/{id}/reproduction` returns a
verdict: `EXACT_MATCH`, `MATCH_WITHIN_TOLERANCE`, `MISMATCH`,
`BLOCKED_MISSING_ARTIFACT`, or `BLOCKED_VERSION_MISMATCH` (config or
environment digest drift). Source drift between submit and run fails
the job (`replay_source_changed`) before any candle executes.

## Point-in-time policy

Timestamp model: `open_time` = bucket start (UTC epoch seconds),
`close_time` = exclusive bucket end, `received_at` = local observation
time recorded by the producer, `available_at` (terminal datasets) =
max(receipt, close). Decisions consume only candles already appended
to the replay context (prefix-only); registry orders cannot fill on
their creation candle (`eligible_from_bar = created+ENTRY_DELAY_BARS`);
breakout continuation fills at next-bar open; invalidation precedes
same-bar entry touch.

Data timing classes:

- **CLASS_A_POINT_IN_TIME_VERIFIED** — built only by
  `build_class_a_dataset` (`core/research/strategy_lab.py`), which joins
  the closed-candle delivery journal (finality + `observed_at`
  evidence) with the latest normalized observation received by that
  time, accepting only deliveries within an explicit
  `[close_time, close_time+bound]` window (default 600s) and counting
  every rejection. Genuine build over the live journals yielded 2,060
  BTCUSDT 1m candles (11 deliveries rejected, max delay 315s), and the
  full path journal → archive → service import
  (`import_terminal_archive`, sidecar provenance) → canonical job →
  reproduce has been exercised end-to-end with verdict EXACT_MATCH.
  Service cache datasets without a sidecar remain Class B.
- **CLASS_B_HISTORICAL_FINALIZED** — genuine provider content/finality
  verified, original observation times unproven. All current service
  datasets and terminal archives are Class B (unverified local cache
  where applicable). Class B supports labelled historical-close
  simulation only — never point-in-time execution-fidelity claims.
- **CLASS_C_RESEARCH_DERIVED** — documented lineage required.
- **CLASS_D_SYNTHETIC_TEST** — fixtures only; rejected by provider
  dataset/archive interfaces and never presented as market evidence.

Residual intrabar ambiguity: after a fill, the fill candle's full
range is applied to stop/target checks (SL-first, `ambiguous=True`).
OHLC cannot order intrabar events; the policy is conservative and
flagged, documented in the causality audits.

## Execution and cost model

Order types actually modelled: resting limit retest, market
confirmation (close beyond entry), and breakout continuation
(next-bar open). Unsupported types are not offered. Fills book
commission/slippage exactly once at close (`net_pnl = gross −
commission − slippage − funding`); service runs use either explicit
zero legacy costs (labelled as such) or a NOTIONAL CostSpec from
recorded assumptions (`USER_ASSUMED_NOT_VENUE_VERIFIED` when
configured). Funding is `NONE` in service assumptions. Spread in the
canonical market context is zero — a known limitation, not a claim.

## Research governance

Statuses (UNTESTED → … → ROBUSTNESS_REVIEWED / RESEARCH_REJECTED) are
labels only; no metric threshold auto-advances a strategy, and no
backtest result enables PAPER_READY, entry arming, or any live path.
Candidates persist as `RESEARCH_ONLY_NOT_REGISTERED` with
`activation_allowed=False`. Holdout inputs are one-use reservations;
walk-forward overlap is disclosed, and independent aggregation is
only claimed for disjoint, factory-isolated, fully-closed folds.
Failed and losing experiments are preserved, never deleted or rewritten.

## API surface (Strategy Lab additions)

- `GET /research/strategies` — versioned builtin spec incl.
  implementation hash (`research.read`).
- `POST /research/backtests/reproduce` `{job_id, confirm:true}` —
  linked rerun, 202 (`research.run`, PAPER_ADMIN audited).
- `GET /research/backtests/{id}/reproduction` — fingerprint verdict.
- `GET /research/backtests/{id}/export` — complete research package
  (manifest fingerprints, metrics, trades, equity, folds/outcomes,
  decision ledger identity) as machine-readable JSON, sealed with a
  `package_sha256` checksum verifiable via
  `strategy_lab.verify_export_package` (tamper-evident, not signed).
- `GET /research/backtests/{id}/progress/{since_percent}/{wait_seconds}`
  — long-poll (≤25s) returning on progress/status change; the
  dashboard refresh loop waits on it instead of fixed-interval polling
  while a job is active.
- Existing: submit/cancel/retry, results, history, campaigns,
  candidates, ranking, holdouts, reports (see handoff docs).

## Known limitations

- One executable strategy (the builtin); registry metadata alone is
  not executable code, by design.
- No push-streaming of progress (2s polling); progress percent and
  RUNNING cancel are now rendered.
- Environment pinning covers declared replay files, not installed
  dependency versions or a git tree hash of the working set actually
  imported; reproducibility block says so explicitly.
- Multiple metric families remain (canonical, lab, analyzer) with
  different denominators; comparisons must stay within one family.
- Fold cold-start indicator warm-up differs from continuous replay.
- Authenticated browser E2E for the new buttons is covered by Node
  smokes + API tests, not a live operator session drive.
