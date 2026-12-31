# Phase 1B — Built-in Migration Report

## Identity and legacy evidence

The built-in stable ID remains `strat_00000000000000000000000000000001` (`INSTITUTIONAL_PIPELINE_STRATEGY_ID`). The existing saved policy contains only legacy global `min_rr`/`max_rr` bounds and no explicit selected strategy target. Those bounds are not converted. Runtime policy bytes are not changed by this implementation.

## Preview and registration

`GET /strategy-registry/builtin-preview` is read-only. It reports the existing definition, policy availability and legacy policy SHA-256, current/configured symbol/timeframe scope, and trade ownership evidence when the running runtime exposes it. If runtime scope or trade inventory is unavailable, registration is not marked safe.

`POST /strategy-registry/builtin-register` is separate and requires the exact stable ID and previewed scope plus an operator-supplied semantic version. It registers only as `CONFIGURATION_REQUIRED`. It neither writes an R:R target nor makes PAPER capture available. Duplicate registration is rejected safely; it never overwrites an existing definition.

## Current status

No built-in preview registration or target save was performed during implementation. The built-in remains unregistered in the current legacy policy store and unavailable for active strategy policy capture. A future operator must review a read-only preview, provide correct metadata/version/scope, explicitly register, explicitly save a target, and separately complete the allowed non-live status transitions. If trade ownership evidence cannot be read, migration remains blocked.
