"""Regression tests for research OHLCV quality measurements."""
import pytest

from core.research.acquisition.quality import audit_quality


def _row(timestamp, *, open_=100.0, high=101.0, low=99.0,
         close=100.5, volume=1.0):
    return {
        "time": timestamp,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
    }


def test_monotonic_reports_original_input_order_not_sorted_order():
    report = audit_quality([_row(120), _row(60), _row(180)], step=60)
    assert report["integrity"]["monotonic"] is False


def test_duplicate_rows_do_not_inflate_interval_coverage():
    rows = [_row(0), _row(60), _row(120), _row(60)]
    report = audit_quality(rows, step=60)
    assert report["coverage"]["received"] == 4
    assert report["coverage"]["actual_intervals"] == 3
    assert report["coverage"]["coverage_pct"] == 1.0


def test_fractional_step_jump_is_reported_without_inventing_missing_count():
    report = audit_quality([_row(0), _row(60), _row(150)], step=60)
    assert report["integrity"]["irregular_intervals"] == 1
    assert report["integrity"]["missing_intervals"] == 0
    assert report["continuity"]["gap_count"] == 0
    assert report["coverage"]["coverage_pct"] <= 1.0


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf"), True])
def test_non_finite_and_boolean_ohlcv_values_are_malformed(value):
    report = audit_quality([_row(0, close=value)], step=60)
    assert report["integrity"]["malformed_rows"] == 1


def test_negative_volume_is_explicitly_invalid():
    report = audit_quality([_row(0, volume=-1.0)], step=60)
    assert report["integrity"]["invalid_volume"] == 1
    assert report["integrity"]["malformed_rows"] == 1


@pytest.mark.parametrize("step", [0, -1, float("nan"), float("inf"), True])
def test_invalid_expected_interval_is_rejected(step):
    with pytest.raises(ValueError, match="step must be finite and positive"):
        audit_quality([_row(0)], step=step)
