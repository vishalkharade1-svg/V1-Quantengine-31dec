"""Read-only regional Delta option catalogs and periodically refreshed quotes."""
from datetime import datetime, timezone
import threading
import time

from core.options.delta_public_chain import DeltaPublicOptionCatalog, assemble_public_chain


class OptionSelectionUnavailable(ValueError):
    """The requested region or listed expiry is unavailable."""


class PublicOptionWorkstation:
    REGIONS = {
        "global": "https://api.delta.exchange",
        "india": "https://api.india.delta.exchange",
    }

    def __init__(self, *, client_factory=None, clock=None, cache_seconds=300):
        self.client_factory = client_factory or self._client
        self.clock = clock or time.time
        self.cache_seconds = cache_seconds
        self._cache = {}
        self._lock = threading.Lock()

    @staticmethod
    def _client(base_url):
        from core.exchanges.delta.delta_rest import DeltaREST
        return DeltaREST(base_url=base_url, max_retries=0, timeout=12)

    def _open(self, region):
        if region not in self.REGIONS:
            raise OptionSelectionUnavailable("unsupported option market region")
        return self.client_factory(self.REGIONS[region])

    def _contracts(self, region):
        if region not in self.REGIONS:
            raise OptionSelectionUnavailable("unsupported option market region")
        with self._lock:
            cached = self._cache.get(region)
            if cached and self.clock() - cached[0] < self.cache_seconds:
                return cached[1]
            rest = self._open(region)
            try:
                catalog = DeltaPublicOptionCatalog(
                    lambda path, params: rest.get(path, params=params),
                    region="DELTA_" + region.upper())
                contracts = catalog.contracts()
            finally:
                rest.client.close()
            self._cache[region] = (self.clock(), contracts)
            return contracts

    def catalog(self, region):
        now = self.clock()
        groups = {}
        for contract in self._contracts(region):
            expiry = contract["expiry_utc"]
            if datetime.fromisoformat(expiry).timestamp() <= now:
                continue
            groups.setdefault(contract["underlying"], set()).add(expiry)
        with self._lock:
            observed_at = self._cache[region][0]
        return {"region": "DELTA_" + region.upper(), "observed_at": observed_at,
                "underlyings": [{"underlying": key, "expiries": sorted(values)}
                                for key, values in sorted(groups.items())]}

    def chain(self, region, underlying, expiry_epoch):
        contracts = self._contracts(region)
        selected = [c for c in contracts if c["underlying"] == underlying
                    and int(datetime.fromisoformat(c["expiry_utc"]).timestamp()) == expiry_epoch]
        if not selected or expiry_epoch <= self.clock():
            raise OptionSelectionUnavailable("option expiry is unavailable or expired")
        if len({c["quote_asset"] for c in selected}) != 1:
            raise ValueError("option expiry contains multiple quote assets")
        expiry = selected[0]["expiry_utc"]
        expiry_date = datetime.fromtimestamp(expiry_epoch, timezone.utc).strftime("%d-%m-%Y")
        rest = self._open(region)
        try:
            response = rest.get("/v2/tickers", params={
                "contract_types": "call_options,put_options",
                "underlying_asset_symbols": underlying, "expiry_date": expiry_date,
            })
            if (not isinstance(response, dict) or response.get("success") is not True
                    or not isinstance(response.get("result"), list)):
                raise ValueError("option ticker response is incomplete")
            chain = assemble_public_chain(selected, response["result"],
                                          region="DELTA_" + region.upper(),
                                          underlying=underlying, expiry_utc=expiry)
        finally:
            rest.client.close()
        chain["observed_at"] = self.clock()
        chain["quote_source"] = "DELTA_PUBLIC_REST"
        return chain
