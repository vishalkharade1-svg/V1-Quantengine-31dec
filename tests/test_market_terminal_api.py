"""HTTP-contract tests for the Market Terminal workstation routes.

Covers the terminal-series / terminal-latest status mapping (200/400/404/503,
401 unauthenticated) against a real VerifiedRestCandleTransport wired to a
scripted history client. No network I/O: the history client is a fixture.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from core.monitoring.workstation_application_api import (
    API_PREFIX,
    WorkstationApplicationApiServer,
)
from core.paper_trading.operator_auth import PaperOperatorAuth
from data.realtime.verified_rest_candle_transport import (
    VerifiedRestCandleTransport,
)

NOW = 1_798_224_000  # bucket-aligned epoch seconds (divisible by 60)


def _auth_store(root: Path):
    path = root / "operator-auth.sqlite3"
    kwargs = {}
    if os.name == "nt":
        from core.paper_trading.operator_acl import (
            current_process_sid,
            provision_auth_directory,
        )
        sid = current_process_sid()
        directory = root / "operator-auth-protected"
        provision_auth_directory(directory, owner_sid=sid, allowed_sids=(sid,))
        path = directory / "operator-auth.sqlite3"
        kwargs = {"windows_owner_sid": sid, "windows_allowed_sids": (sid,)}
    return PaperOperatorAuth(path, **kwargs)


def _row(stamp, close=100.0):
    return {
        "time": stamp, "open": close, "high": close + 1.0,
        "low": close - 1.0, "close": close, "volume": 2.0,
    }


class _FakeHistory:
    """Scripted public-history client (candle_rows surface only)."""

    def __init__(self, rows=(), error=None):
        self.rows = list(rows)
        self.error = error
        self.rest = SimpleNamespace(base_url="https://api.delta.exchange")

    def candle_rows(self, symbol, resolution="1m", start=None, end=None, days=1):
        if self.error is not None:
            raise self.error
        return tuple(
            row for row in self.rows if start <= row["time"] <= end
        )


class _Lifecycle:
    def health(self):
        return {"lifecycle_state": "STOPPED", "engine_started": False}


class TestMarketTerminalApi(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.auth = _auth_store(root)
        self.auth.bootstrap_first_admin(
            "terminal-admin", "adequate-password-123"
        )
        self.admin_token, _ = self.auth.authenticate(
            "terminal-admin", "adequate-password-123"
        )
        self.ui_origin = "http://127.0.0.1:8788"
        self.history = _FakeHistory(
            [_row(NOW - 180), _row(NOW - 120), _row(NOW - 60)]
        )
        self.transport = VerifiedRestCandleTransport(
            resolution="1m",
            data_dir=root / "transport-data",
            history=self.history,
            clock=lambda: NOW,
        )
        self.transport._stats["BTCUSDT"] = {
            "polls": 3, "delivered": 0, "failures": 0,
            "last_ok": NOW - 30, "last_market_data": NOW - 30,
            "last_provider_response_at": NOW - 30,
            "last_error": None, "last_error_detail": None,
            "watermark": NOW - 60,
            "provider_rows_received": 3, "provider_rows_rejected": 0,
        }
        self.engine = SimpleNamespace(
            subscriptions=SimpleNamespace(transport=self.transport),
            _runtimes={},
        )
        self.server = WorkstationApplicationApiServer(
            self.engine, _Lifecycle(), self.auth, port=0,
            ui_origin=self.ui_origin,
        )
        self.server.serve_forever_threaded()
        self.base = "http://127.0.0.1:%d%s" % (self.server.port, API_PREFIX)

    def tearDown(self):
        self.server.shutdown()
        self.auth.close()
        self.temp.cleanup()

    def _request(self, route, *, token=None):
        headers = {"Authorization": "Bearer " + token} if token else {}
        request = Request(self.base + route, headers=headers, method="GET")
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        with response:
            return response.status, json.loads(
                response.read().decode("utf-8")
            )

    def test_terminal_series_happy_path(self):
        status, payload = self._request(
            "/market-data/terminal-series/BTCUSDT/1m/0/3/20",
            token=self.admin_token,
        )
        self.assertEqual(status, 200, payload)
        data = payload["data"]
        self.assertEqual(data["source"], "HISTORICAL_PROVIDER")
        self.assertEqual(
            [c["timestamp"] for c in data["candles"]],
            [NOW - 180, NOW - 120, NOW - 60],
        )
        self.assertEqual(
            data["indicators"]["registry"]["version"], "technical-series/1"
        )
        self.assertEqual(data["endpoint"], "https://api.delta.exchange")

    def test_terminal_latest_reports_connection_state(self):
        status, payload = self._request(
            "/market-data/terminal-latest/BTCUSDT", token=self.admin_token
        )
        self.assertEqual(status, 200, payload)
        data = payload["data"]
        self.assertEqual(data["symbol"], "BTCUSDT")
        self.assertIn(data["connection_state"], {"LIVE", "STALE", "CONNECTING"})
        self.assertEqual(data["polls"], 3)

    def test_unknown_symbol_is_404(self):
        for route in (
            "/market-data/terminal-series/NOPEUSDT/1m/0/3/20",
            "/market-data/terminal-latest/NOPEUSDT",
        ):
            status, payload = self._request(route, token=self.admin_token)
            self.assertEqual(status, 404, (route, payload))
            self.assertEqual(
                payload["data"]["error"], "terminal_instrument_unavailable"
            )

    def test_invalid_requests_are_400(self):
        for route in (
            # unsupported timeframe
            "/market-data/terminal-series/BTCUSDT/12h/0/3/20",
            # page size above the 1000-bucket bound
            "/market-data/terminal-series/BTCUSDT/1m/0/1001/20",
            # MACD fast must be smaller than slow (suffix encoding)
            "/market-data/terminal-series/BTCUSDT/1m/0/3/20/26-12-9-20",
        ):
            status, payload = self._request(route, token=self.admin_token)
            self.assertEqual(status, 400, (route, payload))
            self.assertEqual(
                payload["data"]["error"], "invalid_terminal_request"
            )

    def test_provider_failure_is_503(self):
        self.history.error = RuntimeError("provider down")
        status, payload = self._request(
            "/market-data/terminal-series/BTCUSDT/1m/0/3/20",
            token=self.admin_token,
        )
        self.assertEqual(status, 503, payload)
        self.assertEqual(
            payload["data"]["error"], "terminal_provider_unavailable"
        )

    def test_unauthenticated_is_401(self):
        status, _payload = self._request(
            "/market-data/terminal-latest/BTCUSDT"
        )
        self.assertEqual(status, 401)


if __name__ == "__main__":
    unittest.main()
