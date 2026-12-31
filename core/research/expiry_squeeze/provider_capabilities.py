"""Provider capability matrix for SENSEX expiry-squeeze recording.

Evidence-based classifications only. Current verified state:
- The configured live provider (Delta Exchange public market data)
  serves crypto instruments; it has no SENSEX/BSE index or options.
- The documented BSE contract-master download URL referenced by the
  existing parser returned a PDF specification (not CSV) when probed
  2026-12-29: download-based contract discovery is UNAVAILABLE via
  that URL; operator-supplied CSV import remains AVAILABLE_ON_DEMAND.
- Journal replay of operator-supplied verified journals is
  AVAILABLE_HISTORICAL.

No endpoint is invented; no field is fabricated.
"""
from __future__ import annotations

CAPABILITY_SCHEMA = "quantengine.expiry_squeeze.capabilities/v1"

# field -> (classification, recording_frequency, limitation)
_CAPABILITIES = (
    ("sensex_index_quote_live", "UNAVAILABLE", "none",
     "Configured provider is a crypto venue with no BSE/NSE index feed."),
    ("sensex_option_chain_live", "UNAVAILABLE", "none",
     "No entitled BSE/NSE options feed is configured in this repository."),
    ("option_bid_ask_depth_live", "UNAVAILABLE", "none",
     "Requires the same missing entitled feed; never fabricated."),
    ("option_trade_microstructure_1s", "UNAVAILABLE", "none",
     "No provider supplies 1s SENSEX option trades to this system."),
    ("bse_contract_master_download", "UNAVAILABLE", "none",
     "Documented parser reference URL returned a PDF specification "
     "(probed 2026-12-29), not a CSV contract master."),
    ("bse_contract_master_operator_csv", "AVAILABLE_ON_DEMAND", "on import",
     "Operator-supplied BSE_EQD_CONTRACT_DDMMYYYY.csv parsed by "
     "core.research.expiry_squeeze.bse_contract_master; origin "
     "authenticity remains operator-attested."),
    ("verified_journal_replay", "AVAILABLE_HISTORICAL", "per journal",
     "Hash-chained offline journals replay via JournalReplaySource."),
    ("historical_option_candles", "NOT_VERIFIED", "none",
     "No entitled historical SENSEX options source is configured."),
    ("open_interest_greeks_iv", "NOT_VERIFIED", "none",
     "No source configured; fields stay null/unavailable, never zero-filled."),
)


def capability_report():
    return {
        "schema": CAPABILITY_SCHEMA,
        "provider": "none configured for SENSEX (Delta crypto public data only)",
        "capabilities": [
            {"field": field, "classification": cls, "frequency": freq,
             "limitation": note}
            for field, cls, freq, note in _CAPABILITIES
        ],
        "live_recording_possible": False,
        "note": ("SENSEX live recording is BLOCKED until an entitled "
                 "BSE/NSE market-data adapter is configured. Offline "
                 "journal replay and operator-supplied contract-master "
                 "import remain available."),
    }
