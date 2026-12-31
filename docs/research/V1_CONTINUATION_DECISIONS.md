# V1 Continuation Decisions (2026-12-30, under user full authority)

The user granted full authority to continue development as asked in all
prior prompts. Defaults below were chosen as the most conservative
options and remain reversible by the owner. Standing constraints from
earlier prompts are preserved where they conflict with a broader reading
of authority (no credential revocation/rotation; cloud postponed;
PAPER/RESEARCH ONLY).

| Decision | Default adopted | Rationale |
|---|---|---|
| Strategy-hash pin | **Option A — retain historical pin** `c52e648c…b48df201d5a2a1b254d04f7f3d5a6`; no re-registration | Re-registration is an evidence act, not housekeeping; the five change-detector tests stay red by contract until a dedicated recertification review. |
| `oos_topup` designation | Stands **RESEARCH_ELIGIBLE + CONTAMINATED_FOR_OOS** (`SEEN_EXTENSION`) | Matches measured overlap with G3/G4 windows; no OOS claim may use it. |
| Export signing | Remains **unconfigured** (no key material created); SHA-256 checksum always | Symmetric HMAC only when the owner configures `QE_EXPORT_SIGNING_KEY`; never claimed as asymmetric signing. |
| Deployment | **Local canonical**; cloud postponed per mandate | No accounts, no cutover without separate owner authorization. |
| Credentials | No revocation/rotation, no values printed | Standing instruction; saved names `QE_OP_USER`/`QE_OP_PASS` via private prompt only. |
| Owner instance | Left running untouched (verified up: 2 processes, dashboard 200 at continuation start) | ACCUM-E2E-2 continues accruing the preregistered untouched window. |

## Development in this continuation

- Canonical service: optional `direction` (`BULLISH_ONLY`/`BEARISH_ONLY`)
  on `pipeline_variant` — absent by default, so existing normalization
  output, fingerprints and scheduler dedup are unchanged. Filtered
  candidates are recorded as `DIRECTION_FILTER` rejections.
  (`core/monitoring/research_backtest_service.py`,
  `tests/test_direction_variant_v1.py` — 5 passed.)
- `ENTRY_PRECISION_PREREGISTRATION.md` frozen; experiment currently
  BLOCKED_BY_INSUFFICIENT_UNTOUCHED_HISTORY (BTC 1,684 / 5,000 bars).
