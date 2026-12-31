# Expiry-Squeeze Session-Boundary Decision Record

**Status:** DECISION RECORDED — OPTION 2 SELECTED UNDER USER-DELEGATED IMPLEMENTATION AUTHORITY  
**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO

## Decision recorded — 2026-12-24

Select **Option 2: carry prior-session observations**, with this versioned, fail-closed policy:

- Preserve the exact 101 completed four-minute bars. The selected window is the latest 101 bars available by the decision timestamp; no shorter warm-up is allowed.
- Carry completed bars across exchange sessions only when every bar has an explicit source-provided `market_session_id`. The implementation does not infer session identity from dates or weekends.
- Permit a maximum seven-calendar-day span from the oldest selected bar close to the newest selected bar close. A wider span fails closed.
- Within one session, bar close timestamps must advance exactly 240 seconds. Any missing, duplicate, or out-of-order same-session bar fails closed.
- A session transition may contain a closure gap. Session IDs must occur in chronological blocks and may not reappear after another session.
- Incomplete bars and bars after the decision timestamp are rejected. No interpolation, synthetic bars, or partial current bar is allowed.
- Holidays and weekends are treated as exchange-session transitions only when the source provides different authoritative session IDs; the seven-day maximum age still applies.

This policy preserves the bar count and makes the overnight context explicit; it does not establish that the prior-session volume distribution is statistically comparable. The versioned checker is `SENSEX_4M_CROSS_SESSION_101_COMPLETED_V1` in `core/research/expiry_squeeze/session_policy.py`. It validates history only and does not compute a signal or certify market provenance. Real replay remains blocked until a source supplies authenticated bars and trustworthy session IDs.

The [BSE Equity Segment Master Circular](https://www.bseindia.com/markets/MarketInfo/DownloadAttach.aspx?attachedId=8a7fec3a-95bc-4bd2-82de-76e2a84e2915&id=20250429-51) lists continuous T+1 trading as 09:15–15:30 IST, 375 minutes, which is shorter than the required 404-minute history span. This confirms the need for an explicit cross-session rule; it is not evidence of options-feed access.

The research rule requires 30 completed four-minute bars for compression and a 20-bar volume comparison against the preceding 100 bars: 101 completed bars total, or 404 minutes. A single continuous BSE T+1 session is 375 minutes, so one session cannot supply the full history window.

## Alternatives considered (not selected)

| Option | Causal interpretation | Data/session requirements | Missing-data behavior | Compatibility and tests |
|---|---|---|---|---|
| 1. Require one continuous 404-minute window | Every observation is within one continuous history window available by decision time. The cited 375-minute session alone cannot satisfy it. | Reliable timestamps and a rule for whether exchange closures break continuity. If same-session only is required, the current single session is insufficient. | Reject candidate/window when fewer than 101 completed bars or an expected interval is missing. No partial-bar substitution. | Preserves the bar formula but may make same-session decisions unavailable. Test exact 101-bar boundary, missing interval, incomplete last bar and session closure. |
| 2. Carry prior-session observations | Can be causal if prior bars were already observed, but count continuity is not elapsed-time continuity. | Versioned exchange calendar; explicit overnight, weekend, holiday, halt, staleness, session reset and cross-session comparability semantics; retain session IDs and source timestamps. | Reject or label unavailable when carry rules, calendar, freshness or any required observation is unknown. No synthetic history. | Keeps 101 observations but changes feature context. Test day boundary, weekend/holiday, overnight gap, missing prior bar, stale history and replay equivalence. |
| 3. Approve and version a new research rule | Causal only if revised formula uses inputs available at decision time. | New owner-approved definition, exact formula/version, data window, warm-up and session semantics. | Fail closed on incomplete required inputs; no fallback to prior formula or synthetic bars. | Changes strategy definition and identity. Preserve old pins/results, create new version only after approval; test formulas, boundary cases and future-mutation invariance. |

The session-boundary choice is now recorded. Genuine SENSEX strategy evaluation remains blocked by the absent provider, source entitlement/provenance, session-tagged bars, and complete feature/fill pipeline. Existing fixture tests establish mechanics only; no genuine session or historical option-chain, premium, volume, or fill observation is inferred. ₹8.90 and the 71400 PE remain research anchors, not verified entry facts.

See [SENSEX causal replay readiness](../research/SENSEX_CAUSAL_REPLAY_READINESS.md#session-boundary-decision-gate) and [Phase 208 recorder specification](../research/PHASE208_EXPIRY_SQUEE_RECORDER.md).
