"""Business service for explicit, non-live strategy definition workflows.

The TradingPolicyManager remains the single runtime registry and policy
persistence authority. This service validates requests before delegating to
its transactional persistence methods; it does not start execution.
"""
from __future__ import annotations

import re
from dataclasses import asdict
from datetime import datetime, timezone

from core.risk.trading_policy import (
    STRATEGY_STATUSES, StrategyDefinition, TradingPolicyManager,
)
from core.setup.strategy_key import (
    INSTITUTIONAL_PIPELINE_STRATEGY_ID, validate_strategy_id,
)

_SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
_SYMBOL = re.compile(r"^[A-Z0-9][A-Z0-9:._/-]{0,63}$")
_TIMEFRAME = re.compile(r"^[1-9][0-9]*(?:s|m|h|d|w)$")


class RegistryConflict(ValueError):
    """A stale or contradictory registry mutation that needs a refresh."""


class StrategyRegistryService:
    def __init__(self, manager: TradingPolicyManager, *, open_trades_provider=None,
                 runtime_symbols=None, runtime_timeframes=None):
        self.manager = manager
        self.open_trades_provider = open_trades_provider
        self.runtime_symbols = tuple(runtime_symbols or ())
        self.runtime_timeframes = tuple(runtime_timeframes or ())

    @staticmethod
    def _metadata(request):
        if not isinstance(request, dict):
            raise ValueError("expected a JSON strategy definition object")
        allowed = {"strategy_id", "name", "description", "strategy_type",
                   "strategy_version", "implementation_ref", "symbols",
                   "timeframes", "status", "expected_metadata_version"}
        extra = sorted(set(request) - allowed)
        if extra:
            raise ValueError("unsupported strategy fields: " + ", ".join(extra))
        strategy_id = validate_strategy_id(request.get("strategy_id"))
        name = request.get("name")
        version = request.get("strategy_version")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
            raise ValueError("name must contain 1 to 120 characters")
        if not isinstance(version, str) or not _SEMVER.fullmatch(version):
            raise ValueError("strategy_version must use semantic version syntax")
        if request.get("status") not in (None, "CONFIGURATION_REQUIRED", "RESEARCH_ONLY"):
            raise ValueError("registration cannot set an active or privileged status")
        symbols = StrategyDefinition._string_scope(request.get("symbols"), "symbols")
        for symbol in symbols:
            if not _SYMBOL.fullmatch(symbol) or symbol != symbol.upper():
                raise ValueError("symbols must be canonical uppercase instrument identifiers")
        timeframes = StrategyDefinition._string_scope(request.get("timeframes"), "timeframes")
        for timeframe in timeframes:
            if not _TIMEFRAME.fullmatch(timeframe):
                raise ValueError("timeframes must use supported units: s, m, h, d, w")
        description = request.get("description", "")
        strategy_type = request.get("strategy_type", "")
        implementation_ref = request.get("implementation_ref", "")
        if not all(isinstance(x, str) for x in (description, strategy_type, implementation_ref)):
            raise ValueError("description, strategy_type, and implementation_ref must be strings")
        if implementation_ref and not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", implementation_ref):
            raise ValueError("implementation_ref must be a safe repository-relative reference")
        if any(part == ".." for part in implementation_ref.split("/")):
            raise ValueError("implementation_ref must not traverse parent directories")
        return dict(strategy_id=strategy_id, name=name.strip(),
                    strategy_version=version, symbols=symbols,
                    timeframes=timeframes,
                    status=request.get("status") or "CONFIGURATION_REQUIRED",
                    description=description, strategy_type=strategy_type,
                    implementation_ref=implementation_ref)

    def register(self, request, *, actor="authenticated-local-operator"):
        values = self._metadata(request)
        key = values["strategy_id"]
        existing = None
        try:
            existing = self.manager.definition_for(key)
        except ValueError:
            pass
        if existing is not None:
            comparable = asdict(existing)
            for field in ("strategy_id", "name", "strategy_version", "symbols", "timeframes",
                          "description", "strategy_type", "implementation_ref"):
                actual = list(comparable[field]) if field in {"symbols", "timeframes"} else comparable[field]
                requested = list(values[field]) if field in {"symbols", "timeframes"} else values[field]
                if actual != requested:
                    raise RegistryConflict("strategy ID is already registered with different contents")
            return {"result": "ALREADY_REGISTERED", "definition": self.manager._definition_record(existing),
                    "metadata_version": existing.metadata_version,
                    "policy_version": existing.policy_version}
        definition = self.manager.register_definition(**values, source=actor)
        return {"result": "REGISTERED", "definition": self.manager._definition_record(definition),
                "metadata_version": definition.metadata_version,
                "policy_version": definition.policy_version}

    def update(self, strategy_id, request, *, actor="authenticated-local-operator"):
        key = validate_strategy_id(strategy_id)
        if not isinstance(request, dict):
            raise ValueError("expected JSON update object")
        expected = request.get("expected_metadata_version")
        if isinstance(expected, bool) or not isinstance(expected, int):
            raise ValueError("expected_metadata_version is required")
        current = self.manager.definition_for(key)
        if current.metadata_version != expected:
            raise RegistryConflict("stale metadata version; reload strategy before updating")
        allowed = {"strategy_id", "expected_metadata_version", "name", "strategy_version",
                   "symbols", "timeframes", "description", "strategy_type",
                   "implementation_ref"}
        unknown = sorted(set(request) - allowed)
        if unknown:
            raise ValueError("unsupported strategy update fields: " + ", ".join(unknown))
        changes = {k: v for k, v in request.items() if k in {
            "name", "strategy_version", "symbols", "timeframes", "description",
            "strategy_type", "implementation_ref"}}
        if not changes:
            raise ValueError("at least one supported metadata change is required")
        if set(changes) & {"symbols", "timeframes"}:
            trades = self.open_trades_provider() if self.open_trades_provider else None
            if trades is None:
                raise ValueError("scope update blocked: open-trade ownership cannot be verified")
            relevant = [t for t in trades if getattr(t, "strategy_id", None) == key
                        and str(getattr(t, "status", "")).upper() == "OPEN"]
            if relevant:
                raise ValueError("scope update blocked while strategy has open trades")
        if "strategy_version" not in changes:
            raise ValueError("metadata changes require a new semantic strategy_version")
        candidate = {"strategy_id": key, "name": current.name,
            "description": current.description, "strategy_type": current.strategy_type,
            "strategy_version": current.strategy_version,
            "implementation_ref": current.implementation_ref,
            "symbols": list(current.symbols), "timeframes": list(current.timeframes),
            "status": "CONFIGURATION_REQUIRED"}
        candidate.update(changes)
        validated = self._metadata(candidate)
        if validated["strategy_version"] == current.strategy_version:
            raise ValueError("metadata changes require a new unused semantic strategy_version")
        changes = {field: validated[field] for field in (
            "name", "strategy_version", "symbols", "timeframes", "description",
            "strategy_type", "implementation_ref")}
        changes.update({"expected_metadata_version": expected, "source": actor})
        return self.manager.update_definition(key, **changes)

    def transition(self, strategy_id, request, *, actor="authenticated-local-operator"):
        if not isinstance(request, dict):
            raise ValueError("expected JSON transition object")
        unknown = sorted(set(request) - {"strategy_id", "status", "expected_metadata_version"})
        if unknown:
            raise ValueError("unsupported transition fields: " + ", ".join(unknown))
        expected = request.get("expected_metadata_version")
        if isinstance(expected, bool) or not isinstance(expected, int):
            raise ValueError("expected_metadata_version is required")
        return self.manager.transition_status(
            strategy_id, request.get("status"), expected_metadata_version=expected,
            source=actor)

    def builtin_preview(self):
        key = INSTITUTIONAL_PIPELINE_STRATEGY_ID
        try:
            definition = self.manager.definition_for(key)
            registered = True
            current = self.manager._definition_record(definition)
        except ValueError:
            registered = False
            current = None
        policy_record = self.manager.snapshot().get("strategies", {}).get(key)
        policy_available = isinstance(policy_record, dict)
        policy = dict(policy_record) if policy_available else None
        open_trades = self.open_trades_provider() if self.open_trades_provider else None
        owned = None if open_trades is None else [
            {"trade_id": getattr(t, "trade_id", None), "status": getattr(t, "status", None),
             "strategy_version": getattr(t, "strategy_version", None)}
            for t in open_trades if getattr(t, "strategy_id", None) == key
        ]
        return {
            "strategy_id": key, "name": "InstitutionalPipeline",
            "policy_version": (definition.policy_version if registered else None),
            "strategy_version": None, "symbols": list(self.runtime_symbols),
            "timeframes": list(self.runtime_timeframes), "definition": current,
            "registered": registered, "policy_available": policy_available,
            "policy": policy, "legacy_policy_sha256": self.manager.snapshot().get("legacy_sha256"),
            "trade_ownership_evidence": owned,
            "open_trade_evidence": (None if owned is None else
                [trade for trade in owned if str(trade.get("status", "")).upper() == "OPEN"]),
            "historical_trade_count": (None if owned is None else len(owned)),
            "missing_information": [
                label for label, missing in (("semantic strategy version", True),
                    ("symbol scope", not bool(self.runtime_symbols)),
                    ("timeframe scope", not bool(self.runtime_timeframes)),
                    ("explicit selected R:R target", not policy_available)) if missing],
            "registration_safe": (not registered and bool(self.runtime_symbols)
                                   and bool(self.runtime_timeframes)
                                   and open_trades is not None
                                   and not any(str(t.get("status", "")).upper() == "OPEN"
                                               for t in (owned or []))),
            "execution_status_after_registration": "CONFIGURATION_REQUIRED",
            "preview_only": True,
        }

    def register_builtin(self, request, *, actor="authenticated-local-operator"):
        preview = self.builtin_preview()
        if not preview["registration_safe"]:
            raise RegistryConflict("built-in registration preview is incomplete or conflicted")
        payload = dict(request)
        if payload.get("strategy_id") != INSTITUTIONAL_PIPELINE_STRATEGY_ID:
            raise ValueError("built-in registration must use the verified existing identity")
        if payload.get("symbols") != list(self.runtime_symbols):
            raise ValueError("built-in registration scope must match the current preview")
        if payload.get("timeframes") != list(self.runtime_timeframes):
            raise ValueError("built-in registration scope must match the current preview")
        payload["status"] = "CONFIGURATION_REQUIRED"
        payload.pop("rr_denominator", None)
        payload.pop("policy", None)
        return self.register(payload, actor=actor)

    def audit_export(self):
        return self.manager.export_registry_audit()

    @staticmethod
    def audit_checkpoint(self):
        return TradingPolicyManager.checkpoint_registry_export(self.manager.export_registry_audit())

    @staticmethod
    def verify_export(payload, checkpoint=None):
        return TradingPolicyManager.verify_registry_export(payload, checkpoint=checkpoint)
