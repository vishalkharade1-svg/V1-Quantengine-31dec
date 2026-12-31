"""Untouched-data classification and instrument admission (V3 follow-up).

Deterministic, evidence-based classifications for evaluation windows.
A window is NEVER untouched merely because it has a new ID: temporal
overlap with consumed windows, shared source observations (dataset
fingerprint), and the contaminated `oos_topup` source are all checked
explicitly. Precedence: CONTAMINATED_FOR_OOS > PREVIOUSLY_CONSUMED >
OVERLAPPING_EXISTING > INSUFFICIENT_HISTORY > QUALITY_REJECTED >
NEW_UNTOUCHED.
"""
from __future__ import annotations

# Prior research windows consumed by recorded experiments (symbol,
# timeframe, start_ts, end_ts_exclusive, dataset_sha256 or None).
CONSUMED_WINDOWS = (
    ("BTCUSDT", "1m", 1788601500, 1789289160, "986fdae1189f5695"),   # G3 phase17
    ("BTCUSDT", "1m", 1789289160, 1789856880, "42d62f3f4401f0da"),   # G4 WA
    ("BTCUSDT", "1m", 1789856880, 1790427420, "42d62f3f4401f0da"),   # G4 WB
    ("ETHUSDT", "1m", 1789289160, 1789856880, "46148effad740288"),   # G4 ETH WA
    ("ETHUSDT", "1m", 1789856880, 1790427420, "46148effad740288"),   # G4 ETH WB
    ("BTCUSDT", "1m", 1788601500, 1790427420, "42d62f3f4401f0da"),   # live discovery runs
    ("BTCUSDT", "1m", 1797334200, 1797939600, "d012fcb868c8d35e"),   # G5 BTC WA
    ("BTCUSDT", "1m", 1797939600, 1798543740, "d012fcb868c8d35e"),   # G5 BTC WB
    ("ETHUSDT", "1m", 1797432480, 1798001040, "65bcd1b9f1eb3bdd"),   # G5 ETH WA
    ("ETHUSDT", "1m", 1798001040, 1798543740, "65bcd1b9f1eb3bdd"),   # G5 ETH WB
    # HTF-dataset usage (consumed as HTF inputs, not just primaries):
    ("BTCUSDT", "5m", 1788601500, 1790427420, "b3821342b3f5c1b6"),   # G3+G4 genuine HTF
    ("BTCUSDT", "5m", 1788601500, 1790427420, "8683e659966b418c"),   # live run derived HTF
    ("BTCUSDT", "5m", 1797334200, 1798543740, "e72e0cf16bc7080c"),   # G5 genuine HTF
    ("ETHUSDT", "5m", 1789289160, 1790427420, "7bfd48744797937f"),   # G4 ETH HTF
    ("ETHUSDT", "5m", 1797432300, 1798543500, "03d871dc65dc6500"),   # G5 ETH HTF
    # Entry-precision preregistered experiment (2026-12-30): formerly
    # untouched pre-consumption public-history window, now consumed.
    ("BTCUSDT", "1m", 1787391900, 1788601500, "4663526903ccac1c"),   # entry-precision V1
)

CONTAMINATED_SOURCE_SHA256 = (
    "42d62f3f4401f0dabb1a4b7fdf5a1b2c6718931a129722b0a8cd14acd5d216ee",
)

MIN_UNTOUCHED_BARS = 200

# Instrument-admission thresholds (fixed before candidate measurement;
# changing them requires a governance amendment, not threshold tuning
# against outcomes).
ADMISSION_MIN_BARS = 5000
ADMISSION_MAX_MISSING_PCT = 10.0
ADMISSION_MAX_ZERO_VOLUME_PCT = 95.0


def _fp16(value):
    return str(value or "")[:16]


def classify_window(symbol, timeframe, start, end, *, bars=None,
                    dataset_sha256=None, consumed_windows=CONSUMED_WINDOWS):
    """Classify one proposed evaluation window. Deterministic."""
    reasons = []
    overlaps = []
    fp = _fp16(dataset_sha256)
    # Contamination first: the oos_topup source file itself.
    if dataset_sha256 and str(dataset_sha256).startswith(
            CONTAMINATED_SOURCE_SHA256[0][:16]):
        reasons.append(
            "source dataset is the SEEN_EXTENSION oos_topup file "
            "(CONTAMINATED_FOR_OOS; owner decision pending)")
        return {"classification": "CONTAMINATED_FOR_OOS", "reasons": reasons,
                "overlaps": overlaps}
    fully_consumed = False
    partial = False
    for (csym, ctf, cstart, cend, cfp) in consumed_windows:
        if csym != symbol or ctf != timeframe:
            continue
        shared_source = bool(fp and cfp and fp == cfp)
        overlap_s = max(0, min(end, cend) - max(start, cstart))
        if shared_source and overlap_s > 0:
            overlaps.append({"window": [cstart, cend], "overlap_seconds": overlap_s,
                             "shared_source": True})
            fully_consumed = True
        elif overlap_s > 0:
            overlaps.append({"window": [cstart, cend], "overlap_seconds": overlap_s,
                             "shared_source": False})
            if start >= cstart and end <= cend:
                fully_consumed = True
            else:
                partial = True
    if fully_consumed:
        reasons.append("window/source already consumed by prior recorded experiments")
        return {"classification": "PREVIOUSLY_CONSUMED", "reasons": reasons,
                "overlaps": overlaps}
    if partial:
        reasons.append("window partially overlaps previously consumed timestamps")
        return {"classification": "OVERLAPPING_EXISTING", "reasons": reasons,
                "overlaps": overlaps}
    if bars is not None and int(bars) < MIN_UNTOUCHED_BARS:
        reasons.append(f"only {int(bars)} bars (< {MIN_UNTOUCHED_BARS} minimum)")
        return {"classification": "INSUFFICIENT_HISTORY", "reasons": reasons,
                "overlaps": overlaps}
    return {"classification": "NEW_UNTOUCHED", "reasons": reasons, "overlaps": overlaps}


