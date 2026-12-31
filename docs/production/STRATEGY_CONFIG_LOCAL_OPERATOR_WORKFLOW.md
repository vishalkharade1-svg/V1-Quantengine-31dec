# Local Strategy Configuration Workflow

**Status: PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE ESTABLISHED.**

This workflow exposes authenticated strategy configuration and a separate,
explicit PAPER new-entry authorization through the local workstation API. It
does not place an order or choose a target for the operator.

## Access requirements

- Run the local launcher in PAPER mode with the authenticated workstation
  application API enabled as described in
  [the laptop run guide](LOCAL_PAPER_LAPTOP_RUN_GUIDE.md).
- Sign in using a locally provisioned `PAPER_ADMIN` operator account. The
  server maps this account to the read-only `RESOLVER_ADMIN` view plus the
  narrowly scoped `strategies.configure` permission. `PAPER_RESOLVER` accounts
  cannot configure strategies.
- The application API remains bound to IPv4 loopback and checks the configured
  dashboard origin. It uses the existing operator session and audit store.

## Configure the existing built-in strategy

1. Open **Strategy Center** and review the server-provided built-in preview. It
   shows the stable strategy ID, runtime instrument/timeframe scope, current
   registration state, and whether open-trade evidence permits registration.
2. If it is not registered, enter a reviewed semantic definition version and
   explicitly confirm registration. The server registers it only as
   `CONFIGURATION_REQUIRED`. Registration does not select an R:R target.
3. After registration, choose one exact target from `0.5:1` through `0.5:20`,
   review the confirmation text, and select **Save selected target**. The
   target is persisted through `TradingPolicyManager` with a policy-version
   check and audit source tied to the authenticated operator.
4. Confirm the UI reports backend success and the current policy version. A
   rejected or stale save is displayed as a failure.

The existing built-in target is intentionally left blank until an operator
chooses one. The interface never preselects a target for that unresolved
legacy configuration. Policy save is blocked if trade ownership cannot be
enumerated or the strategy has an open trade.

## Activation boundary

After registration and target configuration, new entries remain disarmed.
The preview exposes **Enable new PAPER entries** only when the running PAPER
runtime, registered strategy, and explicit policy are available. The
authenticated action transitions the definition through `REGISTERED` to
`PAPER_READY` when needed, then arms a process-local gate for the wired strategy.
It does not dynamically select or instantiate a strategy implementation, and
it does not create an order. New intents still pass through the existing
market-data, strategy, risk, cost, simulator, lifecycle, and accounting gates.
The gate starts disarmed after process restart and must be armed again.

**Disable new PAPER entries** terminalizes pending entry intents as rejected.
Signal snapshots continue, and existing open trades continue normal stop/target
management; this control does not close or freeze a position. A configuration
save or arm response is not evidence of valid provider data, a fill, or a
trading edge.

The built-in registration preview must show complete scope and no conflicting
open-trade evidence. If that evidence is unavailable, stop; do not substitute
display symbols, infer a target from legacy bounds, or edit the policy file by
hand.

## API contract

- `GET /api/workstation/v1/strategies/configuration` — authenticated preview;
  requires `strategies.configure`.
- `POST /api/workstation/v1/strategies/builtin/register` — requires the
  operator-entered semantic version and `confirm: true`; registration is always
  `CONFIGURATION_REQUIRED`.
- `POST /api/workstation/v1/strategies/policy` — requires stable strategy ID,
  integer denominator 1–20, current expected policy version, and `confirm: true`.
  The strategy must still be `CONFIGURATION_REQUIRED`; the API does not accept
  a caller-selected status or activation field and cannot change the policy of
  a registered or PAPER_READY strategy through this surface.
- `POST /api/workstation/v1/strategies/evaluation` — requires
  `strategy_id`, `action` (`ARM_ENTRIES` or `DISARM_ENTRIES`), and
  `confirm: true`. Arming requires a registered strategy, an explicit valid
  override, matching active PAPER runtime scope, and no halted PAPER lifecycle.
  The in-process gate is not persisted and starts disarmed on restart.

The endpoints use the central strategy registry and active policy manager.
They do not use the disabled mutable Control API or remote gateway. The
workstation API still does not expose direct order creation, economic account
mutation, trade closure, lifecycle resolution, or dynamic strategy selection.
