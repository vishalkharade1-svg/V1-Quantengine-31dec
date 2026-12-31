"""
====================================================

Delta Historical Downloader

====================================================
"""

from datetime import datetime, timedelta, timezone
import hashlib
import json

from core.exchanges.delta.delta_rest import DeltaREST
from decimal import Decimal, InvalidOperation


MAX_CANDLE_ROWS_PER_REQUEST = 1800
# A small safety ceiling for Delta responses to a bounded overlap retry. The
# documented endpoint limit is 2000, but production has returned more than
# that for a wider range. We only use the overlap response to recover an empty
# adjacent chunk and retain rows inside that chunk's requested time bounds.
MAX_CANDLE_ROWS_PER_OVERLAP_RETRY = 4000


class DeltaHistory:

    def __init__(self, rest=None):

        # Environment separation: an explicit transport (e.g. a
        # Testnet-pointed DeltaREST) may be injected; the default
        # preserves the legacy endpoint so existing callers are
        # behavior-neutral. Attribute assignment (history.rest = …)
        # remains supported as before.
        self.rest = rest if rest is not None else DeltaREST()


    def candle_rows(self, symbol, resolution="1m", start=None, end=None, days=1):
        """Return raw public OHLC rows without mapping or inference.

        This narrow method is for provenance-aware ingestion. It uses the
        unauthenticated public history endpoint and deliberately leaves field
        validation, ordering, finality, and continuity to the canonical data
        pipeline. Existing ``candles`` callers keep their mapper behavior.
        """
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("symbol is required")
        if not isinstance(resolution, str) or not resolution.strip():
            raise ValueError("resolution is required")
        if isinstance(days, bool):
            raise ValueError("days must be a positive whole number")
        try:
            day_count = Decimal(str(days).strip())
        except (InvalidOperation, AttributeError, ValueError):
            raise ValueError("days must be a positive whole number")
        if (not day_count.is_finite() or day_count <= 0
                or day_count != day_count.to_integral_value()):
            raise ValueError("days must be a positive whole number")
        if end is None:
            end = int(datetime.now(timezone.utc).timestamp())

        def integer_timestamp(value, name):
            if isinstance(value, bool):
                raise ValueError("%s must be an integer timestamp" % name)
            try:
                parsed = Decimal(str(value).strip())
            except (InvalidOperation, AttributeError, ValueError) as error:
                raise ValueError("%s must be an integer timestamp" % name) from error
            if not parsed.is_finite() or parsed != parsed.to_integral_value():
                raise ValueError("%s must be an integer timestamp" % name)
            return int(parsed)

        end_i = integer_timestamp(end, "end")
        if start is None:
            start = end_i - int(day_count) * 86400
        start_i = integer_timestamp(start, "start")
        if start_i <= 0 or end_i <= start_i:
            raise ValueError("candle range is invalid")
        from data.candle_builder import TIMEFRAME_SECONDS
        bar_seconds = TIMEFRAME_SECONDS.get(resolution.strip())
        if not isinstance(bar_seconds, int) or bar_seconds <= 0:
            raise ValueError("unsupported Delta candle resolution")

        # Delta documents a maximum of 2000 candles per response. Candle
        # history has no cursor parameter, so use disjoint time windows with
        # headroom below the limit and join them by provider candle timestamp.
        chunk_seconds = bar_seconds * MAX_CANDLE_ROWS_PER_REQUEST
        first_bucket = (start_i // bar_seconds) * bar_seconds
        cursor = start_i
        by_timestamp = {}
        while cursor <= end_i:
            chunk_end = min(end_i, first_bucket + chunk_seconds - 1)
            response = self.rest.get(
                "/v2/history/candles",
                params={
                    "symbol": symbol.strip(),
                    "resolution": resolution.strip(),
                    "start": cursor,
                    "end": chunk_end,
                },
            )
            if not isinstance(response, dict) or not isinstance(response.get("result"), list):
                raise ValueError("Delta candle response has no result list")
            rows = response["result"]
            if len(rows) > 2000:
                raise ValueError("Delta candle response exceeded the documented 2000-row limit")
            # Delta Global has returned empty results for recent chunks even
            # when a full bounded range contains real rows. Retry the original
            # requested range once and keep only rows at or after this cursor.
            # The whole range is capped by the caller's explicit interval,
            # response size is bounded below, and no candles are inferred.
            if not rows and cursor > start_i:
                overlap_response = self.rest.get(
                    "/v2/history/candles",
                    params={
                        "symbol": symbol.strip(),
                        "resolution": resolution.strip(),
                        "start": start_i,
                        "end": end_i,
                    },
                )
                if (not isinstance(overlap_response, dict)
                        or not isinstance(overlap_response.get("result"), list)):
                    raise ValueError("Delta candle overlap response has no result list")
                overlap_rows = overlap_response["result"]
                if len(overlap_rows) > MAX_CANDLE_ROWS_PER_OVERLAP_RETRY:
                    raise ValueError("Delta candle overlap response exceeded the bounded recovery limit")
                # The provider only responds correctly to the full requested
                # range for this symbol/window combination. Consume the rest
                # of that range from this response so the loop exits instead
                # of repeating the same full-range recovery for later chunks.
                chunk_end = end_i
                rows = []
                for row in overlap_rows:
                    if not isinstance(row, dict):
                        raise ValueError("Delta candle overlap response contains a non-object row")
                    try:
                        stamp_value = Decimal(str(row.get("time", "")).strip())
                    except (InvalidOperation, TypeError, ValueError, OverflowError) as error:
                        raise ValueError("Delta candle overlap response has an invalid timestamp") from error
                    if (not stamp_value.is_finite() or stamp_value <= 0
                            or stamp_value != stamp_value.to_integral_value()):
                        raise ValueError("Delta candle overlap response has an invalid timestamp")
                    stamp = int(stamp_value)
                    if cursor <= stamp <= chunk_end:
                        rows.append(row)
            for row in rows:
                if not isinstance(row, dict):
                    raise ValueError("Delta candle response contains a non-object row")
                try:
                    stamp_value = Decimal(str(row.get("time", "")).strip())
                except (InvalidOperation, TypeError, ValueError, OverflowError) as error:
                    raise ValueError("Delta candle response has an invalid timestamp") from error
                if (not stamp_value.is_finite() or stamp_value <= 0
                        or stamp_value != stamp_value.to_integral_value()):
                    raise ValueError("Delta candle response has an invalid timestamp")
                stamp = int(stamp_value)
                if stamp % bar_seconds:
                    raise ValueError("Delta candle response has a misaligned timestamp")
                if stamp in by_timestamp:
                    raise ValueError("Delta candle response contains duplicate timestamps")
                if not cursor <= stamp <= chunk_end:
                    raise ValueError("Delta candle response timestamp is outside the requested window")
                by_timestamp[stamp] = dict(row)
            cursor = chunk_end + 1
            first_bucket = cursor
        return tuple(by_timestamp[stamp] for stamp in sorted(by_timestamp))

    # -------------------------------------------------

    def gap_candles(self, symbol, resolution, after_ts, before_ts):
        """Fetch only the historical buckets strictly inside a live-feed gap."""
        from data.candle_builder import TIMEFRAME_SECONDS
        window = int(TIMEFRAME_SECONDS.get(resolution, 0))
        if window <= 0:
            raise ValueError("unsupported resolution")
        after = int(after_ts)
        before = int(before_ts)
        if before <= after + window:
            return []
        return self.candles(
            symbol, resolution=resolution,
            start=after + window, end=before - window, days=1,
        )

    def funding_rates(self, symbol, resolution="1h", start=None, end=None, days=7):
        """Fetch Delta funding-rate history as explicit research evidence.

        Delta exposes funding history through the public historical-candles
        endpoint using ``FUNDING:<symbol>``.  This method deliberately
        returns validated timestamp/rate records instead of pretending the
        funding series is ordinary OHLCV candles.
        """
        if not symbol or not str(symbol).strip():
            raise ValueError("symbol is required")
        if resolution not in {"1m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "1d"}:
            raise ValueError("unsupported funding resolution")
        if end is None:
            end = int(datetime.now(timezone.utc).timestamp())
        if start is None:
            start = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())
        if int(end) <= int(start):
            raise ValueError("funding end must be after start")
        response = self.rest.get(
            "/v2/history/candles",
            params={
                "symbol": "FUNDING:%s" % str(symbol).strip(),
                "resolution": resolution,
                "start": int(start),
                "end": int(end),
            },
        )
        rows = response.get("result") if isinstance(response, dict) else response
        if not isinstance(rows, list):
            raise ValueError("Delta funding response has no result list")
        out = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                ts = int(row["time"])
                # Delta's funding-history candle response represents the
                # funding value in the candle close field.  Accept an
                # explicit rate field too for forward-compatible fixtures.
                raw_rate = row.get("rate", row.get("close"))
                rate = float(raw_rate)
            except (KeyError, TypeError, ValueError):
                continue
            if ts <= 0 or rate != rate or rate == float("inf") or rate == float("-inf"):
                continue
            out.append({"time": ts, "rate": rate})
        out.sort(key=lambda item: item["time"])
        deduped = []
        seen = set()
        for item in out:
            if item["time"] in seen:
                continue
            seen.add(item["time"])
            deduped.append(item)
        return deduped

    def funding_evidence(self, symbol, resolution="1h", start=None, end=None, days=7):
        """Fetch strict, fingerprinted Delta funding evidence.

        Unlike the compatibility ``funding_rates`` helper, this path never
        silently deduplicates provider rows. Duplicate settlement timestamps,
        malformed rows, or an empty result are evidence failures. The returned
        fingerprint is over the canonical normalized evidence plus request
        identity, so an OOS artifact can bind to the exact funding boundary.
        """
        if not symbol or not str(symbol).strip():
            raise ValueError("symbol is required")
        if resolution not in {"1m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "1d"}:
            raise ValueError("unsupported funding resolution")
        if end is None:
            end = int(datetime.now(timezone.utc).timestamp())
        if start is None:
            start = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())
        if int(end) <= int(start):
            raise ValueError("funding end must be after start")
        request = {"symbol": "FUNDING:%s" % str(symbol).strip(),
                   "resolution": resolution, "start": int(start), "end": int(end)}
        response = self.rest.get("/v2/history/candles", params=request)
        rows = response.get("result") if isinstance(response, dict) else response
        if not isinstance(rows, list) or not rows:
            raise ValueError("Delta funding response has no non-empty result list")
        out = []
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Delta funding response contains non-object row")
            try:
                ts = int(row["time"])
                raw_rate = row.get("rate", row.get("close"))
                rate = float(raw_rate)
            except (KeyError, TypeError, ValueError):
                raise ValueError("Delta funding response contains malformed row")
            if ts <= 0 or rate != rate or rate in (float("inf"), float("-inf")):
                raise ValueError("Delta funding response contains non-finite row")
            if ts in seen:
                raise ValueError("Delta funding response contains duplicate settlement timestamp")
            seen.add(ts)
            out.append({"time": ts, "rate": rate})
        out.sort(key=lambda item: item["time"])
        canonical = {"request": request, "events": out}
        fingerprint = hashlib.sha256(
            json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        return {
            "venue": "delta", "endpoint": "/v2/history/candles",
            "request": request, "events": out,
            "event_count": len(out), "sha256": fingerprint,
        }

    def orderbook_evidence(self, symbol, depth=None):
        """Fetch and strictly validate one public Delta L2 orderbook snapshot.

        This is venue market-state evidence only; it is not historical fill or
        realized-slippage evidence.
        """
        if not symbol or not str(symbol).strip():
            raise ValueError("symbol is required")
        params = {}
        if depth is not None:
            depth_i = int(depth)
            if depth_i <= 0:
                raise ValueError("depth must be positive")
            params["depth"] = depth_i
        response = self.rest.get("/v2/l2orderbook/%s" % str(symbol).strip(), params=params)
        from research.economics.orderbook_evidence import normalize_orderbook, evidence_sha256
        normalized = normalize_orderbook(response, symbol=str(symbol).strip())
        request = {"symbol": str(symbol).strip(), "endpoint": "/v2/l2orderbook/{symbol}", "depth": params.get("depth")}
        return {
            "venue": "delta", "endpoint": request["endpoint"], "request": request,
            "result": normalized, "sha256": evidence_sha256(request, normalized),
        }

    def candles(

        self,

        symbol,

        resolution="1m",

        start=None,

        end=None,

        days=7,

    ):
        """Fetch provider candles in bounded chunks with explicit finality.

        A bucket is closed only when its full interval has ended by the
        observation time; the still-forming final bucket is returned with
        ``closed=False`` instead of inheriting the historical-closed
        default. Ranges larger than one provider response are fetched in
        disjoint <=1800-bucket windows and merged by timestamp; conflicting
        duplicates and malformed rows raise ``ValueError`` rather than
        being silently truncated or fabricated.
        """
        from core.history.candle_mapper import CandleMapper
        from data.candle_builder import TIMEFRAME_SECONDS

        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("symbol is required")
        bar_seconds = (
            TIMEFRAME_SECONDS.get(resolution)
            if isinstance(resolution, str)
            else None
        )
        if not isinstance(bar_seconds, int) or bar_seconds <= 0:
            raise ValueError("unsupported Delta candle resolution")

        now = int(datetime.now(timezone.utc).timestamp())
        if end is None:
            end_i = now
        else:
            try:
                end_i = int(end)
            except (TypeError, ValueError, OverflowError) as error:
                raise ValueError("end must be an integer timestamp") from error
        if start is None:
            try:
                start_i = now - int(days) * 86400
            except (TypeError, ValueError, OverflowError) as error:
                raise ValueError("days must be a whole number") from error
        else:
            try:
                start_i = int(start)
            except (TypeError, ValueError, OverflowError) as error:
                raise ValueError("start must be an integer timestamp") from error
        if start_i <= 0 or end_i <= start_i:
            raise ValueError("candle range is invalid")

        received_at = int(datetime.now(timezone.utc).timestamp())
        mapper = CandleMapper()
        by_timestamp = {}
        chunk_seconds = bar_seconds * MAX_CANDLE_ROWS_PER_REQUEST
        cursor = start_i
        while cursor <= end_i:
            chunk_end = min(end_i, cursor + chunk_seconds - 1)
            response = self.rest.get(
                "/v2/history/candles",
                params={
                    "symbol": symbol.strip(),
                    "resolution": resolution.strip(),
                    "start": cursor,
                    "end": chunk_end,
                },
            )
            if not isinstance(response, dict) or not isinstance(
                response.get("result"), list
            ):
                raise ValueError("Delta candle response has no result list")
            rows = response["result"]
            if len(rows) > 2000:
                raise ValueError(
                    "Delta candle response exceeded the documented 2000-row limit"
                )
            for row in rows:
                if not isinstance(row, dict):
                    raise ValueError("Delta candle response contains a non-object row")
                try:
                    candle = mapper.map(
                        row,
                        closed=int(row["time"]) + bar_seconds <= received_at,
                    )
                except (KeyError, TypeError, ValueError, OverflowError) as error:
                    raise ValueError(
                        "Delta candle response contains an invalid row"
                    ) from error
                previous = by_timestamp.get(candle.timestamp)
                if previous is not None:
                    if (
                        previous.open, previous.high, previous.low,
                        previous.close, previous.volume,
                    ) != (
                        candle.open, candle.high, candle.low,
                        candle.close, candle.volume,
                    ):
                        raise ValueError(
                            "Delta candle response contains conflicting "
                            "duplicate timestamps"
                        )
                    continue
                by_timestamp[candle.timestamp] = candle
            cursor = chunk_end + 1

        return [by_timestamp[stamp] for stamp in sorted(by_timestamp)]
