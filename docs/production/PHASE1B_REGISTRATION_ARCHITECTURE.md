# Phase 1B — Registration Architecture

## Authority

`TradingPolicyManager` remains the only registry and selected-policy persistence authority. `StrategyRegistryService` validates registration, metadata-version, scope and migration requests before delegating persistence to that manager. The authenticated API is a transport layer; it does not contain duplicate registry state. The dashboard is a client and is not trusted for validation.

The policy file remains the existing `data/runtime/risk_policy_overrides.json`. Schema 4 adds immutable definition-version records. Its atomic temporary-file replacement is a local file update, not a multi-process transaction or crash-durability guarantee. The Phase 1B implementation does not write the saved operator policy during development or testing.

## Registration

An explicit registration request requires a canonical `strat_<32 lowercase hex>` ID, name, semantic definition version, nonempty canonical symbol and timeframe scopes, and may include a bounded description, type and repository-relative implementation reference. Registration creates `CONFIGURATION_REQUIRED`; it cannot set `PAPER_READY` or a live-enabled status. Exact duplicate registration returns `ALREADY_REGISTERED`; a different payload under an existing ID returns a conflict. No R:R target is selected by registration.

An explicit target is saved separately through `/risk-policy` with the expected policy version. Status must then move through the documented transitions; PAPER capture requires `PAPER_READY`. The target is per strategy and remains derived from initial risk by the existing 0.5:N contract.

## API

All data and mutation routes use the existing bearer authorization and localhost server boundary. Mutations additionally call the existing PAPER-capability guard. No route submits, changes, cancels, or retries an order. The server has one bearer token and no authenticated principal identity; audit `actor_id` therefore records the local API actor label, not a verified human identity.

## Built-in migration

The preview reads the stable built-in ID, current registered metadata, runtime policy hash, configured/runtime scope, and trade ownership evidence when available. If scope or trade inventory cannot be established, `registration_safe` is false. Preview does not persist. A separate explicit registration requires an operator-supplied semantic version and the exact previewed scope, creates only `CONFIGURATION_REQUIRED`, and does not choose a target.

## Boundaries

No strategy is activated by this implementation. The saved legacy policy is not migrated by code execution. Shared portfolio persistence, live behavior and frozen research evidence are out of scope.
