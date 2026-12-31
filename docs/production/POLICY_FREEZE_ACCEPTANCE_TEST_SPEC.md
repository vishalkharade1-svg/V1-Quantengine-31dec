# Policy Freeze Acceptance-Test Specification

**Status:** proposed tests only; not implemented or executed. Runtime-policy identity is **NOT APPROVED**. Policy-freeze implementation is **NOT AUTHORIZED** by the current milestone. PAPER / RESEARCH ONLY; LIVE NO-GO.

## Purpose and evidence boundary

This specification translates the coverage gaps in `POLICY_FREEZE_TEST_GAP_ASSESSMENT.md` and required invariants in `POLICY_FREEZE_ARCHITECTURE_DECISION.md` into reviewable acceptance cases. It does not select an identity schema or define policy-update semantics for pending orders/open positions. Those product decisions are prerequisites. Every case below is a proposal, not existing evidence.

Existing coverage such as `tests/test_trading_policy.py`, `tests/test_paper_trading.py`, and `tests/test_stage4_paper_certification.py` must remain unchanged in expected security behavior. No case should be “passed” by relaxing assertions, skipping cases, or retroactively assigning current policy to historical records.

## Preconditions before test implementation

1. Approve the supported policy input contract, normalization rules, versioning model, and unknown-field/schema behavior.
2. Decide whether bounded research captures one context and rejects changes, and define its start/end boundary.
3. Decide update semantics for pending PAPER intents and open PAPER positions; specify whether updates are queued, preserve old context, or require explicit amendment/cancellation.
4. Define durable persistence ordering and recovery behavior when the context or its reference is missing/corrupt.
5. Identify all policy-sensitive consumers and require explicit context passing in context-required paths. A global manager lookup must not silently supply a missing run/order context.
6. Define how old records are represented as legacy/incomplete without current-default inference.

If any precondition is unresolved, tests must assert the approved fail-closed/unavailable behavior rather than inventing one.

## Test case matrix

| ID | Scope and adversarial setup | Required assertion | Evidence artifact |
|---|---|---|---|
| PF-01 | Context capture from valid complete policy source, including materialized defaults | Captured context is immutable and contains the complete supported effective input; repeat capture under same canonical inputs is deterministic only if deterministic identity is separately approved. | Serialized context plus consumed values. |
| PF-02 | Missing file/default source, explicit null, unknown field, unsupported schema, malformed field, unsupported numeric/type, conflicting source | Unsupported or ambiguous material input yields no usable context; no partial digest or current-default substitution. Preserve only documented defaults. | Error/unavailable result and absence of decision/fill/report claim. |
| PF-03 | Unknown or duplicate normalized instrument keys, aliases, case/Unicode/whitespace variants | Follow the approved exact-key contract; collisions reject rather than silently choose one. | Input corpus and normalized result/rejection. |
| PF-04 | Manager policy replaced after bounded-run context creation and between each distinct policy consumer | All later consumers in that run use the captured context or the run aborts before policy-dependent output. | Barrier-controlled trace of consumer context references. |
| PF-05 | Two concurrent policy updates with overlapping partial fields and controlled interleaving | Both are serialized against the intended generation or one receives an explicit conflict; no silent lost update. | Final state, update outcomes, and generation/reference history. |
| PF-06 | Persistence failure after attempted update | Memory and durable state follow the explicitly approved transaction rule; no unreported split-brain state. | Injected I/O failure, in-memory view, on-disk bytes, surfaced outcome. |
| PF-07 | Candidate/risk/fill sequence with replacement between policy lookup sites | A single decision cannot combine values from distinct contexts. Missing/mismatched context prevents fill. | Decision/intent/fill record references and race schedule. |
| PF-08 | Policy change while a PAPER order is pending | Behavior follows approved pending-order semantics; retries cannot silently pick a different context. | Original, retry, cancel/amend events and context references. |
| PF-09 | Policy change while a PAPER position is open | Exit management follows explicit approved semantics; no silent reinterpretation of stored position terms. | Open-position state, update event, subsequent management and close records. |
| PF-10 | Restart after each relevant lifecycle transition; delete/corrupt/stale the stored context reference | Recover exact persisted context, or surface unavailable and apply the approved fail-closed lifecycle rule. Never reconstruct from current defaults. | Before/after durable state and recovery decision. |
| PF-11 | Report combines records with absent, conflicting, or mixed context references | Report states incomplete/mixed provenance; it must not claim one effective policy context. | Report serialization and validation result. |
| PF-12 | Context serialization receives credential/token-shaped extra data | Context schema excludes secret material; unsupported extra data is rejected or excluded under an explicitly approved allowlist rule. No secret bytes in output/logs. | Redacted schema/output inspection. |
| PF-13 | Historical OOS artifacts and strategy pins are present during new context work | Historical bytes/pins remain unchanged and are labeled using only their recorded evidence; no current policy backfill. | Before/after hashes and explicit legacy provenance status. |
| PF-14 | PAPER path partial fill, only if product contract adds partial fills | Every fill slice/residual and recovery event retains the defined context or explicit amendment history. Otherwise the test is out of scope and no partial-fill support is implied. | Fill lifecycle trace across update/restart. |
| PF-15 | Full canonical suite and focused suites on each explicitly supported platform | Exact test collection and pass/fail/skip counts are reported for commands that completed; no security test skipped to obtain a green result. | Raw command output, environment, commit/tree reference. |

## Required assertions common to applicable cases

- Context references identify the value actually consumed by the policy-sensitive operation, not a later re-read of manager state.
- No consumer falls back silently to a process-global current policy when a context is required.
- An unsupported state yields no complete identity/provenance claim.
- Secret material is not serialized or emitted in logs.
- Historical artifacts, strategy pins, OOS thresholds, and execution controls remain unchanged.
- Failure handling is explicit and deterministic; recovery never upgrades missing evidence into a complete claim.

## Test organization recommendation

After the preconditions are approved, begin with isolated source validation and deterministic concurrency tests, then bounded-run propagation, then PAPER lifecycle propagation and restart. Test report linkage after producer references are established. Run full canonical verification only after focused cases pass and on each platform actually named by the approved compatibility contract.

Prefer injected managers/contexts and deterministic synchronization barriers over timing-based sleeps. Avoid tests that mutate the process-global manager without restoring it in `finally`/fixture teardown. Persistence fault injection must target temporary test directories and must not touch repository policy files or historical artifacts.

## Not covered or decided here

This specification does not approve a runtime-policy identity schema, choose digest fields, define pending/open update semantics, assert a Windows implementation, or establish safety for live trading. It contains no production implementation and no executed test evidence.

## Change and verification record

Documentation-only addition. No tests were added or run; no application code, policies, risk bounds, execution controls, credentials, historical pins, or research outputs were changed. The manifest is refreshed through the canonical script to include this document. No commit or push was made.
