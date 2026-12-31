# Phase 1B — Strategy Status Transitions

`UNREGISTERED` is represented by absence from the registry, not a persisted definition. There is no `LIVE_ENABLED` status.

| Current | Allowed next status | Required conditions |
|---|---|---|
| absent / UNREGISTERED | CONFIGURATION_REQUIRED | Explicit valid definition registration; no automatic activation |
| CONFIGURATION_REQUIRED | REGISTERED | Explicit selected per-strategy policy must already be saved |
| CONFIGURATION_REQUIRED | BLOCKED, DISABLED, RESEARCH_ONLY | Explicit authenticated transition |
| REGISTERED | CONFIGURATION_REQUIRED, BLOCKED, DISABLED, RESEARCH_ONLY | Explicit authenticated transition |
| REGISTERED | PAPER_READY | Explicit policy override exists and validates; current metadata version must match |
| PAPER_READY | CONFIGURATION_REQUIRED, BLOCKED, DISABLED, RESEARCH_ONLY | Explicit authenticated transition; metadata/scope updates and target reset also remove readiness |
| BLOCKED | CONFIGURATION_REQUIRED, REGISTERED, DISABLED, RESEARCH_ONLY | Explicit authenticated transition; REGISTERED still requires explicit target |
| DISABLED | CONFIGURATION_REQUIRED, REGISTERED, RESEARCH_ONLY | Explicit authenticated transition; REGISTERED still requires explicit target |
| RESEARCH_ONLY | CONFIGURATION_REQUIRED, REGISTERED, BLOCKED, DISABLED | Explicit authenticated transition; registered/PAPER-ready paths require explicit target |

Every accepted transition increments metadata version, appends an immutable definition snapshot, and adds a hash-chained audit event. Every transition requires the caller's current metadata version. Illegal or stale transitions are rejected. Registration itself cannot request `PAPER_READY`.

`PAPER_READY` is a local policy status only; it is not live authorization. The status checks verify registry metadata and explicit policy presence, not full production readiness, broker safety, or profitability. The implementation never sets the built-in strategy to this status.
