from data.delta.verified_socket_transport import VerifiedSocketTransport
from tests.test_verified_socket_transport_phase2 import T, _candle


def test_socket_health_tracks_echo_heartbeat_and_valid_events_separately():
    transport = VerifiedSocketTransport(["BTCUSDT", "ETHUSDT"], lambda candle: None)
    # Exercise ingress observations without opening a network connection.
    transport.connected = True
    transport.ingest({"type": "heartbeat"}, receipt_timestamp=T)
    transport.ingest({"type": "subscriptions", "channels": [
        {"name": "candlestick_1m", "symbols": ["BTCUSDT"]},
        {"name": "trades", "symbols": ["ETHUSDT"]},
    ]}, receipt_timestamp=T + 1_000_000)
    health = transport.stats()
    assert health["last_heartbeat_at"] == T // 1_000_000
    assert health["symbol_health"]["BTCUSDT"]["subscription_acknowledged"]
    assert not health["symbol_health"]["ETHUSDT"]["subscription_acknowledged"]
    assert health["symbol_health"]["ETHUSDT"]["trade_subscription_acknowledged"]
    assert health["symbol_health"]["BTCUSDT"]["last_valid_market_event_at"] is None
    transport.ingest(_candle(T, T + 2_000_000), receipt_timestamp=T + 3_000_000)
    assert transport.stats()["symbol_health"]["BTCUSDT"]["last_valid_market_event_at"] == T // 1_000_000 + 3
    transport.close()
    assert not transport.stats()["symbol_health"]["BTCUSDT"]["subscription_acknowledged"]