def measure_rows(rows, timeframe_seconds):
    """Integrity measurements over raw candle dicts (time-keyed).

    Rows are service-format dicts with time/open/high/low/close/volume.
    Invalid OHLC counts rows with non-finite values or high<max(open,close)
    or low>min(open,close) or high<low. Missing estimate uses the step grid.
    """
    import math

    seen = set()
    duplicates = 0
    invalid = 0
    zero_volume = 0
    stamps = []
    for row in rows or []:
        try:
            ts = int(row["time"])
        except Exception:
            invalid += 1
            continue
        if ts in seen:
            duplicates += 1
            continue
        seen.add(ts)
        stamps.append(ts)
        try:
            o, h, l, c = (float(row["open"]), float(row["high"]),
                          float(row["low"]), float(row["close"]))
            v = row.get("volume")
            if not all(math.isfinite(x) for x in (o, h, l, c)):
                raise ValueError
            if h < l or h < max(o, c) or l > min(o, c):
                raise ValueError
        except Exception:
            invalid += 1
            continue
        if v is None or float(v or 0) == 0.0:
            zero_volume += 1
    stamps.sort()
    missing = 0
    for a, b in zip(stamps, stamps[1:]):
        if b - a > timeframe_seconds:
            missing += (b - a) // timeframe_seconds - 1
    total = len(stamps)
    return {
        "rows": len(rows or []),
        "unique_timestamps": total,
        "duplicate_timestamps": duplicates,
        "invalid_ohlc": invalid,
        "zero_volume": zero_volume,
        "zero_volume_pct": round(100.0 * zero_volume / total, 2) if total else None,
        "estimated_missing": missing,
        "missing_pct": round(100.0 * missing / max(total + missing, 1), 2),
        "first_timestamp": stamps[0] if stamps else None,
        "last_timestamp": stamps[-1] if stamps else None,
    }


def evaluate_admission(measurements):
    """Evidence-based admission decision for one candidate instrument.

    Thresholds are the module constants above (fixed before candidate
    measurement). Missing measurements -> INSUFFICIENT_EVIDENCE reject.
    """
    m = measurements or {}
    reasons = []
    def fail(reason):
        reasons.append(reason)

    bars = m.get("unique_timestamps")
    if bars is None:
        fail("INSUFFICIENT_EVIDENCE: unique_timestamps not measured")
        return {"decision": "REJECTED", "reasons": reasons, "metrics": m}
    if bars < ADMISSION_MIN_BARS:
        fail(f"INSUFFICIENT_HISTORY: {bars} unique bars < {ADMISSION_MIN_BARS}")
    if m.get("duplicate_timestamps"):
        fail(f"DUPLICATE_TIMESTAMPS: {m['duplicate_timestamps']}")
    if m.get("invalid_ohlc"):
        fail(f"INVALID_OHLC: {m['invalid_ohlc']} rows")
    if m.get("missing_pct") is None:
        fail("INSUFFICIENT_EVIDENCE: missing_pct not measured")
    elif m["missing_pct"] > ADMISSION_MAX_MISSING_PCT:
        fail(f"EXCESSIVE_MISSING: {m['missing_pct']}% > {ADMISSION_MAX_MISSING_PCT}%")
    if m.get("zero_volume_pct") is None:
        fail("INSUFFICIENT_EVIDENCE: zero_volume_pct not measured")
    elif m["zero_volume_pct"] > ADMISSION_MAX_ZERO_VOLUME_PCT:
        fail(f"EXCESSIVE_ZERO_VOLUME: {m['zero_volume_pct']}% > "
             f"{ADMISSION_MAX_ZERO_VOLUME_PCT}% (volume-degenerate)")
    return {"decision": "REJECTED" if reasons else "ADMITTED",
            "reasons": reasons, "metrics": m}
