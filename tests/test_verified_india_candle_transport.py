import json
import queue
import tempfile
import time
import unittest
from pathlib import Path

from data.realtime.verified_india_candle_transport import VerifiedIndiaCandleTransport
from core.local_market_data_profile import (
    LocalMarketDataProfileError, LocalMarketDataProfileStore, apply_local_market_data_profile,
)
from data.realtime.stream_worker import SubscriptionWorker
from data.realtime.subscription_state import SubscriptionStatus
from tests.test_india_public_evidence import bundle


class FakePublicSocket:
    def __init__(self):
        self.frames = queue.Queue()
        self.frames.put(json.dumps(bundle()["frames"][0]["frame"]))
        self.sent = []

    def send(self, frame):
        self.sent.append(json.loads(frame))

    def recv(self, timeout=None):
        value = self.frames.get(timeout=timeout)
        if value is None:
            raise EOFError()
        return value

    def close(self):
        self.frames.put(None)


class IndiaCandleTransportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        (self.directory / "BTCUSD.json").write_text(json.dumps(bundle()), encoding="utf-8")
        self.sockets = []
        self.delivered = []
        self.down = []

        def connect(endpoint):
            self.assertEqual(endpoint, "wss://public-socket.india.delta.exchange")
            socket = FakePublicSocket()
            self.sockets.append(socket)
            return socket

        self.transport = VerifiedIndiaCandleTransport(
            evidence_dir=self.directory, data_dir=self.directory / "journal", max_age_seconds=90,
            socket_factory=connect, clock=lambda: 1700000101)
        self.addCleanup(self.transport.close)

    def test_rollover_dispatch_and_reconnect_resynchronization(self):
        self.transport.subscribe("BTCUSD", self.delivered.append, lambda: self.down.append(True))
        route = self.transport._routes["BTCUSD"]
        frames = [record["frame"] for record in bundle()["frames"]]
        self.transport._consume("BTCUSD", route, frames[2], 1700000099)
        self.transport._consume("BTCUSD", route, frames[3], 1700000099)
        self.assertFalse(any(c.closed for c in self.delivered))
        self.transport._consume("BTCUSD", route, frames[4], 1700000101)
        self.assertEqual([c.timestamp for c in self.delivered if c.closed], [1700000040])
        self.assertEqual(len(self.sockets[0].sent[0]["payload"]["channels"]), 2)
        self.transport.unsubscribe("BTCUSD")
        self.transport.subscribe("BTCUSD", self.delivered.append, lambda: self.down.append(True))
        self.assertFalse(self.transport._routes["BTCUSD"]["gate"].ready)
        self.assertIs(self.transport._routes["BTCUSD"]["stream"], route["stream"])

    def test_missing_evidence_never_opens_socket(self):
        with self.assertRaises(ValueError):
            self.transport.subscribe("ETHUSD", self.delivered.append, lambda: None)
        self.assertEqual(self.sockets, [])

    def test_gap_and_stale_close_do_not_dispatch(self):
        self.transport.subscribe("BTCUSD", self.delivered.append, lambda: None)
        route = self.transport._routes["BTCUSD"]
        frames = [record["frame"] for record in bundle()["frames"]]
        self.transport._consume("BTCUSD", route, frames[2], 1700000041)
        gap = dict(frames[4], cst=1700000220000000, ts=1700000221000000)
        self.transport._consume("BTCUSD", route, gap, 1700000221)
        self.assertFalse(any(c.closed for c in self.delivered))
        self.assertFalse(route["gate"].ready)

    def test_old_rollover_does_not_dispatch(self):
        self.transport.subscribe("BTCUSD", self.delivered.append, lambda: None)
        route = self.transport._routes["BTCUSD"]
        frames = [record["frame"] for record in bundle()["frames"]]
        self.transport._consume("BTCUSD", route, frames[2], 1700000200)
        self.transport._consume("BTCUSD", route, frames[4], 1700000200)
        self.assertFalse(any(c.closed for c in self.delivered))
        self.assertEqual(self.transport.stats()["BTCUSD"]["stale_close"], 1)

    def test_restart_restores_gap_without_replaying_candles(self):
        self.transport.subscribe("BTCUSD", self.delivered.append, lambda: None)
        route = self.transport._routes["BTCUSD"]
        frames = [record["frame"] for record in bundle()["frames"]]
        self.transport._consume("BTCUSD", route, frames[2], 1700000041)
        gap = dict(frames[4], cst=1700000220000000, ts=1700000221000000)
        self.transport._consume("BTCUSD", route, gap, 1700000221)
        self.transport.close()
        restored = VerifiedIndiaCandleTransport(
            evidence_dir=self.directory, data_dir=self.directory / "journal",
            max_age_seconds=90, socket_factory=lambda _: FakePublicSocket())
        self.addCleanup(restored.close)
        received = []
        restored.subscribe("BTCUSD", received.append, lambda: None)
        self.assertEqual(received, [])
        self.assertEqual(restored.stats()["BTCUSD"]["continuity_observation"],
                         "DATA_GAP_UNREPAIRED")

    def test_local_profile_selects_india_and_clears_other_sources(self):
        store = LocalMarketDataProfileStore(
            self.directory / "QuantEngine" / "local-platform" / "market-data-profile.json")
        with self.assertRaises(LocalMarketDataProfileError):
            store.save("DELTA_INDIA_PUBLIC_SOCKET", 90)
        store.save("DELTA_INDIA_PUBLIC_SOCKET", 90, symbols=["BTCUSD"])
        env = {"QE_PAPER_VERIFIED_REST_TRANSPORT": "True", "SYMBOLS": "BTCUSDT"}
        apply_local_market_data_profile(self.directory, env)
        self.assertEqual(env["QE_PAPER_VERIFIED_INDIA_SOCKET"], "True")
        self.assertEqual(env["SYMBOLS"], "BTCUSD")
        self.assertNotIn("QE_PAPER_VERIFIED_REST_TRANSPORT", env)
        self.assertEqual(Path(env["QE_PAPER_DELTA_INDIA_EVIDENCE_DIR"]),
                         self.directory / "QuantEngine" / "local-platform" /
                         "delta-india-public-evidence")
        store.save("DISABLED", None, symbols=None)
        apply_local_market_data_profile(self.directory, env)
        self.assertNotIn("QE_PAPER_VERIFIED_INDIA_SOCKET", env)
        self.assertNotIn("QE_PAPER_DELTA_INDIA_EVIDENCE_DIR", env)

    def test_immediate_disconnect_is_observed_after_worker_start(self):
        def connect(_):
            socket = FakePublicSocket()
            socket.close()
            return socket

        self.transport.socket_factory = connect
        worker = SubscriptionWorker("BTCUSD", self.transport)
        worker.start()
        deadline = time.monotonic() + 2
        while worker.state.status == SubscriptionStatus.LIVE and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(worker.state.status, SubscriptionStatus.RECONNECTING)
        worker.stop()

    def test_invalid_candle_time_and_resolution_do_not_change_state(self):
        self.transport.subscribe("BTCUSD", self.delivered.append, lambda: None)
        route = self.transport._routes["BTCUSD"]
        frame = bundle()["frames"][2]["frame"]
        for invalid in (dict(frame, res="5m"), dict(frame, cst=1700000041000000),
                        dict(frame, cst=1700000220000000)):
            self.transport._consume("BTCUSD", route, invalid, 1700000101)
        self.assertIsNone(route["gate"].status()["baseline_start"])
        self.assertEqual(self.delivered, [])


if __name__ == "__main__":
    unittest.main()
