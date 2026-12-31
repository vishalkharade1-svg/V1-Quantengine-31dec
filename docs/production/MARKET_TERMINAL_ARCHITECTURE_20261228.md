# Market Terminal architecture and implementation plan

## Baseline

The working branch is `codex/production-hardening-next` at
`501014b59ce2d325846eb751ea2d407a42f5a49f`. The worktree already
contains extensive modifications and untracked files. Preserve them. No
repository cleanup or commits are part of this increment.

The application uses a Python HTTP workstation API and a single HTML,
CSS and JavaScript dashboard. Market Intelligence is rendered by
`renderMarket` in `core/monitoring/dashboard.html`. The selected
subscription transport supplies configured symbols and runtime health.
The Delta public REST transport uses `DeltaHistory.candle_rows` and
routes admitted closed bars into the existing PAPER runtime. The processed
history read model and existing chart endpoints remain available. The
existing technical series module supplies causal calculations over closed
bars and restarts warm-up at gaps.

## Data flow

Configured Delta public REST history -> bounded history requests ->
validated, timestamped provider candles -> read-only terminal dataset ->
dashboard chart and indicators. The existing active transport remains
responsible for ingestion and PAPER admission. Historical reads never
route candles into execution. Runtime feed health is reported separately
from historical availability. This increment does not activate a new
socket or change strategy, risk, or execution settings.

## Plan

1. Define a validated, versioned candle read contract with explicit
   provenance and deterministic merging and gap reporting.
2. Add bounded provider-history pagination using the selected transport's
   existing history client and configured instrument list.
3. Expose runtime health and refresh historical read data without creating
   another ingestion subscription.
4. Reuse the causal technical series calculations behind a versioned
   indicator registry, with deterministic references and tests.
5. Integrate a responsive chart and selection, pagination, and health
   controls in Market Intelligence. Preserve existing dashboard views.
6. Exercise focused tests and public provider reads, observe runtime
   behavior where available, and document the research handoff.

## Constraints

Provider history can be empty or incomplete. Closed bars use UTC start
timestamps and are eligible for indicators only after their interval
ends. Missing buckets remain missing. The provider's historical endpoint
does not prove a live subscription. The existing PAPER pipeline and all
execution controls remain unchanged.
