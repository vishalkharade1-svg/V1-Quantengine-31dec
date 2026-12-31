# Runtime Policy Lifecycle and Historical Semantics Audit

**Audit date:** 2026-11-22  
**Repository:** `vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**Expected and actual HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Identity schema approval:** **IDENTITY SCHEMA NOT APPROVED**  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Executive findings

1. The runtime TradingPolicy is loaded into a process-global `TradingPolicyManager` from `data/runtime/risk_policy_overrides.json`, or from compiled defaults if the file is absent. The manager does not expose a run-scoped freeze/version protocol.
2. Some invalid persisted content fails closed, but not all supplied configuration reaches validation: normalized-empty instrument keys are silently skipped and unknown top-level fields are ignored. Missing fields materialize defaults. Legacy `min_rr` values below the 6.0 floor are deliberately migrated upward in memory without modifying the old file.
3. `TradingPolicy` is a frozen dataclass of scalar fields, but the manager replaces its global/override object references when setters run. Individual getters lock only for lookup. A caller holding an old object keeps that old immutable object; later getters can return a new one. Several paths read a policy and separately call `risk_reward_allowed()`, which performs another lookup. A change can therefore affect later checks within a larger operation.
4. The system has no reliable run-wide policy freeze boundary or policy change history bound to a run. The current research reports do not record a TradingPolicy digest or complete effective policy snapshot. A final policy JSON file cannot reconstruct earlier in-process or temporary override state.
5. Execution mode and other runtime settings are resolved independently from TradingPolicy. Risk-per-trade, starting balance, entry timing/modes, environment mode, instrument universe, and execution gates can change behavior but are outside the proposed TradingPolicy payload.
6. Historical artifacts preserve useful but partial evidence. The Phase 17–19 records preserve a legacy strategy hash and varying data/economics provenance, not current TradingPolicy state. Phase 26 records a diagnostic replay context including a limited setting snapshot and dataset hashes. Phase 22 explicitly distinguishes historical strategy identity from product runtime policy and states that pinned bytes are unrecoverable. Phase 206 remains unregistered and not approved for research.
7. The proposed runtime-policy state digest cannot safely be computed from the current snapshot alone. Malformed input can be discarded before snapshotting, numeric coercion is ambiguous, and live policy mutation is not version-bound to the run. Unsupported or ambiguous state must produce no identity.

## Preservation record

Before inspection, actual state was captured. The branch and HEAD matched the expected values. There were **0 staged paths**, **61 unstaged tracked paths**, and **41 untracked files**. `git diff --stat` reported 61 tracked files changed, 1,609 insertions, and 477 deletions. These pre-existing changes were preserved.

Uniquely named preservation records are outside the repository:

- Status (includes staged and unstaged status): `C:\Users\Admin\Projects\quantengine-baseline-logs\policy-lifecycle-20261122-014814-267-status.txt`
- Staged patch: `C:\Users\Admin\Projects\quantengine-baseline-logs\policy-lifecycle-20261122-014814-267-staged.patch`
- Unstaged tracked patch: `C:\Users\Admin\Projects\quantengine-baseline-logs\policy-lifecycle-20261122-014814-267-unstaged.patch`
- Untracked-file SHA-256 inventory: `C:\Users\Admin\Projects\quantengine-baseline-logs\policy-lifecycle-20261122-014814-267-untracked.txt`

No reset, clean, stash, checkout, commit, or push was used.

## Runtime-policy lifecycle: verified call path

```mermaid
flowchart TD
    A[Repo anchored risk_policy_overrides.json] --> B[TradingPolicyManager._load]
    D[Compiled TradingPolicy defaults] --> C[TradingPolicy.validate]
    B --> E[Normalize instrument keys and load policies]
    E --> C
    C --> F[Global policy and exact instrument overrides in manager]
    G[Authenticated API or in-process setter] --> H[Construct and validate new TradingPolicy]
    H --> I[Replace manager object reference under RLock]
    I --> J[_persist to temporary JSON then replace file]
    F --> K[trading_policy(symbol) per-call lookup]
    K --> L[RiskEngine / DecisionEngine / cost / paper / broker / accounting]
    M[run_frozen_oos sets QUANTENGINE_FROZEN_OOS around backtester.run] --> N[Frozen RR branches use FROZEN_ERA_MIN_RR]
    O[Phase 17-19, Phase 25-26 builders] --> P[Persist selected strategy, dataset, cost and config provenance]
    L --> P
