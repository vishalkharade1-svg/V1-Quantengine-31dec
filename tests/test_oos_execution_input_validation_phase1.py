"""Fail-closed validation at the direct frozen-OOS execution boundary."""
import pytest

from core.research.oos_validation.execution import run_frozen_oos


def _rows():
    return [
        {"time": 1_700_000_000, "open": 100.0, "high": 101.0,
         "low": 99.0, "close": 100.5, "volume": 1.0},
        {"time": 1_700_000_060, "open": 100.5, "high": 102.0,
         "low": 100.0, "close": 101.5, "volume": 2.0},
    ]


@pytest.mark.parametrize(
    "mutate,reason",
    [
        (lambda rows: rows.reverse(), "strictly ascending"),
        (lambda rows: rows.__setitem__(1, dict(rows[0])), "strictly ascending"),
        (lambda rows: rows[0].update(time=True), "invalid timestamp"),
        (lambda rows: rows[0].update(close=float("nan")), "invalid close"),
        (lambda rows: rows[0].update(open=float("inf")), "invalid open"),
        (lambda rows: rows[0].update(volume=-1.0), "negative volume"),
        (lambda rows: rows[0].update(high=99.0), "impossible OHLC geometry"),
        (lambda rows: rows[0].pop("volume"), "invalid volume"),
    ],
)
def test_malformed_or_nonchronological_rows_fail_before_execution(mutate, reason):
    rows = _rows()
    mutate(rows)
    with pytest.raises(ValueError, match=reason):
        run_frozen_oos(rows)


@pytest.mark.parametrize(
    "kwargs,reason",
    [
        ({"symbol": "  "}, "symbol"),
        ({"order_trace": {}}, "order_trace"),
    ],
)
def test_execution_options_are_validated_before_backtest(kwargs, reason):
    with pytest.raises(ValueError, match=reason):
        run_frozen_oos(_rows(), **kwargs)
