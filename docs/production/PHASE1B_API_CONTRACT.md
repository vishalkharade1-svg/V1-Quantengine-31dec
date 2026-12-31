# Phase 1B — API Contract

All routes require the existing bearer token. Registration, update, policy, status and built-in registration mutations also require the existing PAPER-capability check. Oversized request bodies are rejected at the existing API size limit.

| Method and path | Behavior |
|---|---|
| `GET /strategy-registry` | Current definitions, immutable definition-version records, current policy/audit snapshot; read only |
| `POST /strategy-registry/register` | Explicit new definition; initial status is `CONFIGURATION_REQUIRED` unless `RESEARCH_ONLY` is explicitly requested |
| `POST /strategy-registry/update` | New semantic definition version; requires `expected_metadata_version`; scope changes fail closed if open-trade evidence is unavailable or an open trade exists |
| `POST /strategy-registry/status` | Validated state transition; requires stable ID and `expected_metadata_version` |
| `GET /strategy-registry/builtin-preview` | Read-only built-in migration preview |
| `POST /strategy-registry/builtin-register` | Explicit built-in registration using the previewed identity and exact scope; never writes a target |
| `GET /strategy-registry/audit/export` | Canonical JSON audit export with registry ID and SHA-256 export digest |
| `GET /strategy-registry/audit/checkpoint` | Separate registry ID, event count and terminal hash checkpoint |
| `POST /strategy-registry/audit/verify` | Validates a retained export and optional separately retained checkpoint |
| `POST /risk-policy` | Saves explicit selected policy; requires `expected_policy_version` |
| `POST /risk-policy/reset` | Removes explicit target; requires `expected_policy_version`, returns the definition to configuration required when readiness depended on the target |

Registration body fields: `strategy_id`, `name`, `strategy_version` (SemVer), `symbols`, `timeframes`, optional `description`, `strategy_type`, `implementation_ref`, and optional non-active `status`. Unknown fields, invalid IDs, empty scope and unsupported status are rejected. `PAPER_READY` cannot be set at registration.

Update body includes `strategy_id`, `expected_metadata_version`, a new `strategy_version`, and one or more supported metadata fields. Reusing a definition version is rejected. Status changes use a separate endpoint.

Policy mutation body includes `strategy_id`, `expected_policy_version`, and `policy` fields. The R:R numerator must be exactly 0.5 and denominator a whole integer 1 through 20. Stale policy submissions fail closed. Errors are structured by the existing API wrapper; registry conflicts currently use the existing client-error response rather than a dedicated HTTP 409 status.

The current authentication system proves possession of a configured bearer token only. It does not provide role separation or a verified actor identity.
