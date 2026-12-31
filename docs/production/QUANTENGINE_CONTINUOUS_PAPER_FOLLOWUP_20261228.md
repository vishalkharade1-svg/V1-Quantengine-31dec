# QuantEngine continuous data and PAPER verification

## Verdict

**PARTIAL — PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE ESTABLISHED.**

The isolated production PAPER assembly received real public Delta Global REST candles for five of six symbols during a 1,801.09-second observation. Four symbols delivered contiguous starts. BTCUSDT re-baselined once and skipped two starts in the runtime delivery sequence. SOLUSDT returned no rows in the bounded one-, two-, and three-day windows. All contract terms remained unverified. Entry authorization stayed disarmed, and no strategy promotion was performed.

## Repository baseline

At the start of this increment, branch `codex/production-hardening-next` pointed to `501014b59ce2d325846eb751ea2d407a42f5a49f` and `git status --short` reported 328 entries. The worktree already contained extensive modifications and untracked files. Changes from earlier work and this increment overlap. The status after this increment is available in the accompanying repository-state snapshot. No reset, stash, commit, push, or cleanup was performed. The initial full file-by-file status was not retained, so attribution of earlier mixed changes remains uncertain.

## Runtime evidence

The [30-minute evidence](../../reports/paper_public_rest_observation_20261228/delivery_evidence.json) was generated from the [runtime samples](../../reports/paper_public_rest_observation_20261228/samples.jsonl) and the adjacent delivery journal. The run began at 2026-12-25 11:44:21 UTC and ended at 12:14:22 UTC. File names use the reporting date. The source was `https://api.delta.exchange/v2/history/candles`, with real public REST responses and locally normalized closed candles. The run used the existing production PAPER assembly in a separate directory, with evaluation started and entry authorization disarmed. It did not restart or change the user's workstation.

| Symbol | Polls | Runtime deliveries | Delivered starts UTC | Delivery verdict |
|---|---:|---:|---|---|
| BTCUSDT | 110 | 28 | 11:44–12:13, two missing starts | PARTIAL |
| DOGEUSDT | 108 | 30 | 11:44–12:13 | PASS |
| ETHUSDT | 111 | 30 | 11:44–12:13 | PASS |
| PAXGUSDT | 111 | 30 | 11:44–12:13 | PASS |
| SOLUSDT | 33 | 0 | None | BLOCKED |
| XRPUSDT | 110 | 30 | 11:44–12:13 | PASS |

PASS here covers observed delivery continuity only. The runtime routed 148 candles, with zero route errors and zero unrouted candles. Each of the four analytical stages completed 148 calls in total. No candidates, risk intents, adapter calls, open positions, or closed trades were observed. This run does not prove a market-triggered fill. Provider-row counters include repeated historical rows and must not be interpreted as unique candles.

The [four-minute follow-up](../../reports/paper_public_rest_followup_20261228/delivery_evidence.json) observed four delivered candles each for the five responding symbols. Their sampled subscription states remained LIVE after the REST cadence correction. SOLUSDT remained RECONNECTING with empty responses. This shorter run verifies the status change and does not replace the 30-minute observation.

## WebSocket and persistence

The [first multiplex diagnostic](../../reports/delta_global_multiplex_30min_latest.json) received a subscription echo and candle frames for all six symbols. It ended after 615.22 seconds with `ConnectionClosedError`. Each symbol had ten distinct starts and nine adjacent rollovers.

The [reconnecting diagnostic](../../reports/delta_global_multiplex_recovery_20261228.json) ran for 1,800.30 seconds from 12:31:57 UTC. It observed a subscription echo, 185 candle frames and 5 trade frames across the six symbols. There were no reconnect attempts in that run. BTCUSDT had 31 distinct starts and 30 adjacent rollovers. Each other symbol had 30 distinct starts and 29 adjacent rollovers. No symbol had a non-minute step in its observed distinct starts. These are raw public socket observations, and the diagnostic did not deliver candles to PAPER. The earlier failed session and the mocked reconnect tests provide separate evidence about failure handling.

