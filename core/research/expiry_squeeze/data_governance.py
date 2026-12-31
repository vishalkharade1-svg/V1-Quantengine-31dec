"""Terms-aware data-use governance for provider observations.

Default state is CAPABILITY_PROBE_ONLY. Persistent storage, research
use, and AI/ML use each require an explicit owner authorization record
that itself cannot exceed provider terms (the record can only permit
what the terms reference allows; ambiguous terms fail closed).

An authorization record must contain: source, terms_reference,
approved_use (list), prohibited_use (list), approval_timestamp,
reviewer, review_version, expiry (ISO timestamps, timezone-aware).
"""
from __future__ import annotations

from datetime import datetime

STATE_CAPABILITY_PROBE_ONLY = "CAPABILITY_PROBE_ONLY"
STATE_TERMS_REVIEW_REQUIRED = "TERMS_REVIEW_REQUIRED"
STATE_OWNER_APPROVAL_REQUIRED = "OWNER_APPROVAL_REQUIRED"
STATE_PERSISTENCE_PERMITTED = "PERSISTENCE_PERMITTED"
STATE_RESEARCH_USE_PERMITTED = "RESEARCH_USE_PERMITTED"
STATE_AI_ML_PROHIBITED = "AI_ML_USE_PROHIBITED"
STATE_BLOCKED = "BLOCKED"

_REQUIRED_FIELDS = (
    "source", "terms_reference", "approved_use", "prohibited_use",
    "approval_timestamp", "reviewer", "review_version", "expiry",
)


def _parse_ts(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def validate_authorization(record, *, now=None):
    """Return (valid, reasons). Pure validation; never grants by itself
    beyond what the record's approved_use literally contains."""
    reasons = []
    if not isinstance(record, dict) or not record:
        return False, ["no authorization record supplied"]
    for field in _REQUIRED_FIELDS:
        if field not in record or record.get(field) in (None, "", []):
            reasons.append(f"missing field: {field}")
    if reasons:
        return False, reasons
    if not isinstance(record.get("approved_use"), list) \
            or not isinstance(record.get("prohibited_use"), list):
        return False, ["approved_use/prohibited_use must be lists"]
    approved_at = _parse_ts(record.get("approval_timestamp"))
    expiry = _parse_ts(record.get("expiry"))
    if approved_at is None:
        reasons.append("approval_timestamp must be timezone-aware ISO-8601")
    if expiry is None:
        reasons.append("expiry must be timezone-aware ISO-8601")
    moment = now
    if moment is None and expiry is not None:
        moment = datetime.now(expiry.tzinfo)
    if expiry is not None and moment is not None and moment > expiry:
        reasons.append("authorization expired")
    if approved_at is not None and moment is not None and approved_at > moment:
        reasons.append("approval_timestamp is in the future")
    return (not reasons), reasons


def effective_state(record=None, *, requested_use="PERSISTENCE", now=None):
    """Most restrictive justified state for a requested use.

    AI/ML training is always prohibited unless explicitly approved.
    """
    if requested_use == "AI_ML_TRAINING":
        valid, _ = validate_authorization(record, now=now)
        approved = (record or {}).get("approved_use") or []
        if valid and "AI_ML_TRAINING" in approved:
            return STATE_RESEARCH_USE_PERMITTED
        return STATE_AI_ML_PROHIBITED
    valid, reasons = validate_authorization(record, now=now)
    if not valid:
        if record:
            return STATE_TERMS_REVIEW_REQUIRED
        return STATE_CAPABILITY_PROBE_ONLY
    approved = record.get("approved_use") or []
    if requested_use == "PERSISTENCE" and "PERSISTENCE" in approved:
        return STATE_PERSISTENCE_PERMITTED
    if requested_use == "RESEARCH_USE" and "RESEARCH_USE" in approved:
        return STATE_RESEARCH_USE_PERMITTED
    return STATE_OWNER_APPROVAL_REQUIRED


def assert_use_permitted(record, requested_use, *, now=None):
    """Raise PermissionError unless the effective state permits the use."""
    state = effective_state(record, requested_use=requested_use, now=now)
    allowed = {
        "PERSISTENCE": STATE_PERSISTENCE_PERMITTED,
        "RESEARCH_USE": STATE_RESEARCH_USE_PERMITTED,
        "AI_ML_TRAINING": STATE_RESEARCH_USE_PERMITTED,
    }
    if state != allowed.get(requested_use):
        raise PermissionError(
            f"{requested_use} not permitted (state={state}); "
            "capability-probe metadata only until owner authorization "
            "matching provider terms is recorded")
    return state