```

### 1. Configuration source and input

- `core/risk/trading_policy.py:27-47` defines compiled defaults, hard bounds, supported trailing methods, and `_POLICY_PATH`, anchored at the repository root in `data/runtime/risk_policy_overrides.json`.
- Import constructs `_manager = TradingPolicyManager()` at `:246`; `TradingPolicyManager.__init__` initializes validated defaults then calls `_load()` at `:95-108`.
- The current policy file is JSON; there is no schema/version field required by `_load()`.
- Runtime environment settings are a separate source: `config/settings.py` loads `.env` and constructs `settings` from environment values. `config/risk_settings.py` supplies module constants. Neither source is included in a TradingPolicy snapshot.

### 2. Parsing, normalization, defaults, and validation

- `_load()` parses JSON at `trading_policy.py:122-126`. Missing file returns without error and leaves compiled defaults active (`:122-124`). Invalid JSON or downstream exceptions are wrapped as `ValueError("invalid persisted trading policy: ...")` (`:155-156`).
- `_key()` at `:110-120` converts the symbol to text, strips, uppercases, then removes whitespace, slash, underscore, and hyphen. Venue prefixes and quote assets remain significant by design. No Unicode normalization or allowed-character grammar is enforced.
- Missing `global` and `instruments` sections default to `{}` (`:138-139`). Missing individual fields are materialized by `TradingPolicy` dataclass defaults (`:50-59`). This is defaulting, not evidence that the setting was explicitly supplied.
- Legacy persisted `min_rr` is converted to float and raised to `MIN_RR_FLOOR` in memory (`:127-136`). The file is not rewritten during load; `tests/test_trading_policy.py` and `tests/test_phase158_snapshot_neutrality.py` protect that behavior and the historical LF bytes.
- The loader silently skips any instrument key that normalizes to empty (`:142-145`). A duplicate normalized key raises (`:146-150`). `raw.get()` ignores unknown top-level fields. Unknown fields inside a policy object fail when passed to `TradingPolicy(**normalized)`; null sections fail during conversion/iteration and are wrapped as invalid persisted policy.
- Numeric validation uses `float()` for finite/range checks (`TradingPolicy.validate`, `:61-92`) but generally does not require a numeric type first. Numeric strings can be accepted. `bool` is rejected for the two explicit boolean fields, but as a numeric subtype it can pass some positive trailing activation/distance and non-negative step checks. Direct setters retain accepted numeric strings in the dataclass; `_load()` only explicitly converts `min_rr`. `trailing_method` is checked through stripped uppercase text but the normalized string is not stored, so accepted case/space variants remain in state and snapshots.
- `set_global()` and `set_instrument()` construct a new dataclass from the supplied mapping and validate it (`:217-229`). Direct partial calls materialize omitted fields from class defaults, replacing any prior values for those omitted fields. The HTTP API takes a different path: `risk_policy_set()` merges provided fields into `manager.get()` before calling the setter (`core/monitoring/api_server.py:689-725`). This creates two partial-update semantics.
- `_persist()` omits default `trailing_method` and `trailing_step_r` fields to preserve Phase131 policy-file bytes (`:158-189`). Thus persisted missing values and explicit default values converge after load. This is intentional compatibility behavior, but the raw JSON is not a full representation of effective values.

### 3. Snapshot, identity view, and persistence

- `snapshot()` (`trading_policy.py:200-215`) holds the manager lock while constructing a new mapping with global state, instrument state, bounds, display spellings, and `production_ready: false`. It returns dictionary/list copies containing policy scalars; changing that returned container does not replace manager state.
- Instrument snapshot keys use `_display_keys`, not `_key` canonical keys (`:203-207`). Display aliases may differ while lookup semantics are equivalent.
- Because `_load()` discards empty normalized keys and ignores unknown top-level fields, `snapshot()` cannot reveal those source errors afterward. A canonicalizer hashing only `snapshot()` could issue an identity for partial/ambiguous input.
- `_persist()` writes to a temporary file and replaces the configured file. Setters update `_global`/`_overrides` before calling `_persist()` under the lock (`:217-243`). If persistence raises after in-memory replacement, no rollback is shown: effective in-memory state may differ from the last durable file.
- `policy_override()` validates, swaps the manager pointer, yields without holding the manager lock, then restores the previous object (`:257-292`). It is intentionally temporary and not persisted. It can affect process-global consumers while active.

### 4. Policy access and mutation during a run

Consumers found by source search:

| Consumer | Runtime use |
| --- | --- |
| `core/backtesting/accounting.py:risk_reward_allowed` | Looks up current policy by symbol for fixed-target min/max R:R (`:186-209`). |
| `core/risk/risk_engine.py:RiskEngine.analyze` | Reads policy, then separately calls `risk_reward_allowed`; uses trailing settings to build the order (`:469-511`). Frozen OOS has a separate branch (`:429-467`). |
| `core/setup/decision_engine.py` | Uses a policy object for trailing enablement and separately invokes `risk_reward_allowed` (`:209-219`); frozen branch bypasses product policy. |
| `core/risk/costs.py` | Calls the RR gate, and on refusal obtains policy bounds in a separate lookup (`:379-385`). |
| `core/paper_trading/paper_trading_engine.py` | Reads policy for trailing promotion and later calls RR gate, which reads manager again (`:425-448`). |
| `core/live/broker_engine.py` | Reads policy for opposite-signal exits and route checks; route RR gate separately looks up policy (`:569-572`, `:706-715`). Presence of this path does not authorize live execution. |
| `core/backtesting/trade_simulator.py`, `core/backtesting/trailing_stop.py`, `core/backtesting/trade.py` | Consume order/trade trailing fields downstream; they generally use parameters copied into the order/trade rather than query the manager directly. |
| `core/monitoring/api_server.py` | Authenticated HTTP handlers expose snapshots and mutate/reset manager policy (`:686-735`). Mutations require paper-capable state; the HTTP handler applies bearer authentication. |

`TradingPolicy` is declared `frozen=True, slots=True`, and its declared fields are scalars. A `get()` returns a reference to the manager's current immutable object; it does not make a new dataclass copy. A setter replaces the manager's pointer with a newly constructed object. A consumer retaining the old object continues to see that old value, while a subsequent getter sees the replacement. The lock serializes each lookup, snapshot, or replacement, not a whole pipeline/run.

This matters at actual call sites: RiskEngine first stores `policy = trading_policy(symbol)` and then invokes `risk_reward_allowed()`, which independently fetches the current policy. Paper fill similarly reads policy and later invokes a fresh lookup through the RR gate. A concurrent setter can therefore make different checks in one order path observe different policy objects. Across runs, the API can change process-global policy while the engine remains active. No run-level policy snapshot is passed to all these consumers, no generation/version is attached to decisions, and no policy transition log is bound into research output. **There is no reliable freeze boundary today.**

### 5. Execution mode is a separate authority

`core/execution/live_safety_gate.py:161-207` resolves mode. Conflicting PAPER and LIVE flags raise; a valid explicit `EXECUTION_MODE` override takes precedence; otherwise a single mode flag or ANALYZE is selected. `ExecutionMode.from_settings()` reads `ALLOW_LIVE`, `LIVE_EXECUTE`, `PAPER_MODE`, `LIVE_MODE`, and `EXECUTION_MODE` at `:547-586`. The safety decision separately checks live arming and credential availability (`:319-390`). The credential values themselves are inputs to a boolean check and must never be recorded or hashed.

These mode/gate results are not fields of `TradingPolicy`. Additional independent behavior settings include `config.risk_settings.RISK_PER_TRADE`, `STARTING_BALANCE`, `ENTRY_MODE`, `ACTIVE_ENTRY_MODES`, `MAX_WAIT_BARS`, `ENTRY_DELAY_BARS`, and exit-mode constants; `config.settings` includes venue environment, symbol selection, timeframe, universe, and provider thresholds. A narrow TradingPolicy state identity cannot attest to the resolved execution mode, live-gate decision, or complete run configuration.

### 6. Frozen historical OOS execution path

`core/research/oos_validation/execution.py:run_frozen_oos` sets `QUANTENGINE_FROZEN_OOS=1` around `backtester.run()` and restores the prior environment in `finally`. `RiskEngine.analyze` (`core/risk/risk_engine.py:429-467`), `DecisionEngine.analyze` (`core/setup/decision_engine.py:199-205`), and Backtester (`backtesting/backtester.py:626, 923-933`) branch on `frozen_runtime_requested()` and use `FROZEN_ERA_MIN_RR` rather than the current TradingPolicy RR authority. This establishes a frozen RR behavior path for the covered execution sections; it does not freeze all other settings or a run-wide configuration.

The frozen executor still constructs the normal pipeline/backtester/simulator. Position sizing reads `config.risk_settings.RISK_PER_TRADE` (`core/risk/position_sizer.py:206, 401`), and starting balance is sourced from risk settings in backtester/runtime constructors. Entry modes, order delay/expiry, economics and dataset semantics remain separate inputs. Historical artifacts do not collectively prove all those inputs for every original run. Therefore “frozen OOS” is evidence for an explicit frozen semantic branch and recorded protocol, not proof that the current runtime policy or all current config values equal the historical environment.

## Historical OOS and identity evidence matrix

No artifact below was rebuilt or recalculated in this audit. “Not recorded” means it was not found in the inspected artifact, not that it was necessarily absent from every original operator environment.

| Record | Strategy / semantics evidence | Runtime config and bounds | Data, costs, execution, software provenance | What can be concluded |
| --- | --- | --- | --- | --- |
| Phase 17 feasibility (`research/results/phase17_oos_feasibility.json`) | Legacy nine-file hash `c52e648c…`, listed file set, baseline commit `6ae3aa7`. | No TradingPolicy snapshot/digest or full resolved runtime settings found. `live: NO-GO`, production readiness false. | BTCUSDT perpetual, 1m; dataset hash `247d8f11…`; 11,461 rows; explicit-zero commission/slippage; funding unavailable; venue fee observations marked tier-unverified. | The artifact records selected strategy, data, and economics facts. It does not establish historical TradingPolicy defaults or a current-policy-equivalent run. |
| Phase 18 OOS (`research/results/phase18_oos_validation.json`) | Same legacy strategy hash `c52e648c…`, nine-file list, baseline commit `6eb35d8`; six independent period outputs and global continuous run. Later Phase 22 provenance claims frozen-era reproduction. | No runtime-policy digest or effective TradingPolicy snapshot found. `live: NO-GO`, production readiness false. | Same dataset hash `247d8f11…`; BTCUSDT perpetual 1m; 11,461 rows. Structural economics are explicit zero cost; separate fee/slippage scenarios are labeled assumed; funding unavailable. | Historical output and protocol facts are preserved. The record does not prove the current manager's defaults or that current product policy governed the run. |
| Phase 19 extension (`research/results/phase19_oos_data_extension.json`) | Legacy hash `c52e648c…`, nine-file list, baseline commit `031de0d`; records Phase18 reference. | No runtime-policy snapshot/digest or complete execution settings found. | Semantic identity is BTCUSDT/DELTA/perpetual/1m/Tier A-DIRECT. It records prior-span hash `247d8f11…`, extension/prior cache paths, coverage and quality, but no extension-content digest was found in the inspected top-level provenance. Funding unavailable; zero fills. | The prior dataset is hash-bound; extension content and complete run configuration remain insufficiently bound for a complete context identity. |
| Phase 22 identity baseline (`reports/PHASE22_STRATEGY_IDENTITY_BASELINE.json`) | Records Phase14 pin and registered frozen core/runtime/legacy hashes, plus provenance. | Explicitly characterizes product runtime policy separately from frozen research semantics; no TradingPolicy state hash. | Provenance says Phase14 pinned bytes are unrecoverable, but HEAD code and worktree under frozen isolation reproduce six period funnels. | It supports the frozen-behavioral reproduction claim recorded there, not byte-identical historical source reconstruction or current TradingPolicy equivalence. |
| Phase 25 frozen OOS validation (`research/results/phase25_frozen_oos_validation.json`) | Calls Phase18 a certified protocol and retains Phase18 legacy hash `c52e648c…`; marks frozen strategy. | No TradingPolicy digest/snapshot. | Records six cold-start periods plus global run; zero-cost base and assumed 2.5 bps/side fees, 1 bp/side slippage scenarios; funding treatment explicitly unavailable where noted. | Cost sensitivity is attached to frozen Phase18 evidence; it does not identify current product policy or create a new historical policy state. |
| Phase 26 lifecycle diagnostic (`reports/PHASE26_ORDER_LIFECYCLE.json`) | References recorded Phase18 hash/commit and includes Phase22 current core/runtime/legacy digests. | Includes a limited `config_snapshot`: entry modes, delays/wait bars, starting balance, risk per trade, frozen-era RR and frozen env name. It does not include TradingPolicy state. | Includes dataset file SHA `986fdae1…`, dataset identity `247d8f11…`, Phase18 reference, protocol and detailed trace. | Stronger diagnostic replay provenance for that artifact only. Do not treat its config snapshot as the settings of the original Phase18 run. |
| Phase 206 release record (`reports/PHASE206_RELEASE_GATES.json`) | Separates Phase22 registered baseline from Phase206 observed-unregistered identity (`f79aa68f…` core etc.). | `approved_for_research: false`; no TradingPolicy state identity. | Historical Git ancestry, data provenance, archive reproduction and historical bytes are blocked in its recorded gates. | Identity observation is not a registration or OOS run identity. Preserve its blocked/unregistered status. |
| Phase 208 release record (`reports/PHASE208_RELEASE_GATES.json`) | Frozen strategy identity is recorded as `BLOCKED_HASH_MISMATCH`. | No TradingPolicy snapshot/digest. | Status is HOLD; live disabled; production costs not certified; release archive/ancestry blockers and a failing full-suite observation are recorded. | Gate status is operational/release evidence, not strategy or policy identity. It must remain separately visible. |

The Phase 18/Phase 19 artifacts and Phase 22 report contain provenance limitations: the migration snapshot lacks original Git ancestry/objects and historical release archives, and the Phase 14 pinned byte state cannot be recovered from the preserved repository. The artifacts do not justify assigning current `TradingPolicy` defaults, current runtime settings, or current execution mode to old runs. Historical semantics can be stated only to the extent directly recorded or specifically reproduced under the frozen branch; incomplete run context remains incomplete.

## Four identity concepts: available evidence and fail-closed conditions

| Concept | Required source data | Available now | Missing / ambiguous | Safe deterministic identity now? |
| --- | --- | --- | --- | --- |
| A. Strategy identity | Versioned strategy definition and behaviorally material parameters; source revision/tree state; explicit registration state. | Existing source-set digests, Phase14/22 historical pins, Phase206 unregistered observation; source audit explains current worktree drift. | Full clean source revision and parameter context for each run; Phase14 original bytes; current identity registration/recertification. | Existing defined source digest can be computed, but must retain its existing semantics/status. It cannot safely certify historical or current research as registered. |
| B. Narrow TradingPolicy state identity | Complete validated effective global/override state, canonical instrument keys, explicit bounds/defaults, source schema and a run-stable snapshot/version. | Current manager defaults, loaded file, in-memory state and `snapshot()` are inspectable in a process. | Raw ignored/unknown config, strict type semantics, policy mutation history/version, and run-wide freeze. Snapshot can be partial relative to source input. | **No** from current snapshot. Return no identity on malformed/unrepresented input or absent run freeze. |
| C. Execution-gate attestation | Resolved mode, safe gate outcome, required booleans, relevant venue environment identity, and a non-secret credential-availability outcome if needed. | Current code resolves modes and mints safety decisions; reports often state `LIVE: NO-GO`/disabled. | No attestation bound to historical OOS artifacts or run records; current environment may be mutable and credentials are intentionally not disclosed. | Can attest a current gate evaluation as a separate event if inputs/output are captured safely. It is not a strategy or policy digest and cannot reconstruct a historical gate. |
| D. Full research-context identity | Strategy identity; applicable policy state; code revision/tree; dataset bytes/identity; instrument metadata; costs/slippage/funding; execution/fill assumptions; research parameters; software and schema versions. | Partial context in Phase17/18/19/25/26 and preregistration records. | No universal run schema; historical bytes/commits missing; many artifacts lack effective settings, policy state, software versions, full data hashes, or change history. | **No** for legacy records from available evidence alone. A future run can receive one only when every required component is present and immutable; otherwise no complete digest. |

Unsupported or ambiguous input that must yield no identity includes: silently dropped empty/unknown policy data; normalized-key collisions; unsupported Unicode/symbol form; null where a field's schema does not permit it; unknown fields/schema version; booleans in numeric fields; nonfinite, overflowed, or unsupported numeric representations; unsupported enum/options; contradictory authority sources; mutable policy during a run without version binding; dirty/untracked code not included in source identity; unavailable dataset/cost/fill/software provenance; and frozen/product-policy applicability not explicitly resolved.

## Recommendations and implementation prerequisites, in dependency order

1. **Preserve present semantics.** Leave all historical strategy pins and artifacts unchanged. Keep Phase206 observed identity unregistered and `approved_for_research: false`. Do not equate current `TradingPolicy` with historical frozen OOS policy.
2. **Define the scope.** Decide whether the proposed identity names only the `TradingPolicy` object or a wider effective runtime configuration. Keep execution mode/gate attestation separate and never hash credentials.
3. **Resolve raw input before canonicalization.** A no-digest path must detect empty normalized keys and unknown fields before `_load()` discards/ignores them. Define versioned persisted-policy input semantics or expose an explicit “source ambiguous” status without hashing a partial snapshot.
4. **Specify types and normalization.** Define exact accepted numeric types, precision/decimal canonicalization, signed zero, bool rejection, method normalization, symbol alphabet/Unicode handling, alias equivalence, and null/missing/unknown behavior. Preserve existing defaults/migration only with explicit compatibility tests.
5. **Establish an atomic run boundary.** Prefer one immutable policy snapshot/version passed to every consumer for the run; alternatively, record every policy generation and bind each decision to that generation. A digest sampled once while the manager remains mutable is not sufficient.
6. **Make mutation state auditable.** Define outcomes when persistence fails after memory replacement, concurrent API updates race, and temporary `policy_override()` is active. Ensure run records identify effective memory state, not merely the last JSON bytes.
7. **Define a research-context record.** Bind clean code/tree identity, strategy, applicable policy, safe execution-gate result, dataset and instrument identities, cost/fill assumptions, research configuration, software and schema versions. Distinguish deterministic context digest from unique run event ID. Frozen OOS must declare product policy not applicable and bind frozen semantics.
8. **Implement only after design approval.** Add adversarial tests and compatibility readers in a separately reviewed change. No new digest should affect gates or registration until a baseline is explicitly approved. New identity does not establish profitability or authorize live trading.

## Verification and changed paths

This milestone was documentation-only. No tests, artifact builders, research calculations, or OOS recomputations were run. No application/test code, historical pin, report, dataset, credentials, thresholds, or execution controls changed.

After creating this audit, the canonical manifest writer updated `BUILD_MANIFEST.sha256`; strict verification passed with 2,725 entries and 0 problems. `git diff --check` passed. HEAD remains `501014b59ce2d325846eb751ea2d407a42f5a49f` on `codex/production-hardening-next`. Only the new audit document and required manifest update changed in this milestone.

**Final decision:** **IDENTITY SCHEMA NOT APPROVED.** PAPER / RESEARCH ONLY; LIVE NO-GO.
