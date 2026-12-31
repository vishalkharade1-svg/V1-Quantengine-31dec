"""Isolated browser preview of the production chart using public Delta history.

This test server has no PAPER runtime or execution integration. It is bound
to loopback and does not represent the authenticated workstation application.
"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from core.exchanges.delta.delta_history import DeltaHistory
from core.exchanges.delta.delta_rest import DeltaREST
from core.local_market_data_profile import LocalMarketDataProfileStore
from data.market_terminal import TerminalRequestError, load_history_page


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8798)
    args = parser.parse_args()
    profile = LocalMarketDataProfileStore(
        Path(os.environ["LOCALAPPDATA"]) / "QuantEngine" / "local-platform" /
        "market-data-profile.json").load()
    if profile["transport"] != "DELTA_PUBLIC_REST" or not profile.get("symbols"):
        parser.error("a configured Delta public REST profile is required")
    symbols = tuple(profile["symbols"])
    rest = DeltaREST(max_retries=0, timeout=12)
    history = DeltaHistory(rest)
    dashboard = (Path(__file__).resolve().parents[1] /
                 "core" / "monitoring" / "dashboard.html").read_text(encoding="utf-8")
    styles = "\n".join(re.findall(r"<style\b[^>]*>([\s\S]*?)</style>", dashboard, re.I))
    start = dashboard.index("/* Read-only Market Terminal.")
    stop = dashboard.index("/* ---------- chart tools:", start)
    chart_script = dashboard[start:stop]
    html = ("""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>QuantEngine Market Terminal preview</title><style>""" + styles + """</style>
</head><body style="display:block;padding:20px"><main style="max-width:1400px;margin:auto">
<p style="color:#e8ae42">ISOLATED CHART PREVIEW · Public historical data · No active feed</p>
<div id="preview"></div></main><script>
const active="market_data",sessionGeneration=0;
const symbols=""" + json.dumps(symbols) + """;
function feedRows(){return symbols.map(symbol=>({symbol,transport_mode:"DELTA_PUBLIC_REST"}))}
function safeObject(value){return value&&typeof value==="object"?value:{}}
function el(tag,cls,txt){const n=document.createElement(tag);if(cls)n.className=cls;if(txt!==undefined)n.textContent=txt;return n}
async function appRequest(path){const response=await fetch(path,{cache:"no-store"});const body=await response.json();
if(!response.ok)throw new Error(body.error||"Preview request failed");return body}
""" + chart_script + """
document.getElementById("preview").append(terminalPanel());
</script></body></html>""").encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, status, content, content_type):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(content)

        def json_reply(self, status, obj):
            self.reply(status, json.dumps(obj, allow_nan=False).encode(),
                       "application/json; charset=utf-8")

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/":
                self.reply(200, html, "text/html; charset=utf-8")
                return
            parts = path.strip("/").split("/")
            if (len(parts) == 3 and parts[:2] == ["market-data", "terminal-latest"]
                    and parts[2] in symbols):
                self.json_reply(200, {"data": {"symbol": parts[2], "timeframe": "1m",
                    "fresh": False, "observed_at": int(time.time()),
                    "last_error": "Isolated preview has no active transport"}})
                return
            if (len(parts) == 8 and parts[:2] == ["market-data", "terminal-series"]
                    and parts[2] in symbols):
                try:
                    fast, slow, signal, width, rsi, atr, bands = map(int, parts[7].split("-"))
                    page = load_history_page(history, symbol=parts[2], timeframe=parts[3],
                        end=int(parts[4]), count=int(parts[5]), period=int(parts[6]), now=int(time.time()),
                        clock=time.time, macd=(fast, slow, signal), band_width=width / 10,
                        rsi_period=rsi, atr_period=atr, band_period=bands)
                    page["endpoint"] = rest.base_url
                    self.json_reply(200, {"data": page})
                except (ValueError, TerminalRequestError):
                    self.json_reply(400, {"error": "Invalid history request"})
                except Exception as error:
                    self.json_reply(503, {"error": type(error).__name__})
                return
            self.json_reply(404, {"error": "Not found"})

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Isolated Market Terminal preview at http://127.0.0.1:{server.server_port}/", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        rest.client.close()


if __name__ == "__main__":
    main()
