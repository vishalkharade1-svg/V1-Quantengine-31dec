# Runtime Policy Identity Design Review

**Review date:** 2026-11-22  
**Repository:** `vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**Expected, starting, and ending HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Design status:** **NOT APPROVED**  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Scope and preservation

This review inspected the proposed `docs/production/RUNTIME_POLICY_IDENTITY_PROPOSAL.md`, the strategy identity module, runtime risk-policy manager and callers, runtime/environment and risk settings, the Phase 206 observation, Phase 22 baseline, Phase 18/26 research provenance, and related identity references. This is design-only: no source, test, policy schema, historical digest, or research artifact was changed or regenerated.

At review start, the branch was `codex/production-hardening-next` at `501014b59ce2d325846eb751ea2d407a42f5a49f`. The existing worktree had 61 tracked changed files (1,608 insertions, 477 deletions) and 40 untracked files. The strict manifest had 2,723 entries and passed with 0 problems. All work was preserved. A status snapshot, tracked patch, and SHA-256 inventory of untracked files are recorded outside the repository:

- `C:\Users\Admin\Projects\quantengine-baseline-logs\runtime-policy-design-review-20261122-013427-status.txt`
- `C:\Users\Admin\Projects\quantengine-baseline-logs\runtime-policy-design-review-20261122-013427-tracked.patch`
- `C:\Users\Admin\Projects\quantengine-baseline-logs\runtime-policy-design-review-20261122-013427-untracked.txt`

No reset, clean, checkout, commit, or push was used.

## Current identity architecture

### Strategy identity generation

`core/research/strategy_identity.py` defines three source-byte identities: a six-file strategy core, a three-file runtime infrastructure set, and the historical legacy nine-file composite. Each file is hashed after CRLF-to-LF normalization; the ordered per-file lowercase SHA-256 hex digests are concatenated and hashed again. This is source identity, not a canonical serialization of effective Python configuration or runtime objects.

The strategy-core set includes `decision_engine.py`, `risk_engine.py`, and `config/risk_settings.py`; the runtime-infrastructure set includes accounting, backtester, and paper trading. Consequently, the current names describe fixed historical source sets. They must not be redefined or silently expanded to include a new runtime-policy digest.

The Phase 14 pin (`c52e648c…`) is historical. The Phase 22 record contains the registered core/runtime/legacy digests. Phase 206 separately records `f79aa68f…` core, `656c376a…` runtime, and `ab888553…` legacy as `OBSERVED_UNREGISTERED`, with `approved_for_research: false`. The current worktree computes core `2fab896a…`, runtime `9bea86c9…`, and legacy `63c712f9…`; the existing root-cause audit attributes the difference to documented worktree risk-floor source edits. No one of these meanings replaces another.

### Runtime policy and configuration

`core/risk/trading_policy.py` is the effective RR/trailing/auto-exit policy authority. At module initialization, a singleton manager loads `data/runtime/risk_policy_overrides.json` or uses compiled `TradingPolicy` defaults. It holds global state plus exact-instrument overrides. `trading_policy(symbol)` resolves an override or global default. Setters update memory and persist; a process-local `policy_override()` changes memory temporarily.

Instrument lookup uses uppercase text with whitespace, `/`, `_`, and `-` removed. Other content, including venue prefixes and quote assets, remains significant. The policy has eight fields: min/max RR, trailing enabled/activation/distance/method/step, and auto-exit-on-opposite-signal. Bounds include a 6.0 minimum floor, max RR 20.0, supported trailing methods, and non-negative trailing step. Existing persisted values below the floor are raised in memory without rewriting the historical file.

Policy values affect risk admission, post-cost validation, setup decisions, paper fills, broker routing/auto-exit, and backtest trailing mechanics. `core/monitoring/api_server.py` exposes authenticated policy read/write/reset endpoints, with paper-capability checks on mutations. Tests confirm alias lookup, duplicate normalized persisted-key rejection, persistence, and legacy migration behavior.

The policy snapshot is not a trustworthy canonical input as currently implemented. It emits display spellings for instrument keys and an informational `production_ready: false` field. The loader also drops empty normalized instrument keys and ignores unknown top-level fields, while the snapshot cannot reveal that discarded input. There is no schema version in the policy JSON. Unknown policy fields fail through dataclass construction, but this is not a complete strict schema boundary.

### Other behaviorally material runtime settings

The proposed policy state contains only `TradingPolicy` values and bounds. Other settings can change runtime behavior: `config/risk_settings.py` includes starting balance, risk per trade, entry mode(s), wait and delay bars, exit-mode constants, and PAPER/LIVE defaults; `config/settings.py` reads environment configuration for PAPER/LIVE/ANALYZE selection, LIVE arming flags, venue environment, symbols, timeframe, universe selection, and selection thresholds. `core/execution/live_safety_gate.py` resolves and enforces execution-mode gates. Credential values, tokens, and secret paths must never enter a digest.

`risk_settings.TRADING_MIN_RISK_REWARD` has no direct runtime consumer in the current source search. Frozen OOS uses `FROZEN_ERA_MIN_RR` and `QUANTENGINE_FROZEN_OOS` from the research identity module; these are distinct from live/paper runtime policy. A claim called “runtime policy identity” must therefore be explicitly bounded to the `TradingPolicy` authority or expanded into a separately named execution-configuration identity. It cannot stand for all runtime behavior with the current proposed fields.

### Execution-mode and run-configuration envelope

`core/execution/live_safety_gate.py` resolves `PAPER_MODE`, `LIVE_MODE`, and `EXECUTION_MODE`: conflicting PAPER and LIVE flags fail; an explicit valid override takes precedence; otherwise PAPER, LIVE, or ANALYZE is selected. Its safety decision separately evaluates `ALLOW_LIVE`, `LIVE_EXECUTE`, and credential availability. `config/settings.py` supplies these plus venue environment, configured symbols, timeframe, universe mode, and universe thresholds. `config/risk_settings.py` supplies risk-per-trade, starting balance, entry modes, order wait/delay bars, and exit-mode constants. These are not fields in `TradingPolicy`, yet several change order creation, sizing, selection, or fills.

Do not widen the TradingPolicy state hash until it ambiguously absorbs these unrelated sources. Instead, a future research-context record should bind a normalized execution/run-configuration envelope captured from the same effective settings used by the run. Depending on protocol, that envelope should include the resolved mode and safety-gate verdict; safe arming booleans or a minimized verdict; venue environment identity without credentials; effective instrument/universe selection and timeframe; active risk sizing and order timing settings; and applicable fill, fee, slippage, and funding assumptions. Record the exact effective inputs, not only raw environment spellings. Never serialize or hash API keys, secrets, bearer tokens, or private paths. Credential presence may be represented only as a non-secret gate outcome where required for audit, and must not imply authorization.

An implementation boundary should therefore have distinct namespaces such as `runtime_policy_state`, `execution_gate_attestation`, `research_context`, and a separate event `run_record_id`. The execution-gate attestation is operational evidence; the deterministic research context digest references the relevant safe envelope and applicable policy state. Strategy identity remains independent. This separation preserves a narrow policy identity while accurately recording other behaviorally material inputs.
### Readiness and operational metadata

`TradingPolicyManager.snapshot()` includes `production_ready: false`; no in-repository read of that snapshot field was found. It appears informational in this API response and can be excluded from a *policy semantics* digest if retained as separate returned metadata. This finding does not justify excluding release/admission state from the run record: Phase 206 records strategy identity blocked, historical provenance blocked, live disabled, and research approval false. Those facts govern whether evidence may be admitted or operational claims made, so they must remain explicit, separately versioned gate metadata.

### Research-run provenance and persisted references

There is no single universal research-run identity covering all listed reproducibility inputs. Existing artifacts are partial examples. Phase 18 stores a baseline commit and legacy strategy hash. Phase 26 stores dataset path, file SHA-256 and dataset identity, recorded baseline commit/hash, current strategy identity components, and a snapshot of selected frozen/research settings. The preregistration identity in `core/research/readiness/preregistration.py` hashes hypotheses, dataset identity, boundaries, thresholds, constraints, and frozen execution semantics, but is a preregistration identity rather than a complete execution-run identity.

The new design should not retrofit missing fields into these records or imply that the current historical reports have a runtime-policy identity. In particular, frozen OOS execution explicitly sets frozen semantics while `run_frozen_oos()` executes. Such a run should identify its frozen gate and execution semantics and mark product runtime policy as not applicable, rather than hashing the current mutable policy and implying it governed the replay.

## Three identities and their relationship

| Identity | What it represents | What it must not claim |
| --- | --- | --- |
| Strategy identity | Strategy definition plus behaviorally material strategy parameters/configuration, under a versioned contract. Preserve current Phase 14/22/206 source-set semantics as historical records. | Runtime operator policy, readiness, dataset, or execution environment by implication. |
| Runtime policy identity | A bounded, validated effective policy state and its active policy bounds, with materialized defaults and an explicit policy schema/version. An optional policy-implementation fingerprint identifies relevant policy code separately. | Strategy alpha, research validity, full program behavior, production readiness, or a particular run. |
| Research-run context identity | The complete reproducibility context: strategy identity, applicable runtime policy identity or explicit not-applicable reason, code revision/tree state, data identity, instrument/product metadata, economics/cost/slippage/funding assumptions, fill/execution semantics, research configuration, and relevant software/schema versions. | A unique event ID or proof that a trading edge exists. |

The research-run context should reference the strategy and runtime-policy identities as separate fields and include each identity schema and registration/observation status. It should also reference the dataset and execution-assumption identities. Do not construct one digest by folding runtime policy into strategy identity. Avoid circular references: child identities are computed independently; the run-context digest references their digests and the other run inputs.

Keep a random or sequential `run_record_id` separate from deterministic `research_context_sha256`: repeated runs with the same context can have equal context hashes but distinct event records. A run performed from a dirty worktree cannot be identified by `HEAD` alone. Require a clean immutable checkout or include a verifiable source-tree/diff identity, including untracked behaviorally relevant files. A governed package manifest is not automatically a complete source-tree identity.

## Proposed payload assessment

The proposed `quantengine.runtime-policy-state.v1` example is a useful sketch, but it is **NOT APPROVED** as a safe effective-policy identity contract. It materializes defaults and carries policy fields and bounds, which is directionally sound. The following blockers prevent treating its current input (`TradingPolicyManager.snapshot()`) as complete or unambiguous:

1. **Potentially partial state:** loading currently skips keys that normalize to empty and ignores unknown top-level keys. The resulting snapshot has already lost the evidence. A digest over that snapshot could incorrectly certify a partial input.
2. **Mid-run mutation:** setters and temporary overrides can change process-global state. Individual manager calls lock, but no run-level immutable snapshot or policy generation is bound across the consumer path. A policy change between setup, risk, fill, or route checks can make one run observe multiple states. A start-of-run digest alone cannot prove the policy used throughout.
3. **Boundary too narrow:** RR/trailing policy is only one part of runtime configuration. The proposed name is acceptable only if explicitly documented as the TradingPolicy object, not as all runtime constraints or execution mode.
4. **No canonical numeric rule:** JSON float spellings, integer versus float representations, signed zero, Decimal conversion, and float precision are unspecified. Current validation coerces with `float()` and accepts numeric strings; booleans pass some positive/non-negative trailing numeric checks. The digest must not inherit this ambiguity.
5. **No Unicode/key-domain contract:** current key normalization uppercases and strips a limited separator set but has no Unicode normalization or accepted character grammar. Empty normalized keys are silently discarded during load. A new identity must define aliases and reject invalid/colliding keys before state is lost.
6. **No strict schema envelope:** policy persistence has no schema tag. Unknown identity versions, missing/null distinctions, and unknown fields require explicit rules and fail-closed behavior.
7. **Default/version semantics:** materialized values should make equivalent effective state equal across omitted versus explicit defaults. A software default or rule change with equal resulting state should change the implementation/code revision identity, not necessarily the state identity. The research-run context must bind both code and state.
8. **Bounds and activation:** serialize active enforcement bounds and all configured fields. Do not omit a currently disabled trailing value unless it is proven behaviorally unreachable for the complete run. Unsupported policy options or future bound extensions must fail closed until the state schema is versioned.
9. **Operational metadata:** the manager's `production_ready` bit is not currently read by in-repo policy logic and may be excluded from policy semantics, but release readiness, mode selection, and approval must remain separate in the run/gate envelope. Exclusion from the policy hash is not exclusion from the audit record.
10. **Conflicting sources:** defaults, persisted overrides, in-memory overrides, settings, and frozen OOS semantics have different precedence and scope. The identity producer must state exactly which source is authoritative for each run and snapshot the resolved state that consumers actually read.

### Adversarial cases

| Input or condition | Current/proposed concern | Required design disposition |
| --- | --- | --- |
| Missing field vs explicit null | Missing policy fields materialize dataclass defaults; explicit null generally fails conversion/construction. Missing top-level sections default, while null sections fail. | Canonical payload contains fully materialized defaults; reject null where not explicitly allowed. Never equate null with default silently. |
| Unknown field | Unknown `TradingPolicy` fields fail, but unknown top-level persisted keys are ignored. | Strict allowlist at every schema level; unknown fields produce no digest. |
| Unsupported schema version | Persisted policy has no schema version; proposed identity schema is new. | Reject unknown/missing identity schema version; introduce versioned policy input before claiming complete provenance. |
| Boolean vs integer | `bool` subclasses `int`; current policy validation also `float()`-coerces numeric fields. Some boolean trailing numeric values can pass. | Explicitly reject bool for all numeric fields and bounds. Type-tag or normalize valid integer/float values under an exact contract. |
| Integer vs fractional bounds | Bounds are currently floats; integer and equal-valued float should represent the same numeric constraint. | Define range, units, precision, and equivalence. Reject fractional values only where a field is semantically integral; do not infer. |
| Decimal normalization | JSON numbers and Python floats can have different textual forms; binary floats can round. | Define decimal parsing/normalization, exponent handling, signed-zero handling, precision/scale and overflow. No lossy unreviewed coercion. |
| NaN/infinity | Current `validate()` rejects non-finite values after float conversion. JSON parser behavior can vary for nonstandard constants. | Reject non-finite/nonstandard constants before hashing; no digest. |
| Negative values | Existing field checks reject negatives for some values, but semantics vary by field. | Apply field-specific constraints and reject unsupported negatives; retain 0 only where allowed. |
| Empty/duplicate instrument keys | Empty normalized keys are skipped on load; duplicate normalized keys fail; setter aliases update same entry. | Reject empty raw/canonical keys before loader loss; reject any collision after documented normalization. |
| Unicode normalization | Current code uppercases but does not NFC/NFKC normalize or define an alphabet. | Define supported symbol grammar, preferably venue-supported ASCII plus explicit prefix syntax; reject unsupported Unicode until semantics are reviewed. |
| Case and aliases | Case and selected separators normalize; prefixes/quote assets remain significant. | Reuse a versioned lookup-normalization contract; alias-equivalent states hash equally, distinct instruments remain distinct. |
| Conflicting sources | Compiled defaults, JSON, memory overrides, global/instrument resolution, env runtime settings, and frozen replay differ. | Capture exact source/precedence and effective values; detect contradictory/unknown authority instead of choosing silently. |
| Default changes | Code can change a default while the state remains semantically equal after materialization. | Separate state schema from code revision; run context binds both. Version schema when interpretation changes. |
| Unordered collections/mutable values | Snapshot builds dicts/lists; display keys and insertion order are not semantic; runtime state is mutable over time. | Sort canonical maps/lists, reject duplicate normalized keys, deep-copy under lock, freeze/bind one snapshot or record policy transitions. |
| Inactive vs active bounds | A disabled trailing policy may still be configured; policy can be toggled during execution. | Include complete configured policy and all active bounds; bind active mode and effective snapshot per run. |
| Unsupported option | Trailing method is currently a closed one-value vocabulary; future methods change execution. | Reject unsupported methods and bounds; bump schema/implementation identity when semantics change. |

## Compatibility and migration

- Preserve Phase 14, Phase 22, Phase 206, Phase 18, and all other historical identifiers and artifacts byte-for-byte. Do not recalculate or relabel them.
- Add any future runtime-policy identity under its own namespace and schema, initially `OBSERVED_UNREGISTERED`. Do not make it a child field of `strategy_core` or replace the Phase 206 observation.
- Add a new research-run context schema that references strategy and runtime policy separately. Existing artifacts remain legacy records without retroactive inferred fields; consumers must treat missing new identities as `LEGACY_CONTEXT_INCOMPLETE`, not backfill a current digest.
- For frozen OOS protocols, record `runtime_policy_applicability: NOT_APPLICABLE_FROZEN_SEMANTICS` plus the exact frozen semantics/code identity. Do not compare those runs against current product policy.
- For non-frozen future runs, record the resolved runtime policy state and source/code revision. If a run cannot prove a stable policy snapshot across its lifetime, classify its policy identity as unavailable and do not issue a complete reproducibility-context digest.
- Keep current identity consumers compatible with old keys and schemas. Add explicit adapters/readers for the new version; unknown versions and malformed fields fail closed. No automatic migration of historical JSON or research outputs.

## Recommended implementation sequence

1. Approve a narrow naming boundary: `TradingPolicy` effective-state identity, optional policy-code fingerprint, execution-mode/gate attestation, and separate research-run context digest.
2. Resolve raw policy-source loss and schema/version handling. Decide whether to reject malformed persisted JSON at load time in a separately reviewed behavior change or expose a strict no-digest result without altering existing runtime behavior.
3. Define accepted types, numeric precision, Unicode/symbol grammar, aliases, defaults, bounds, null/missing behavior, and unsupported-option rules. Preserve the current lookup and legacy-migration semantics unless separately approved.
4. Define run consistency: freeze one immutable policy snapshot for the whole run or version/record every policy mutation and bind decisions to that version. A snapshot of current state alone is insufficient.
5. Define the research-context schema and exact data/code/execution provenance inputs. Separate event IDs from deterministic context hashes; forbid incomplete/dirty context from being represented as complete.
6. Produce adversarial conformance tests for all tabled cases, source-precedence conflicts, policy mutation races, frozen-mode applicability, and independence among the three identities.
7. Implement isolated canonicalizers/readers only after design approval. No production gate should depend on a new digest until implementation and migration are separately reviewed.
8. Verify unchanged historical pins/artifacts, strict manifest, focused policy/identity/research provenance tests, and full suite where feasible. Any new registration requires an explicit baseline approval and research governance review; it does not imply live readiness or trading-edge validation.

## Approval criteria

Design approval requires all of the following:

- The three identities have separate schemas, scopes, statuses, and non-circular references.
- The runtime-policy scope either stays explicitly limited to `TradingPolicy` or separately accounts for all runtime settings that affect the claimed behavior.
- No malformed raw configuration can be silently omitted before hashing.
- Numeric, key, alias, default, version, bounds, and unknown-field behavior is deterministic and adversarially specified.
- A run cannot be labeled with one effective policy digest if its policy can change during the run without version binding.
- Readiness and execution mode are retained as separate gate/operational evidence even when excluded from policy semantics.
- Frozen historical OOS semantics are not attributed to current product policy.
- Historical pins/artifacts remain unchanged, and missing provenance is reported as incomplete rather than fabricated.

## Review conclusion

The proposed payload is **NOT APPROVED**. It is a useful sketch for one child identity, but the current manager snapshot can represent partial state, current policy validation has ambiguous type coercion, the state schema has no source version, and policy can change while a run is active. The payload also cannot represent all runtime settings or a complete research context.

Recommendation: retain existing strategy identities unchanged and unregistered observations as recorded; proceed only with separate versioned strategy, narrowly scoped TradingPolicy, and research-run context identities after resolving the blockers above. For any run without an immutable/version-bound effective policy snapshot, continue to report runtime-policy identity as unavailable. PAPER / RESEARCH ONLY; LIVE NO-GO.

## Verification

- Environment: Windows; Python 3.12.10; pytest 9.0.3 (recorded in the prior root-cause audit; this review did not execute pytest).
- `python scripts/generate_manifest.py --verify --strict`: starting manifest, 2,723 entries, `MANIFEST_PASS (0 problems)`.
- `git diff --check`: passed before the documentation change.
- No tests, artifact builders, or research calculations were run.
- No source code, tests, schema implementation, historical pin, serialized artifact, risk threshold, execution control, or credential configuration changed.
