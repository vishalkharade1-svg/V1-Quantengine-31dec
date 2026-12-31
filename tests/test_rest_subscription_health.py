from data.realtime.subscription_manager import MultiSymbolSubscriptionManager
from data.realtime.subscription_state import SubscriptionStatus
from data.realtime.verified_rest_candle_transport import VerifiedRestCandleTransport
from data.delta.verified_socket_transport import VerifiedSocketPump


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class QuietTransport:
    expected_delivery_idle_seconds = 90.0

    def subscribe(self, symbol, on_candle, on_down):
        pass

    def unsubscribe(self, symbol):
        pass

    def close(self):
        pass


def test_rest_idle_hint_matches_bar_and_poll_cadence(tmp_path):
    transport = VerifiedRestCandleTransport(data_dir=tmp_path, history=object(),
                                            poll_interval_seconds=15)
    try:
        assert transport.expected_delivery_idle_seconds == 90
    finally:
        transport.close()


def test_socket_worker_hint_uses_closed_candle_cadence():
    pump = VerifiedSocketPump(["BTCUSDT"], resolution="1m")
    assert pump.expected_delivery_idle_seconds == 90


def test_default_worker_uses_transport_cadence_and_explicit_limit_wins():
    for explicit, stale_after in [(None, 90), (20, 20)]:
        clock = Clock()
        manager = MultiSymbolSubscriptionManager(transport_factory=QuietTransport,
            clock=clock, max_stale_seconds=explicit)
        try:
            worker = manager.subscribe("BTCUSDT")
            clock.now += stale_after - 1
            worker.poll()
            assert worker.state.status == SubscriptionStatus.LIVE
            clock.now += 2
            worker.poll()
            assert worker.state.status == SubscriptionStatus.STALE
        finally:
            manager.stop_all()
