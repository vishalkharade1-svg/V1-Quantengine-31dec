"""MCP client + data-governance tests (mocked transport; no network).

These verify protocol handling and fail-closed governance only.
They are NOT genuine-data verification.
"""
import io
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from core.research.expiry_squeeze.nse_mcp_client import (
    McpProbeError,
    StreamableHttpMcpClient,
    _parse_sse,
)
from core.research.expiry_squeeze.data_governance import (
    assert_use_permitted,
    effective_state,
    validate_authorization,
)


class _FakeResponse:
    def __init__(self, body, headers=None, content_type="application/json"):
        self._body = body if isinstance(body, bytes) else body.encode("utf-8")
        self.headers = {"Content-Type": content_type, **(headers or {})}

    def read(self):
        return self._body

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _json_response(payload):
    return _FakeResponse(json.dumps(payload))


class McpClientTests(unittest.TestCase):
    def test_sse_parsing(self):
        text = 'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"x":1}}\n\n'
        parsed = _parse_sse(text)
        self.assertEqual(parsed["result"], {"x": 1})

    def test_initialize_and_tools_list_json(self):
        init_payload = {"jsonrpc": "2.0", "id": 1, "result": {
            "protocolVersion": "2025-03-26",
            "serverInfo": {"name": "fake", "version": "9"},
            "capabilities": {"tools": {}}}}
        list_payload = {"jsonrpc": "2.0", "id": 2, "result": {"tools": [
            {"name": "cm_get_data_status", "description": "status",
             "inputSchema": {"type": "object", "properties": {}}}]}}
        calls = []

        def fake_urlopen(request, timeout=None):
            calls.append(request)
            body = json.loads(request.data.decode("utf-8"))
            if body["method"] == "initialize":
                return _json_response(init_payload)
            if body["method"] == "tools/list":
                return _json_response(list_payload)
            return _FakeResponse(b"")

        client = StreamableHttpMcpClient("https://example.invalid/mcp", max_retries=0)
        with patch("core.research.expiry_squeeze.nse_mcp_client.urllib.request.urlopen",
                   side_effect=fake_urlopen):
            report = client.probe()
        self.assertEqual(report["protocol_version"], "2025-03-26")
        self.assertEqual(report["tool_count"], 1)
        self.assertEqual(report["tools"][0]["name"], "cm_get_data_status")

    def test_sse_tools_list(self):
        init_payload = {"jsonrpc": "2.0", "id": 1, "result": {
            "protocolVersion": "2025-03-26", "serverInfo": {"name": "fake"}}}
        sse_body = ('data: {"jsonrpc":"2.0","id":2,"result":{"tools":'
                    '[{"name":"t1","description":"d","inputSchema":{}}]}}\n\n')

        def fake_urlopen(request, timeout=None):
            body = json.loads(request.data.decode("utf-8"))
            if body["method"] == "initialize":
                return _json_response(init_payload)
            if body["method"] == "tools/list":
                return _FakeResponse(sse_body, content_type="text/event-stream")
            return _FakeResponse(b"")

        client = StreamableHttpMcpClient("https://example.invalid/mcp", max_retries=0)
        with patch("core.research.expiry_squeeze.nse_mcp_client.urllib.request.urlopen",
                   side_effect=fake_urlopen):
            tools, _, _ = client.list_tools()
        self.assertEqual(tools[0]["name"], "t1")

    def test_http_error_classified_no_infinite_retry(self):
        import urllib.error

        def always_500(request, timeout=None):
            raise urllib.error.HTTPError(request.full_url, 500, "boom", None, io.BytesIO(b""))

        client = StreamableHttpMcpClient(
            "https://example.invalid/mcp", max_retries=1, backoff_seconds=0.01)
        with patch("core.research.expiry_squeeze.nse_mcp_client.urllib.request.urlopen",
                   side_effect=always_500) as mock_open:
            with self.assertRaises(McpProbeError) as ctx:
                client.initialize()
        self.assertEqual(ctx.exception.category, "HTTP_500")
        self.assertEqual(mock_open.call_count, 2)  # initial + 1 retry, bounded


class GovernanceTests(unittest.TestCase):
    def _record(self, approved, *, days=30):
        now = datetime.now(timezone.utc)
        return {
            "source": "NSE MCP",
            "terms_reference": "educational/research-only disclaimer (as stated by server)",
            "approved_use": approved,
            "prohibited_use": ["COMMERCIAL"],
            "approval_timestamp": now.isoformat(),
            "reviewer": "owner",
            "review_version": "v1",
            "expiry": (now + timedelta(days=days)).isoformat(),
        }

    def test_default_probe_only_and_fail_closed(self):
        self.assertEqual(effective_state(None), "CAPABILITY_PROBE_ONLY")
        with self.assertRaises(PermissionError):
            assert_use_permitted(None, "PERSISTENCE")
        with self.assertRaises(PermissionError):
            assert_use_permitted(None, "AI_ML_TRAINING")

    def test_valid_record_permits_only_listed_uses(self):
        record = self._record(["PERSISTENCE"])
        valid, reasons = validate_authorization(record)
        self.assertTrue(valid, reasons)
        self.assertEqual(effective_state(record, requested_use="PERSISTENCE"),
                         "PERSISTENCE_PERMITTED")
        # RESEARCH_USE not listed -> not permitted.
        self.assertEqual(effective_state(record, requested_use="RESEARCH_USE"),
                         "OWNER_APPROVAL_REQUIRED")
        # AI/ML explicitly separate.
        self.assertEqual(effective_state(record, requested_use="AI_ML_TRAINING"),
                         "AI_ML_USE_PROHIBITED")

    def test_expired_record_fails_closed(self):
        record = self._record(["PERSISTENCE"], days=-1)
        valid, reasons = validate_authorization(record)
        self.assertFalse(valid)
        self.assertTrue(any("expired" in r for r in reasons))


if __name__ == "__main__":
    unittest.main()