The production socket remains opt-in and subject to the existing evidence gate. The six saved single-symbol captures each failed the current gate because no trade frame was present in that capture. The multiplex summary alone cannot establish per-symbol trade evidence or satisfy the single-symbol capture format. The selected REST transport was retained.

The REST transport journals raw rows, normalized events and delivery results. The observed BTC rebaseline ingested provider rows without replaying missed candles into the strategy. New counters expose rebaseline rows, skipped closed candidates and missing intervals in the response. Existing restart and recovery tests cover this behavior. The journals preserve evidence separately from the in-memory stage counters.

The verified Global socket now exposes candle and trade subscription echoes separately, last connection and heartbeat timestamps, and the last valid market-event receipt per symbol. These are observations and leave the existing socket evidence and candle-finality gates intact. A new connection clears acknowledgement state.

## PAPER routing and risk

The active broker previously called the simulator directly. It now calls the existing `PaperExecutionAdapter.execute` after the existing gates and before `TradeSimulator.open_trade`. An invalid adapter response or exception refuses the route. The lifecycle coordinator continues to own order and position persistence. The adapter records an accepted intent, which does not establish a fill. Isolated tests cover acceptance, refusal, wrong identity and exception, with a simulator call assertion.

The existing selected policy can produce 4:1 while the configured minimum is 6:1. PAPER sizing and routing now enforce the configured minimum without changing the stored policy. The standalone PAPER fill path uses the same check. Stage observations expose the refusal reason. The ratio is planned price distance before costs. No risk parameter, strategy hypothesis, frozen research, or live route was changed.

## Tests

`python -m compileall -q .` passed. The terminal instrument and candle chart Node smoke tests passed.

The focused market-data and PAPER command below reported 86 passed and 9 subtests passed. The repository snapshot guard returned exit code 1 because the worktree already differs from its frozen manifest.

```powershell
python -m pytest tests/test_verified_socket_transport_phase2.py tests/test_verified_public_candle_transport.py tests/test_delta_market_events_phase1.py tests/test_verified_rest_candle_transport_phase2.py tests/test_rest_subscription_health.py tests/test_paper_adapter_routing.py tests/test_paper_rr_floor.py -q --tb=short
```

The expanded PAPER lifecycle run reported 85 passed and 15 subtests passed before the final recovery-counter addition. The full `python -m pytest tests/ -q --tb=short` run was interrupted after its progress output stopped near 63% for several minutes. The log contains failure and error markers, and the full suite has no final summary. Collection found 6,318 tests. A separate run of `tests/test_broker_engine.py` reported 8 failed and 7 passed because its old fixtures construct a PAPER broker without the required lifecycle owner. The older runtime-integration fixture likewise lacks a lifecycle store. These failures remain unresolved. The frozen manifest and assertions were preserved.

## Remaining issues

| Priority | Evidence and required resolution |
|---|---|
| P1 | SOLUSDT returned empty REST windows throughout both observations. Provider support or a verified alternative source is required. The transport remains blocked for this symbol. |
| P1 | BTCUSDT skipped two runtime delivery starts during one rebaseline. New counters expose this disposition. Further sustained observation is needed to establish recovery behavior under provider delays. |
| P1 | Public catalog identity did not establish complete executable contract terms for any of the six symbols. Authoritative terms must be verified before PAPER entry eligibility. |
| P1 | The full test suite remains failing and incomplete. Legacy broker and runtime fixtures do not satisfy current lifecycle construction requirements. Further failures need individual triage. |
| P2 | Selected 4:1 policy remains below the configured 6:1 floor. New PAPER entries using that selection are refused. Changing the selection requires an explicit policy decision. |
| P2 | No genuine market-triggered PAPER fill or portfolio PnL change was observed. Isolated synthetic-book tests establish local plumbing only. |
| P2 | The running user workstation has not been restarted with these changes. Its current state is independent of the isolated observation. |

## Reproduction

