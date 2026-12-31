"""Research-only SENSEX expiry-squeeze data capture primitives.

This package records observations. It does not generate orders, connect to a
broker, or certify a trading strategy.
"""

from .recorder import (
    CaptureLimitError,
    CorruptJournalError,
    ExpirySqueezeRecorder,
    RecorderError,
    candidate_identity,
)
from .provider import NormalizedEventSource
from .bse_contract_master import (
    ContractMasterError,
    parse_bse_eqd_contract_master,
)
from .session_policy import (
    POLICY_ID as SENSEX_SESSION_POLICY_ID,
    SessionHistoryError,
    select_completed_101_bar_window,
)
from .aggregation import (
    CandleAggregationError,
    aggregate_completed_4m_option_bars,
    build_causal_101_bar_window,
)
from .features import (
    FEATURE_VERSION as SENSEX_FEATURE_VERSION,
    FeatureEvaluationError,
    evaluate_expiry_squeeze_features,
)
from .replay import JournalReplaySource, iter_verified_journal_events
from .labels import (
    DEFAULT_HORIZONS_MINUTES,
    generate_future_path_labels,
    persist_elapsed_future_path_labels,
)
from .session_manager import (
    ExpirySessionManager,
    select_option_universe,
)
from .synchronizer import synchronize_observations
from .provider_capabilities import capability_report as expiry_squeeze_capability_report

__all__ = [
    "CaptureLimitError",
    "CandleAggregationError",
    "ContractMasterError",
    "CorruptJournalError",
    "DEFAULT_HORIZONS_MINUTES",
    "ExpirySqueezeRecorder",
    "ExpirySessionManager",
    "select_option_universe",
    "synchronize_observations",
    "expiry_squeeze_capability_report",
    "FeatureEvaluationError",
    "JournalReplaySource",
    "NormalizedEventSource",
    "RecorderError",
    "SessionHistoryError",
    "SENSEX_SESSION_POLICY_ID",
    "SENSEX_FEATURE_VERSION",
    "candidate_identity",
    "aggregate_completed_4m_option_bars",
    "build_causal_101_bar_window",
    "evaluate_expiry_squeeze_features",
    "generate_future_path_labels",
    "persist_elapsed_future_path_labels",
    "parse_bse_eqd_contract_master",
    "select_completed_101_bar_window",
    "iter_verified_journal_events",
]
