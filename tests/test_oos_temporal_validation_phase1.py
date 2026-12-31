"""OOS freshness and chronological split fail-closed tests."""
import pytest

from core.research.oos_validation.periods import split_bars, validate_freshness


BOUNDARY = 10_000


def _rows(stamps):
    return [{"time": stamp, "open": 100.0} for stamp in stamps]


def test_freshness_valid_requires_after_boundary_order_and_uniqueness():
    report = validate_freshness(_rows([BOUNDARY + 1, BOUNDARY + 2]), BOUNDARY)
    assert report["strictly_after"] is True
    assert report["ordered"] is True
    assert report["unique"] is True
    assert report["valid"] is True


@pytest.mark.parametrize("stamps", [[BOUNDARY + 2, BOUNDARY + 1],
                                     [BOUNDARY + 1, BOUNDARY + 1]])
def test_freshness_rejects_unsorted_or_duplicate_rows(stamps):
    report = validate_freshness(_rows(stamps), BOUNDARY)
    assert report["strictly_after"] is True
    assert report["valid"] is False


def test_freshness_reports_malformed_timestamp_and_invalid_boundary():
    report = validate_freshness([{"time": True}], BOUNDARY)
    assert report["malformed_rows"] == 1
    assert report["valid"] is False
    with pytest.raises(ValueError, match="discovery_boundary"):
        validate_freshness(_rows([BOUNDARY + 1]), True)


@pytest.mark.parametrize("stamps", [[2, 1], [1, 1]])
def test_split_rejects_unsorted_or_duplicate_timestamps(stamps):
    with pytest.raises(ValueError, match="strictly ascending"):
        split_bars(_rows(stamps), n_periods=1)


@pytest.mark.parametrize("periods", [True, 1.5, 0, -1])
def test_split_requires_positive_integer_period_count(periods):
    with pytest.raises(ValueError, match="n_periods"):
        split_bars(_rows([1, 2]), n_periods=periods)


def test_split_keeps_adjacent_nonoverlapping_index_ranges():
    periods = split_bars(_rows([1, 2, 3, 4, 5]), n_periods=2)
    assert periods[0]["slice"][1] == periods[1]["slice"][0]
    assert periods[0]["end"] < periods[1]["start"]
