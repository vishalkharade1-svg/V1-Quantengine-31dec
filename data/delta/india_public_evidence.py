"""Region-specific public candle evidence checks for Delta India.

This verifier never changes the Global evidence requirement. A passing bundle
describes one observed public session for one symbol, and does not establish
account region, future continuity, or runtime readiness.
"""
from collections import Counter

from core.common.timestamp import normalize_timestamp_or_none
from data.delta.verified_candle_subscription import is_observed_subscription_snapshot
from scripts.verify_delta_global_evidence import (
    EvidenceCheck, EvidenceVerdict, verify_capture_integrity,
)

INDIA_PUBLIC_SOCKET = "wss://public-socket.india.delta.exchange"


def _has_symbol_rollover(candles):
    """Require repeated updates and a forward minute boundary for this symbol."""
    starts = [normalize_timestamp_or_none(frame.get("cst")) for frame in candles]
    starts = [start for start in starts if start is not None and start % 60 == 0]
    counts = Counter(starts)
    return (any(count >= 2 for count in counts.values())
            and any(current - previous == 60
                    for previous, current in zip(starts, starts[1:])))


def verify_india_public_session(bundle, *, symbol, resolution="1m"):
    if not isinstance(bundle, dict):
        bundle = {}
    checks = list(verify_capture_integrity(bundle, required_symbols=(symbol,)))
    checks.extend((
        EvidenceCheck("india_endpoint", bundle.get("endpoint") == INDIA_PUBLIC_SOCKET,
                      "requires the Delta India public socket"),
        EvidenceCheck("capture_complete", bundle.get("capture_complete") is True,
                      "capture must finish before its frame limit"),
        EvidenceCheck("supported_resolution", resolution == "1m",
                      "this evidence verifier covers one-minute candles"),
    ))
    records = bundle.get("frames") if isinstance(bundle.get("frames"), list) else []
    frames = [r["frame"] for r in records if isinstance(r, dict)
              and isinstance(r.get("frame"), dict)]
    acknowledgements = [f for f in frames if is_observed_subscription_snapshot(
        f, symbols=[symbol], resolution=resolution)]
    trade_ack = any(
        isinstance(channel, dict) and channel.get("name") == "trades"
        and channel.get("symbols") == [symbol]
        for frame in acknowledgements
        for channel in (frame.get("channels") or [])
    )
    trades = [f for f in frames if f.get("type") == "trades" and f.get("sy") == symbol]
    candles = [f for f in frames if f.get("type") == "candlestick_1m" and f.get("sy") == symbol]
    checks.extend((
        EvidenceCheck("candle_subscription_ack", bool(acknowledgements),
                      f"{len(acknowledgements)} matching candle acknowledgement(s)"),
        EvidenceCheck("trade_subscription_ack", trade_ack,
                      "requires a matching public trades subscription acknowledgement"),
        EvidenceCheck("public_trades", bool(trades), f"{len(trades)} matching trade frame(s)"),
        EvidenceCheck("public_candles", len(candles) >= 2,
                      f"{len(candles)} matching candle frame(s)"),
        EvidenceCheck("candle_rollover", resolution == "1m" and _has_symbol_rollover(candles),
                      "requires repeated updates and consecutive candle starts"),
    ))
    return EvidenceVerdict(
        passed=all(check.passed for check in checks), checks=tuple(checks),
        limitations=("Evidence covers the captured session and symbol only.",
                     "Runtime freshness, continuity and dispatch checks still apply.",
                     "A public capture does not establish the account's region."),
    )
