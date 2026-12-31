"""Coverage of closed candle buckets within an inclusive timestamp window."""


def closed_history_coverage(stamps, start, end, bar_seconds):
    if bar_seconds <= 0 or end < start:
        raise ValueError("invalid candle coverage window")
    first_expected = ((start + bar_seconds - 1) // bar_seconds) * bar_seconds
    last_expected = ((end - bar_seconds) // bar_seconds) * bar_seconds
    expected = max(0, (last_expected - first_expected) // bar_seconds + 1)
    present = {stamp for stamp in stamps
               if first_expected <= stamp <= last_expected and stamp % bar_seconds == 0}
    return {"expected_closed_buckets": expected,
            "present_closed_buckets": len(present),
            "missing_closed_buckets": expected - len(present)}
