from threading import Event
from types import SimpleNamespace

from core.runtime.paper_position_monitor import PaperPositionMonitor


def test_monitor_polls_only_open_positions_and_stops():
    observed = Event()
    calls = []

    def poll():
        calls.append("open")
        observed.set()

    flat = SimpleNamespace(current_trade=None, has_open_position_for_quote=lambda: False,
                           poll_position_quote=lambda: calls.append("flat"))
    active = SimpleNamespace(current_trade=object(), has_open_position_for_quote=lambda: True,
                             poll_position_quote=poll)
    monitor = PaperPositionMonitor(lambda: [flat, active], interval_seconds=0.05, workers=1)
    monitor.start()
    try:
        assert observed.wait(3)
    finally:
        monitor.stop()
    assert calls and set(calls) == {"open"}
    assert not monitor.status()["running"]


def test_monitor_isolates_a_failed_runtime():
    observed = Event()

    def failed():
        raise RuntimeError("fixture failure")

    runtimes = [SimpleNamespace(current_trade=object(), has_open_position_for_quote=lambda: True,
                                poll_position_quote=failed),
                SimpleNamespace(current_trade=object(), has_open_position_for_quote=lambda: True,
                                poll_position_quote=observed.set)]
    monitor = PaperPositionMonitor(lambda: runtimes, interval_seconds=0.05, workers=2)
    monitor.start()
    try:
        assert observed.wait(3)
    finally:
        monitor.stop()
    assert monitor.status()["errors"] >= 1


def test_realtime_engine_starts_and_stops_monitor_with_runtime(tmp_path):
    from core.runtime.realtime_engine import RealTimeEngine

    class Universe:
        def eligible_instruments(self):
            return []

    class Manager:
        def refresh_discovery(self, client=None, normalizer=None):
            return {"instruments": 0}

        def build_universe(self, timeframe="1m"):
            return Universe()

    engine = RealTimeEngine(universe_manager=Manager(), lifecycle_store_dir=tmp_path)
    engine.start()
    try:
        assert engine.position_monitor.status()["running"]
    finally:
        engine.stop()
    assert not engine.position_monitor.status()["running"]
