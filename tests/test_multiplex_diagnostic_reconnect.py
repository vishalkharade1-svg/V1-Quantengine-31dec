import json
from types import SimpleNamespace

from scripts import check_delta_multiplex_candles as diagnostic


def test_public_diagnostic_resubscribes_after_disconnect(tmp_path, monkeypatch):
    import websockets.sync.client

    clock = SimpleNamespace(now=0.0)

    def sleep(seconds):
        clock.now += seconds

    fake_time = SimpleNamespace(monotonic=lambda: clock.now, time=lambda: 1798199040,
                                sleep=sleep)
    monkeypatch.setattr(diagnostic, "time", fake_time)
    monkeypatch.setattr(diagnostic, "is_observed_subscription_snapshot",
                        lambda frame, **kwargs: frame.get("type") == "subscriptions")
    sent = []
    attempts = []

    class Socket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def send(self, value):
            sent.append(json.loads(value))

        def recv(self, timeout):
            if len(attempts) == 1:
                clock.now += 30
                raise ConnectionError()
            if clock.now < 40:
                clock.now += 1
                return json.dumps({"type": "subscriptions"})
            clock.now += 35
            return json.dumps({"type": "candlestick_1m", "sy": "BTCUSDT", "cst": 1798199040})

    def connect(*args, **kwargs):
        attempts.append(1)
        return Socket()

    monkeypatch.setattr(websockets.sync.client, "connect", connect)
    output = tmp_path / "diagnostic.json"
    monkeypatch.setattr("sys.argv", ["diagnostic", "--seconds", "65", "--reconnect", "--output", str(output)])
    diagnostic.main()
    report = json.loads(output.read_text())
    assert len(sent) == 2 and sent[0] == sent[1]
    assert report["reconnect_attempts"] == 1
    assert report["sessions"][0]["error_type"] == "ConnectionError"
    assert next(s for s in report["symbols"] if s["symbol"] == "BTCUSDT")["candle_frames"] == 1
