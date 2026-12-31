"""Provider-neutral MCP Streamable HTTP client (probe-oriented).

Bounded, read-only by construction in this package: the client exposes
initialize / tools-list / tools-call transport primitives. No market
payload persistence happens here; callers under the terms gate must
treat responses as transient probe data (see data_governance.py).
Uses only the standard library (urllib) — no new dependencies.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request


class McpProbeError(Exception):
    """Classified MCP probe failure (category preserved for reports)."""

    def __init__(self, category, message=""):
        super().__init__(message or category)
        self.category = category


def _parse_sse(text):
    """Return the last JSON object from an SSE stream payload."""
    found = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            data = line[5:].strip()
            if data and data != "[DONE]":
                try:
                    found = json.loads(data)
                except (TypeError, ValueError):
                    continue
    return found


class StreamableHttpMcpClient:
    """Minimal MCP Streamable HTTP client with bounded retries."""

    def __init__(self, endpoint_url, *, timeout_seconds=15, max_retries=2,
                 backoff_seconds=0.5, client_name="quantengine-research",
                 client_version="1.0"):
        if not isinstance(endpoint_url, str) or not endpoint_url.startswith("https://"):
            raise ValueError("endpoint_url must be an https URL")
        self.endpoint_url = endpoint_url
        self.timeout_seconds = float(timeout_seconds)
        self.max_retries = int(max_retries)
        self.backoff_seconds = float(backoff_seconds)
        self.client_name = client_name
        self.client_version = client_version
        self._session_id = None
        self._next_id = 1
        self.protocol_version = None
        self.server_info = None

    def _headers(self, accept_sse=True):
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream" if accept_sse else "application/json",
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    def _post(self, payload, *, expect_response=True):
        body = json.dumps(payload).encode("utf-8")
        attempts = 0
        last_error = None
        while attempts <= self.max_retries:
            attempts += 1
            started = time.monotonic()
            request = urllib.request.Request(
                self.endpoint_url, data=body, method="POST",
                headers=self._headers(expect_response))
            try:
                with urllib.request.urlopen(request, timeout=self.timeout_seconds) as resp:
                    latency_ms = round((time.monotonic() - started) * 1000, 1)
                    session = resp.headers.get("Mcp-Session-Id")
                    if session:
                        self._session_id = session
                    ctype = (resp.headers.get("Content-Type") or "").lower()
                    raw = resp.read().decode("utf-8", errors="replace")
                if not expect_response:
                    return None, latency_ms, attempts
                if "text/event-stream" in ctype:
                    parsed = _parse_sse(raw)
                else:
                    parsed = json.loads(raw) if raw.strip() else None
                if isinstance(parsed, dict) and "error" in parsed:
                    raise McpProbeError(
                        "SERVER_ERROR",
                        str((parsed.get("error") or {}).get("message", ""))[:200])
                return parsed, latency_ms, attempts
            except McpProbeError:
                raise
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code == 429 or exc.code >= 500:
                    if attempts <= self.max_retries:
                        time.sleep(self.backoff_seconds * (2 ** (attempts - 1)))
                        continue
                    raise McpProbeError(f"HTTP_{exc.code}", str(exc)[:200]) from None
                raise McpProbeError(f"HTTP_{exc.code}", str(exc)[:200]) from None
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = exc
                if attempts <= self.max_retries:
                    time.sleep(self.backoff_seconds * (2 ** (attempts - 1)))
                    continue
                raise McpProbeError("CONNECTION_ERROR", str(exc)[:200]) from None
            except (ValueError, json.JSONDecodeError) as exc:
                raise McpProbeError("INVALID_RESPONSE", str(exc)[:200]) from None
        raise McpProbeError("CONNECTION_ERROR", str(last_error)[:200])

    def _next(self):
        value = self._next_id
        self._next_id += 1
        return value

    def initialize(self):
        """Initialize and negotiate; returns (result, latency_ms, attempts)."""
        payload = {
            "jsonrpc": "2.0", "id": self._next(), "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": self.client_name, "version": self.client_version},
            },
        }
        parsed, latency_ms, attempts = self._post(payload)
        result = (parsed or {}).get("result") or {}
        self.protocol_version = result.get("protocolVersion")
        self.server_info = result.get("serverInfo")
        # Notifications/initialized (no response expected).
        try:
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized"},
                       expect_response=False)
        except McpProbeError:
            pass
        return result, latency_ms, attempts

    def list_tools(self):
        payload = {"jsonrpc": "2.0", "id": self._next(), "method": "tools/list", "params": {}}
        parsed, latency_ms, attempts = self._post(payload)
        tools = ((parsed or {}).get("result") or {}).get("tools") or []
        return tools, latency_ms, attempts

    def call_tool(self, name, arguments=None):
        payload = {
            "jsonrpc": "2.0", "id": self._next(), "method": "tools/call",
            "params": {"name": name, "arguments": dict(arguments or {})},
        }
        parsed, latency_ms, attempts = self._post(payload)
        return ((parsed or {}).get("result") or {}), latency_ms, attempts

    def probe(self):
        """Initialize + tools/list; metadata only (no market payloads)."""
        started = time.monotonic()
        result, init_latency, init_attempts = self.initialize()
        tools, list_latency, list_attempts = self.list_tools()
        return {
            "endpoint": self.endpoint_url,
            "reachable": True,
            "protocol_version": self.protocol_version,
            "server_info": self.server_info,
            "capabilities": result.get("capabilities"),
            "tool_count": len(tools),
            "tools": [{
                "name": t.get("name"),
                "description": str(t.get("description") or "")[:300],
                "input_schema": t.get("inputSchema") or {},
            } for t in tools if isinstance(t, dict)],
            "latency_ms": {"initialize": init_latency, "tools_list": list_latency},
            "attempts": {"initialize": init_attempts, "tools_list": list_attempts},
            "total_seconds": round(time.monotonic() - started, 2),
            "session_established": bool(self._session_id),
        }

    def close(self):
        if not self._session_id:
            return
        try:
            request = urllib.request.Request(
                self.endpoint_url, method="DELETE", headers=self._headers(False))
            urllib.request.urlopen(request, timeout=self.timeout_seconds).close()
        except Exception:
            pass
        self._session_id = None
