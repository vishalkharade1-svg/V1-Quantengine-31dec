"""Stable runtime policy keys and identity validation.

This key names the active InstitutionalPipeline order-block strategy. It is
not a digest, display name, or historical research identity. Additional
strategies must have distinct stable keys at their definitions and pass those
keys through the runtime constructors.
"""

import re


INSTITUTIONAL_PIPELINE_STRATEGY_ID = "strat_00000000000000000000000000000001"
_STRATEGY_ID_PATTERN = re.compile(r"^strat_[0-9a-f]{32}$")


def validate_strategy_id(value):
    """Return a canonical stable strategy ID or raise ``ValueError``.

    Stable IDs are intentionally validated rather than inferred from symbols,
    entry modes, or mutable display names.
    """
    if not isinstance(value, str) or not _STRATEGY_ID_PATTERN.fullmatch(value):
        raise ValueError("strategy_id must be a stable strat_<32 lowercase hex> key")
    return value


def resolve_strategy_id(candidate_id, context_id):
    """Resolve an active identity and reject malformed or contradictory IDs."""
    candidate = candidate_id if candidate_id not in (None, "") else None
    context = context_id if context_id not in (None, "") else None
    if candidate is None and context is None:
        raise ValueError("strategy identity is required")
    if candidate is not None:
        candidate = validate_strategy_id(candidate)
    if context is not None:
        context = validate_strategy_id(context)
    if candidate is not None and context is not None and candidate != context:
        raise ValueError("candidate strategy identity conflicts with pipeline context")
    return candidate if candidate is not None else context