```powershell
python -m scripts.observe_paper_public_rest --symbols BTCUSDT DOGEUSDT ETHUSDT PAXGUSDT SOLUSDT XRPUSDT --seconds 1800 --interval 60 --evaluate --output-dir reports/paper_public_rest_new_run
python -m scripts.summarize_paper_public_rest reports/paper_public_rest_new_run
python -m scripts.check_delta_multiplex_candles --seconds 1800 --reconnect --output reports/delta_global_multiplex_new_run.json
```

Use a new output directory for each PAPER observation. Entry authorization remains disarmed. The socket diagnostic is independent of the workstation transport selection.

## Changed-file register

The [post-run Git status](../../reports/paper_public_rest_observation_20261228/repository_status_after.txt) lists all 336 status entries. The following files are attributable to this increment. Other entries include pre-existing and earlier mixed work and cannot be reliably attributed from the available baseline.

| File | Change and behavior | Validation |
|---|---|---|
| `core/live/broker_engine.py` | Routes validated PAPER intents through the existing adapter before simulation. Refuses an invalid response. | `tests/test_paper_adapter_routing.py` |
| `data/realtime/verified_rest_candle_transport.py` | Reports expected idle cadence and rebaseline disposition. Candle admission is unchanged. | `tests/test_rest_subscription_health.py`, `tests/test_verified_rest_candle_transport_phase2.py` |
| `data/realtime/subscription_manager.py` | Uses the REST cadence hint for the default health threshold. Explicit thresholds remain authoritative. | `tests/test_rest_subscription_health.py` |
| `data/delta/verified_socket_transport.py` | Reports per-symbol candle/trade echoes, heartbeat and valid event timestamps. | `tests/test_socket_subscription_observations.py`, `tests/test_verified_socket_transport_phase2.py` |
| `core/monitoring/paper_workstation.py` | Exposes recovery counters in the read model. | Focused transport tests and dashboard smoke tests |
| `core/monitoring/dashboard.html` | Displays recovery counts in transport diagnostics. | `tests/dashboard_terminal_instrument_smoke.js`, `tests/dashboard_candle_chart_smoke.js` |
| `tests/test_verified_rest_candle_transport_phase2.py` | Adds assertions for rebaseline disposition. | Focused transport suite |
| `tests/test_rest_subscription_health.py` | Tests default cadence and explicit stale thresholds. | Focused transport suite |
| `tests/test_paper_adapter_routing.py` | Tests adapter acceptance and refusal before simulation. | Focused PAPER suite |
| `tests/test_multiplex_diagnostic_reconnect.py` | Tests diagnostic resubscription after a disconnect. | Focused test with a simulated socket |
| `tests/test_socket_subscription_observations.py` | Tests separate control, acknowledgement and market-event observations. | Focused socket suite |
| `scripts/observe_paper_public_rest.py` | Adds an isolated runtime observer with disarmed entries. | 1,801-second and 242-second public runs |
| `scripts/summarize_paper_public_rest.py` | Derives per-symbol delivery evidence from recorded journals. | Both generated evidence files |
| `scripts/check_delta_multiplex_candles.py` | Adds optional diagnostic reconnect and session evidence. No production transport selection changes. | Public diagnostic run, recorded separately |
| `reports/paper_public_rest_observation_20261228/` | First runtime journal, samples, summary, and repository status. | `scripts.summarize_paper_public_rest` |
| `reports/paper_public_rest_followup_20261228/` | Post-correction runtime journal and samples. | `scripts.summarize_paper_public_rest` |
| `reports/pytest_full_followup_20261228.log` and `reports/pytest_collection_followup_20261228.log` | Preserve incomplete full-suite progress and collection evidence. | Direct inspection of pytest output |
| `docs/production/QUANTENGINE_CONTINUOUS_PAPER_FOLLOWUP_20261228.md` | Records this increment's evidence and limitations. | Manual review against journals |

The preceding increment also changed the PAPER floor checks, risk-stage observations and their tests. The earlier [audit](CONTINUOUS_DATA_PAPER_PIPELINE_AUDIT_2026-12-24.md) describes those changes and their test evidence.
