"""Runtime trading risk/exit policy authority.

Active fixed-target R:R is a selected strategy setting written as 0.5:N,
where N is an integer from 1 through 20.  The effective reward/risk multiple
is 2*N because the engine's geometry convention is reward distance divided
by initial risk distance.  Frozen historical OOS policy is separate.

Configuration-change audit events contain UTC timestamps. Persisted JSON is
canonicalized with sorted keys and explicit LF line endings, so identical
policy state produces identical bytes on every platform. (Timestamps make
separate audit histories distinct.)
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
import json
import math
import re
from pathlib import Path
import tempfile
from threading import RLock
from uuid import UUID, NAMESPACE_URL, uuid4, uuid5
from datetime import datetime, timezone
import base64
import hashlib


DEFAULT_RR_NUMERATOR = 0.5
DEFAULT_RR_DENOMINATOR = 20
DEFAULT_TRAILING_ENABLED = True
DEFAULT_TRAILING_ACTIVATION_R = 1.0
DEFAULT_TRAILING_DISTANCE_R = 0.5
DEFAULT_TRAILING_METHOD = "R_DISTANCE"
DEFAULT_TRAILING_STEP_R = 0.0
DEFAULT_AUTO_EXIT_ON_OPPOSITE_SIGNAL = True

SUPPORTED_TRAILING_METHODS = ("R_DISTANCE",)
STRATEGY_STATUSES = (
    "CONFIGURATION_REQUIRED", "REGISTERED", "BLOCKED", "DISABLED",
    "PAPER_READY", "RESEARCH_ONLY",
)
_STATUS_TRANSITIONS = {
    "CONFIGURATION_REQUIRED": {"REGISTERED", "BLOCKED", "DISABLED", "RESEARCH_ONLY"},
    "REGISTERED": {"CONFIGURATION_REQUIRED", "BLOCKED", "DISABLED", "RESEARCH_ONLY", "PAPER_READY"},
    "BLOCKED": {"CONFIGURATION_REQUIRED", "REGISTERED", "DISABLED", "RESEARCH_ONLY"},
    "DISABLED": {"CONFIGURATION_REQUIRED", "REGISTERED", "RESEARCH_ONLY"},
    "RESEARCH_ONLY": {"CONFIGURATION_REQUIRED", "REGISTERED", "BLOCKED", "DISABLED"},
    "PAPER_READY": {"CONFIGURATION_REQUIRED", "BLOCKED", "DISABLED", "RESEARCH_ONLY"},
}

_REPO_ROOT = Path(__file__).resolve().parents[2]

# The persisted operator policy lives at a repo-anchored path, never a
# CWD-relative one: the trading policy is a safety authority, and a
# process started from another working directory must load the SAME
# operator policy (or compiled defaults when absent) -- never a
# stranger file that happens to share the relative path, and never an
# accidental fresh default that silently drops overrides.
_POLICY_PATH = _REPO_ROOT / "data" / "runtime" / "risk_policy_overrides.json"


@dataclass(frozen=True, slots=True)
class TradingPolicy:
    rr_numerator: float = DEFAULT_RR_NUMERATOR
    rr_denominator: int = DEFAULT_RR_DENOMINATOR
    trailing_enabled: bool = DEFAULT_TRAILING_ENABLED
    trailing_activation_r: float = DEFAULT_TRAILING_ACTIVATION_R
    trailing_distance_r: float = DEFAULT_TRAILING_DISTANCE_R
    trailing_method: str = DEFAULT_TRAILING_METHOD
    trailing_step_r: float = DEFAULT_TRAILING_STEP_R
    auto_exit_on_opposite_signal: bool = DEFAULT_AUTO_EXIT_ON_OPPOSITE_SIGNAL

    def validate(self) -> "TradingPolicy":
        import math

        vals = (self.rr_numerator, self.trailing_activation_r,
                self.trailing_distance_r, self.trailing_step_r)
        if not all(math.isfinite(float(v)) for v in vals):
            raise ValueError("trading policy values must be finite")
        if isinstance(self.rr_numerator, bool) or float(self.rr_numerator) != 0.5:
            raise ValueError("active R:R numerator must equal exactly 0.5")
        if (isinstance(self.rr_denominator, bool)
                or not isinstance(self.rr_denominator, int)
                or not 1 <= self.rr_denominator <= 20):
            raise ValueError("active R:R denominator must be a whole number from 1 through 20")
        if float(self.trailing_activation_r) <= 0.0:
            raise ValueError("trailing activation R must be positive")
        if float(self.trailing_distance_r) <= 0.0:
            raise ValueError("trailing distance R must be positive")
        method = str(self.trailing_method or "").strip().upper()
        if method not in SUPPORTED_TRAILING_METHODS:
            raise ValueError(
                "unsupported trailing method %r (supported: %s)"
                % (self.trailing_method, ", ".join(SUPPORTED_TRAILING_METHODS))
            )
        if float(self.trailing_step_r) < 0.0:
            raise ValueError("trailing step R cannot be negative")
        if not isinstance(self.trailing_enabled, bool):
            raise ValueError("trailing_enabled must be boolean")
        if not isinstance(self.auto_exit_on_opposite_signal, bool):
            raise ValueError("auto_exit_on_opposite_signal must be boolean")
        return self

    @property
    def effective_reward_risk(self) -> float:
        return float(self.rr_denominator) / float(self.rr_numerator)


@dataclass(frozen=True, slots=True)
class LiveCompatibilityPolicy:
    """Legacy symbol-scoped settings retained for the existing live route.

    The active strategy-selected R:R policy is intentionally not consulted
    here. This view is reconstructed from the preserved pre-strategy policy
    evidence and is read-only.
    """

    management: TradingPolicy
    min_rr: float
    max_rr: float


@dataclass(frozen=True, slots=True)
class CapturedTradingPolicy:
    """One immutable in-process policy capture for a PAPER candle.

    ``capture_id`` is an opaque linkage value, not a digest or a claim of
    reproducible identity. The effective values are carried separately.
    """

    capture_id: str
    strategy_id: str
    symbol: str
    policy: TradingPolicy
    strategy_version: str = ""
    policy_version: int = 1
    metadata_version: int = 1


@dataclass(frozen=True, slots=True)
class StrategyDefinition:
    """Explicit metadata binding a stable strategy ID to its policy scope.

    ``status`` is descriptive metadata in this phase; it is not an execution
    grant. Strategy identity is never inferred from name, symbol or timeframe.
    """

    strategy_id: str
    name: str
    strategy_version: str
    symbols: tuple[str, ...]
    timeframes: tuple[str, ...]
    status: str
    created_at_utc: str
    updated_at_utc: str
    metadata_version: int = 1
    policy_version: int = 1
    description: str = ""
    strategy_type: str = ""
    implementation_ref: str = ""

    @staticmethod
    def build(*, strategy_id, name, strategy_version, symbols, timeframes,
              status, timestamp_utc, metadata_version=1, policy_version=1,
              description="", strategy_type="", implementation_ref=""):
        key = TradingPolicyManager._strategy_key(strategy_id)
        if not all(isinstance(value, str) for value in (name, strategy_version, status)):
            raise ValueError("strategy name, version, and status must be strings")
        name = name.strip()
        version = strategy_version.strip()
        status = status.strip()
        if status == "DRAFT":
            status = "CONFIGURATION_REQUIRED"
        if not name or not version or not status:
            raise ValueError("strategy name, version, and status are required")
        if status not in STRATEGY_STATUSES:
            raise ValueError("unsupported strategy status")
        for field_name, value in (("description", description),
                                  ("strategy_type", strategy_type),
                                  ("implementation_ref", implementation_ref)):
            if not isinstance(value, str):
                raise ValueError("%s must be a string" % field_name)
        if len(description) > 2000 or len(implementation_ref) > 500:
            raise ValueError("strategy metadata exceeds supported length")
        if implementation_ref and ("\n" in implementation_ref or "\\" in implementation_ref):
            raise ValueError("implementation_ref must be a repository-relative reference")
        try:
            created = datetime.fromisoformat(str(timestamp_utc).replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise ValueError("strategy creation timestamp must be ISO-8601") from exc
        if created.tzinfo is None or created.utcoffset() != timezone.utc.utcoffset(created):
            raise ValueError("strategy creation timestamp must be UTC")
        symbol_values = tuple(sorted({TradingPolicyManager._key(value)
                                      for value in StrategyDefinition._string_scope(
                                          symbols, "symbols")}))
        timeframe_values = tuple(sorted({value.casefold()
                                         for value in StrategyDefinition._string_scope(
                                             timeframes, "timeframes")}))
        for field_name, value in (("metadata_version", metadata_version),
                                  ("policy_version", policy_version)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError("%s must be a positive integer" % field_name)
        if not all(symbol_values):
            raise ValueError("symbols must contain canonical non-empty symbols")
        return StrategyDefinition(
            strategy_id=key, name=name, strategy_version=version,
            symbols=symbol_values, timeframes=timeframe_values, status=status,
            created_at_utc=timestamp_utc, updated_at_utc=timestamp_utc,
            metadata_version=metadata_version, policy_version=policy_version,
            description=description.strip(), strategy_type=strategy_type.strip(),
            implementation_ref=implementation_ref.strip(),
        )

    @staticmethod
    def _string_scope(values, field_name):
        if isinstance(values, (str, bytes)) or not isinstance(values, (list, tuple, set)):
            raise ValueError("%s must be a non-empty list of strings" % field_name)
        result = []
        for value in values:
            if not isinstance(value, str) or not value.strip():
                raise ValueError("%s entries must be non-empty strings" % field_name)
            item = value.strip()
            if item not in result:
                result.append(item)
        if not result:
            raise ValueError("%s must not be empty" % field_name)
        return tuple(sorted(result))


def policy_for_context(strategy_id: str, context=None) -> TradingPolicy:
    """Resolve the candle-captured policy, or the manager value outside PAPER.

    A captured PAPER value is authoritative for the complete candle. A caller
    cannot silently substitute a different strategy's capture.
    """
    key = TradingPolicyManager._strategy_key(strategy_id)
    capture = getattr(context, "policy_capture", None) if context is not None else None
    if capture is not None:
        if capture.strategy_id != key:
            raise ValueError("captured policy strategy identity mismatch")
        return capture.policy.validate()
    return _manager.get(key)


class TradingPolicyManager:
    """Thread-safe global default and stable strategy-specific policies."""

    def __init__(self, path: Path | str = _POLICY_PATH):
        self.path = Path(path)
        self._lock = RLock()
        self._global = TradingPolicy().validate()
        self._overrides: dict[str, TradingPolicy] = {}
        # These are definitions created under the explicit new-strategy
        # default contract. Older definitions are never inferred into this
        # set during migration, so legacy missing targets remain blocked.
        self._global_default_strategy_ids: set[str] = set()
        self._registered: set[str] = set()
        self._legacy_bytes: bytes | None = None
        self._legacy_payload: dict | None = None
        self._audit: list[dict] = []
        self._definitions: dict[str, StrategyDefinition] = {}
        self._definition_versions: dict[str, list[dict]] = {}
        self._registry_audit: list[dict] = []
        self._registry_id = str(uuid5(NAMESPACE_URL, str(self.path.resolve())))
        self._load()

    @staticmethod
    def _key(symbol: str | None) -> str:
        """Normalize formatting variants without conflating instruments.

        Separators commonly used in the same venue symbol (BTC-USD,
        BTC/USD, BTC_USD, BTCUSD) are formatting, not identity. Quote
        assets and venue prefixes remain significant: ETHUSD is NOT
        silently aliased to ETHUSDT, and DELTA:BTCUSD remains distinct.
        """
        raw = str(symbol or "").strip().upper()
        return re.sub(r"[\s/_-]+", "", raw)

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw_bytes = self.path.read_bytes()
            raw = json.loads(raw_bytes.decode("utf-8"))
            schema_version = raw.get("schema_version")
            if schema_version not in {2, 3, 4, 5}:
                # Preserve legacy bytes but never reinterpret min/max bounds as
                # a selected strategy target. Active strategy lookup remains
                # blocked until an explicit strategy selection is recorded.
                self._legacy_bytes = raw_bytes
                self._legacy_payload = raw
                legacy_global = raw.get("global", {})
                if isinstance(legacy_global, dict):
                    management_fields = {
                        key: legacy_global[key]
                        for key in (
                            "trailing_enabled", "trailing_activation_r",
                            "trailing_distance_r", "trailing_method",
                            "trailing_step_r", "auto_exit_on_opposite_signal",
                        ) if key in legacy_global
                    }
                    try:
                        self._global = TradingPolicy(**management_fields).validate()
                    except (TypeError, ValueError) as exc:
                        raise ValueError("invalid legacy non-R:R policy settings: %s" % exc) from exc
                return
            default = raw.get("global_default", {})
            self._global = TradingPolicy(**dict(default)).validate()
            loaded = {}
            registered = set()
            for strategy_id, values in sorted(raw.get("strategies", {}).items()):
                key = self._strategy_key(strategy_id)
                if key in registered:
                    raise ValueError("duplicate strategy IDs after normalization")
                registered.add(key)
                if values is not None:
                    loaded[key] = TradingPolicy(**dict(values)).validate()
            self._overrides = loaded
            self._registered = registered
            self._audit = list(raw.get("audit", []))
            stored_registry_id = raw.get("registry_id")
            if stored_registry_id is not None:
                try:
                    self._registry_id = str(UUID(stored_registry_id))
                except (TypeError, ValueError, AttributeError) as exc:
                    raise ValueError("registry ID is invalid") from exc
            self._definitions = {}
            if schema_version in {3, 4, 5}:
                definitions = raw.get("definitions", {})
                if not isinstance(definitions, dict):
                    raise ValueError("strategy definitions must be an object")
                for strategy_id, record in sorted(definitions.items()):
                    key = self._strategy_key(strategy_id)
                    if not isinstance(record, dict):
                        raise ValueError("strategy definition must be an object")
                    definition = StrategyDefinition.build(
                        strategy_id=key,
                        name=record.get("name"),
                        strategy_version=record.get("strategy_version"),
                        symbols=record.get("symbols"),
                        timeframes=record.get("timeframes"),
                        status=record.get("status"),
                        timestamp_utc=record.get("created_at_utc"),
                        metadata_version=record.get("metadata_version", 1),
                        policy_version=record.get("policy_version", 1),
                        description=record.get("description", ""),
                        strategy_type=record.get("strategy_type", ""),
                        implementation_ref=record.get("implementation_ref", ""),
                    )
                    updated = str(record.get("updated_at_utc") or "")
                    try:
                        updated_dt = datetime.fromisoformat(updated.replace("Z", "+00:00"))
                    except ValueError as exc:
                        raise ValueError("strategy definition update timestamp is invalid") from exc
                    if (updated_dt.tzinfo is None or
                            updated_dt.utcoffset() != timezone.utc.utcoffset(updated_dt)):
                        raise ValueError("strategy definition update timestamp must be UTC")
                    definition = StrategyDefinition(
                        **{**asdict(definition), "updated_at_utc": updated}
                    )
                    if key in self._definitions:
                        raise ValueError("duplicate strategy definition")
                    self._definitions[key] = definition
                if not set(self._definitions).issubset(self._registered):
                    raise ValueError("strategy definitions and registration records disagree")
                if "registry_audit" not in raw:
                    raise ValueError("schema 3 requires registry audit history")
                self._registry_audit = list(raw["registry_audit"])
                self._validate_registry_audit(self._registry_audit)
                registered_by_audit = {
                    record["strategy_id"] for record in self._registry_audit
                    if record.get("operation") == "REGISTER_DEFINITION"
                }
                if not set(self._definitions).issubset(registered_by_audit):
                    raise ValueError("strategy registry audit is missing a definition event")
                self._definition_versions = {
                    key: list(values) for key, values in raw.get("definition_versions", {}).items()
                }
                if schema_version == 3:
                    for key, definition in self._definitions.items():
                        self._definition_versions[key] = [{
                            "version_id": self._definition_version_id(definition),
                            "definition": self._definition_record(definition),
                        }]
                if schema_version in {4, 5}:
                    for key, definition in self._definitions.items():
                        versions = self._definition_versions.get(key, [])
                        if (not versions or
                                versions[-1].get("definition") != self._definition_record(definition)):
                            raise ValueError("current definition does not match immutable version history")
                if schema_version == 5:
                    raw_default_ids = raw.get("global_default_strategy_ids")
                    if not isinstance(raw_default_ids, list):
                        raise ValueError("global default strategy IDs must be a list")
                    defaults = [self._strategy_key(value) for value in raw_default_ids]
                    if len(defaults) != len(set(defaults)):
                        raise ValueError("duplicate global default strategy IDs")
                    if not set(defaults).issubset(self._definitions):
                        raise ValueError("global default strategy IDs require registered definitions")
                    self._global_default_strategy_ids = set(defaults)
            evidence = raw.get("legacy_evidence")
            if evidence:
                raw_b64 = evidence.get("original_bytes_base64", "")
                self._legacy_bytes = base64.b64decode(raw_b64, validate=True)
                expected = evidence.get("sha256")
                if hashlib.sha256(self._legacy_bytes).hexdigest() != expected:
                    raise ValueError("legacy policy evidence hash mismatch")
                self._legacy_payload = json.loads(self._legacy_bytes.decode("utf-8"))
            if "strat_00000000000000000000000000000001" in self._global_default_strategy_ids:
                raise ValueError("built-in strategy cannot inherit a global target")
        except Exception as exc:
            raise ValueError("invalid persisted trading policy: %s" % exc) from exc

    @staticmethod
    def _strategy_key(strategy_id: str | None) -> str:
        """Require an explicit stable ID, separate from entry mode/display name."""
        value = str(strategy_id or "").strip()
        if not re.fullmatch(r"strat_[0-9a-f]{32}", value):
            raise ValueError("strategy_id must be a stable strat_<32 lowercase hex> identifier")
        return value

    @staticmethod
    def _definition_record(definition):
        record = asdict(definition)
        # Policy version is an independent immutable timeline and is deliberately
        # excluded from the definition-version payload.
        record.pop("policy_version", None)
        record["symbols"] = list(definition.symbols)
        record["timeframes"] = list(definition.timeframes)
        return record

    @staticmethod
    def _definition_version_id(definition):
        return "%s#metadata-%d" % (definition.strategy_id,
                                     definition.metadata_version)

    def _persist(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 5,
            "registry_id": self._registry_id,
            "global_default": asdict(self._global),
            "global_default_strategy_ids": sorted(self._global_default_strategy_ids),
            "strategies": {key: asdict(self._overrides[key])
                            for key in sorted(self._overrides)},
            "audit": list(getattr(self, "_audit", [])),
            "definitions": {
                key: {**asdict(definition),
                      "symbols": list(definition.symbols),
                      "timeframes": list(definition.timeframes)}
                for key, definition in sorted(self._definitions.items())
            },
            "registry_audit": list(self._registry_audit),
            "definition_versions": self._definition_versions,
        }
        payload["strategies"].update({key: None for key in self._registered
                                      if key not in self._overrides})
        payload["migration_required"] = bool(self._legacy_bytes is not None)
        if self._legacy_bytes is not None:
            payload["legacy_evidence"] = {
                "sha256": hashlib.sha256(self._legacy_bytes).hexdigest(),
                "original_bytes_base64": base64.b64encode(self._legacy_bytes).decode("ascii"),
            }
        data = json.dumps(payload, sort_keys=True, indent=2) + "\n"
        fd, name = tempfile.mkstemp(prefix="risk_policy.", suffix=".tmp", dir=str(self.path.parent))
        try:
            # newline="\n" is deliberate: with text-mode translation a save on
            # Windows rewrites the file with CRLF and drifts it away from its
            # recorded Phase131 pin (LF).  Persistence must be byte-identical
            # on every platform for the same policy state.
            with open(fd, "w", encoding="utf-8", newline="\n", closefd=True) as fh:
                fh.write(data)
                fh.flush()
            Path(name).replace(self.path)
        finally:
            try:
                Path(name).unlink()
            except FileNotFoundError:
                pass

    @staticmethod
    def _audit_hash(payload: dict) -> str:
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False, allow_nan=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @classmethod
    def _validate_registry_audit(cls, records: list[dict]) -> None:
        if not isinstance(records, list):
            raise ValueError("registry audit must be a list")
        previous = "0" * 64
        event_ids = set()
        for sequence, record in enumerate(records, 1):
            if not isinstance(record, dict):
                raise ValueError("registry audit record must be an object")
            if record.get("sequence") != sequence or record.get("previous_hash") != previous:
                raise ValueError("strategy registry audit sequence or chain is invalid")
            try:
                TradingPolicyManager._strategy_key(record.get("strategy_id"))
            except (TypeError, ValueError) as exc:
                raise ValueError("strategy registry audit identity is invalid") from exc
            if (not isinstance(record.get("event_id"), str) or not record["event_id"]
                    or not isinstance(record.get("source"), str) or not record["source"]
                    or not isinstance(record.get("timestamp_utc"), str)
                    or record.get("operation") not in {
                        "REGISTER_DEFINITION", "UPDATE_METADATA", "SET_POLICY", "RESET_POLICY",
                        "STATUS_TRANSITION", "SCOPE_REASSIGNMENT", "CREATE_DEFINITION_VERSION"
                    }):
                raise ValueError("strategy registry audit metadata is incomplete")
            if record["event_id"] in event_ids:
                raise ValueError("strategy registry audit event ID is duplicated")
            event_ids.add(record["event_id"])
            expected = record.get("event_hash")
            payload = {key: value for key, value in record.items() if key != "event_hash"}
            if not isinstance(expected, str) or cls._audit_hash(payload) != expected:
                raise ValueError("strategy registry audit hash is invalid")
            previous = expected

    def _append_registry_audit(self, event: dict) -> None:
        previous = (self._registry_audit[-1]["event_hash"]
                    if self._registry_audit else "0" * 64)
        payload = {
            "event_version": 1,
            "actor_id": str(event.get("source") or "unknown-operator"),
            "sequence": len(self._registry_audit) + 1,
            "previous_hash": previous,
            **event,
        }
        payload["event_hash"] = self._audit_hash(payload)
        self._registry_audit.append(payload)

    def register_definition(
        self, *, strategy_id: str, name: str, strategy_version: str,
        symbols, timeframes, status: str, denominator: int | None = None,
        policy: TradingPolicy | None = None, description: str = "",
        strategy_type: str = "", implementation_ref: str = "",
        source: str = "explicit-registry-registration",
    ) -> StrategyDefinition:
        """Register complete metadata explicitly; never infer it from a runtime ID.

        A genuinely new definition may use the approved global 0.5:20 default.
        The known built-in definition cannot migrate from legacy bounds without
        an explicit selected denominator/policy.
        """
        key = self._strategy_key(strategy_id)
        from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID
        with self._lock:
            if key in self._definitions:
                raise ValueError("strategy definition already exists")
            now = datetime.now(timezone.utc).isoformat()
            if status not in {"CONFIGURATION_REQUIRED", "REGISTERED", "RESEARCH_ONLY", "BLOCKED", "DISABLED", "DRAFT"}:
                raise ValueError("registration must use a non-active lifecycle status")
            # The built-in ID represents an existing frozen/wired strategy,
            # not a newly created strategy. Never grant it the new-strategy
            # default during registration; its target must be explicitly set.
            legacy_builtin = key == INSTITUTIONAL_PIPELINE_STRATEGY_ID
            if (legacy_builtin and denominator is None and policy is None):
                status = "CONFIGURATION_REQUIRED"
            elif status == "DRAFT":
                status = "CONFIGURATION_REQUIRED"
            definition = StrategyDefinition.build(
                strategy_id=key, name=name, strategy_version=strategy_version,
                symbols=symbols, timeframes=timeframes, status=status,
                timestamp_utc=now, description=description,
                strategy_type=strategy_type, implementation_ref=implementation_ref,
            )
            if policy is not None and denominator is not None:
                raise ValueError("provide either a complete policy or denominator, not both")
            if policy is not None:
                selected = policy.validate()
            elif denominator is not None:
                fields = asdict(self._overrides.get(key, self._global))
                fields["rr_numerator"] = DEFAULT_RR_NUMERATOR
                fields["rr_denominator"] = denominator
                selected = TradingPolicy(**fields).validate()
            elif legacy_builtin and key not in self._overrides:
                selected = None
            else:
                selected = self._overrides.get(key, self._global).validate()

            was_registered = key in self._registered
            previous_policy = self._overrides.get(key)
            previous_definition = self._definitions.get(key)
            previous_audit = list(self._audit)
            previous_registry_audit = list(self._registry_audit)
            previous_default_ids = set(self._global_default_strategy_ids)
            self._definitions[key] = definition
            self._definition_versions.setdefault(key, []).append({
                "version_id": self._definition_version_id(definition),
                "definition": self._definition_record(definition),
            })
            self._registered.add(key)
            # Newly registered definitions use the global default when they
            # have no strategy override. The legacy built-in identity is
            # intentionally excluded so old bounds never become a target.
            if legacy_builtin:
                self._global_default_strategy_ids.discard(key)
            else:
                self._global_default_strategy_ids.add(key)
            if policy is not None or denominator is not None or key in self._overrides:
                self._overrides[key] = selected
            else:
                self._overrides.pop(key, None)
            legacy = self._legacy_bytes is not None
            self._audit.append({
                "strategy_id": key, "operation": "REGISTER_DEFINITION",
                "previous": None, "new": asdict(selected) if selected is not None else None, "source": source,
                "timestamp_utc": now, "validation": "accepted",
            })
            self._append_registry_audit({
                "event_id": str(uuid4()), "strategy_id": key,
                "operation": "REGISTER_DEFINITION", "source": str(source),
                "timestamp_utc": now, "metadata_version": 1,
                "policy_version": 1, "policy": asdict(selected) if selected is not None else None,
                "policy_source": ("STRATEGY_OVERRIDE" if key in self._overrides
                                  else "GLOBAL_DEFAULT" if key in self._global_default_strategy_ids
                                  else "UNCONFIGURED"),
                "definition": {**asdict(definition),
                               "symbols": list(definition.symbols),
                               "timeframes": list(definition.timeframes)},
                "legacy_evidence_present": legacy,
            })
            try:
                self._persist()
            except BaseException:
                self._definitions.pop(key, None)
                self._definition_versions.pop(key, None)
                if previous_definition is not None:
                    self._definitions[key] = previous_definition
                if previous_policy is None:
                    self._overrides.pop(key, None)
                else:
                    self._overrides[key] = previous_policy
                if not was_registered:
                    self._registered.discard(key)
                self._audit = previous_audit
                self._registry_audit = previous_registry_audit
                self._global_default_strategy_ids = previous_default_ids
                raise
            return definition

    def update_definition(self, strategy_id: str, *, source: str = "explicit-registry-update",
                          expected_metadata_version=None, **changes) -> StrategyDefinition:
        key = self._strategy_key(strategy_id)
        allowed = {"name", "strategy_version", "symbols", "timeframes",
                   "description", "strategy_type", "implementation_ref"}
        unknown = set(changes) - allowed
        if unknown or not changes:
            raise ValueError("metadata update must contain supported fields only")
        with self._lock:
            previous = self._definitions.get(key)
            if previous is None:
                raise ValueError("strategy definition is not registered")
            if (expected_metadata_version is not None and
                    expected_metadata_version != previous.metadata_version):
                raise ValueError("stale metadata version; reload strategy before updating")
            values = asdict(previous)
            values.update(changes)
            now = datetime.now(timezone.utc).isoformat()
            definition = StrategyDefinition.build(
                strategy_id=key, name=values["name"],
                strategy_version=values["strategy_version"],
                symbols=values["symbols"], timeframes=values["timeframes"],
                status=("CONFIGURATION_REQUIRED" if previous.status == "PAPER_READY"
                        else values["status"]), timestamp_utc=previous.created_at_utc,
                metadata_version=previous.metadata_version + 1,
                policy_version=previous.policy_version,
                description=values.get("description", ""),
                strategy_type=values.get("strategy_type", ""),
                implementation_ref=values.get("implementation_ref", ""),
            )
            definition = StrategyDefinition(
                **{**asdict(definition), "updated_at_utc": now}
            )
            old_audit = list(self._registry_audit)
            old_compat_audit = list(self._audit)
            if any(item.get("definition", {}).get("strategy_version") == definition.strategy_version
                   for item in self._definition_versions.get(key, [])):
                raise ValueError("definition version already exists; choose a new strategy_version")
            self._definitions[key] = definition
            versions = self._definition_versions.setdefault(key, [])
            versions.append({"version_id": self._definition_version_id(definition),
                             "definition": self._definition_record(definition)})
            self._append_registry_audit({
                "event_id": str(uuid4()), "strategy_id": key,
                "operation": "CREATE_DEFINITION_VERSION", "source": str(source),
                "timestamp_utc": now,
                "previous_metadata_version": previous.metadata_version,
                "metadata_version": definition.metadata_version,
                "policy_version": definition.policy_version,
                "previous": asdict(previous), "new": asdict(definition),
            })
            self._audit.append({"strategy_id": key, "operation": "UPDATE_METADATA",
                                "source": source, "timestamp_utc": now,
                                "validation": "accepted"})
            try:
                self._persist()
            except BaseException:
                self._definitions[key] = previous
                self._definition_versions[key].pop()
                self._registry_audit = old_audit
                self._audit = old_compat_audit
                raise
            return definition

    def list_definitions(self):
        with self._lock:
            return [self._definition_record(item)
                    for _, item in sorted(self._definitions.items())]

    def definition_versions(self, strategy_id):
        key = self._strategy_key(strategy_id)
        with self._lock:
            return [dict(item) for item in self._definition_versions.get(key, [])]

    def transition_status(self, strategy_id, status, *, expected_metadata_version,
                          source="authenticated-local-api"):
        key = self._strategy_key(strategy_id)
        if status not in STRATEGY_STATUSES:
            raise ValueError("unsupported strategy status")
        with self._lock:
            previous = self._definitions.get(key)
            if previous is None:
                raise ValueError("strategy definition is not registered")
            if previous.metadata_version != expected_metadata_version:
                raise ValueError("stale metadata version; reload strategy before updating")
            if status not in _STATUS_TRANSITIONS.get(previous.status, set()):
                raise ValueError("illegal strategy status transition")
            if status in {"REGISTERED", "PAPER_READY"}:
                if key in self._overrides:
                    self._overrides[key].validate()
                elif key not in self._global_default_strategy_ids:
                    raise ValueError("configured status requires an explicit strategy policy or an approved new-strategy default")
                else:
                    self._global.validate()
            now = datetime.now(timezone.utc).isoformat()
            updated = StrategyDefinition(**{**asdict(previous), "status": status,
                "metadata_version": previous.metadata_version + 1,
                "updated_at_utc": now})
            audit_before = list(self._registry_audit)
            compat_before = list(self._audit)
            versions = self._definition_versions[key]
            updated_record = self._definition_record(updated)
            versions.append({"version_id": self._definition_version_id(updated),
                             "definition": updated_record})
            self._definitions[key] = updated
            self._append_registry_audit({"event_id": str(uuid4()),
                "strategy_id": key, "operation": "STATUS_TRANSITION",
                "source": str(source), "timestamp_utc": now,
                "previous_status": previous.status, "new_status": status,
                "previous_metadata_version": previous.metadata_version,
                "metadata_version": updated.metadata_version})
            self._audit.append({"strategy_id": key, "operation": "STATUS_TRANSITION",
                "source": str(source), "timestamp_utc": now, "validation": "accepted"})
            try:
                self._persist()
            except BaseException:
                versions.pop()
                self._definitions[key] = previous
                self._registry_audit = audit_before
                self._audit = compat_before
                raise
            return updated

    @staticmethod
    def verify_registry_audit(records):
        try:
            TradingPolicyManager._validate_registry_audit(records)
        except (TypeError, ValueError) as exc:
            return {"valid": False, "reason": str(exc), "event_count": len(records) if isinstance(records, list) else None}
        return {"valid": True, "reason": "chain structurally valid; no external trust anchor", "event_count": len(records)}

    def export_registry_audit(self):
        with self._lock:
            events = list(self._registry_audit)
            envelope = {"format": "quantengine-strategy-audit-v1",
                        "registry_id": self._registry_id,
                        "event_count": len(events),
                        "terminal_hash": (events[-1]["event_hash"] if events else "0" * 64),
                        "events": events}
            envelope["export_sha256"] = self._audit_hash(envelope)
            return envelope

    @staticmethod
    def checkpoint_registry_export(export):
        result = TradingPolicyManager.verify_registry_export(export)
        if not result.get("valid"):
            raise ValueError("cannot checkpoint an invalid audit export")
        checkpoint = {"format": "quantengine-strategy-audit-checkpoint-v1",
            "registry_id": export["registry_id"],
            "event_count": export["event_count"],
            "terminal_hash": export["terminal_hash"]}
        checkpoint["checkpoint_sha256"] = TradingPolicyManager._audit_hash(checkpoint)
        return checkpoint

    @staticmethod
    def verify_registry_export(export, checkpoint=None):
        if not isinstance(export, dict) or export.get("format") != "quantengine-strategy-audit-v1":
            return {"valid": False, "reason": "unsupported audit export format"}
        try:
            UUID(export.get("registry_id"))
        except (TypeError, ValueError, AttributeError):
            return {"valid": False, "reason": "audit export registry ID is invalid"}
        claimed = export.get("export_sha256")
        payload = {key: value for key, value in export.items() if key != "export_sha256"}
        if not isinstance(claimed, str) or TradingPolicyManager._audit_hash(payload) != claimed:
            return {"valid": False, "reason": "audit export digest mismatch"}
        events = export.get("events")
        if not isinstance(events, list) or export.get("event_count") != len(events):
            return {"valid": False, "reason": "audit export event count mismatch or truncation"}
        terminal = events[-1].get("event_hash") if events else "0" * 64
        if export.get("terminal_hash") != terminal:
            return {"valid": False, "reason": "audit export terminal checkpoint mismatch"}
        result = TradingPolicyManager.verify_registry_audit(events)
        if not result.get("valid"):
            return result
        if checkpoint is not None:
            if not isinstance(checkpoint, dict) or checkpoint.get("format") != "quantengine-strategy-audit-checkpoint-v1":
                return {"valid": False, "reason": "unsupported checkpoint format"}
            checkpoint_payload = {key: value for key, value in checkpoint.items()
                                  if key != "checkpoint_sha256"}
            if checkpoint.get("checkpoint_sha256") != TradingPolicyManager._audit_hash(checkpoint_payload):
                return {"valid": False, "reason": "checkpoint digest mismatch"}
            if (checkpoint.get("registry_id") != export.get("registry_id")
                    or checkpoint.get("event_count") != export.get("event_count")
                    or checkpoint.get("terminal_hash") != export.get("terminal_hash")):
                return {"valid": False, "reason": "audit export does not match preserved checkpoint"}
        return result

    def get(self, strategy_id: str | None = None) -> TradingPolicy:
        with self._lock:
            key = self._strategy_key(strategy_id)
            if key not in self._definitions:
                raise ValueError("explicit strategy definition is required")
            if (self._definitions[key].status == "CONFIGURATION_REQUIRED"
                    and key not in self._overrides
                    and key not in self._global_default_strategy_ids):
                raise ValueError("an explicit strategy R:R selection is required")
            if self._definitions[key].status in {"BLOCKED", "DISABLED"}:
                raise ValueError("strategy is blocked from policy use")
            if key in self._overrides:
                return self._overrides[key]
            if key in self._global_default_strategy_ids:
                return self._global.validate()
            from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID
            if (self._legacy_bytes is not None
                    and key == INSTITUTIONAL_PIPELINE_STRATEGY_ID):
                raise ValueError(
                    "legacy R:R bounds do not select a strategy target; "
                    "an explicit strategy setting is required"
                )
            raise ValueError("an explicit strategy R:R selection is required")

    def definition_for(self, strategy_id: str | None = None) -> StrategyDefinition:
        key = self._strategy_key(strategy_id)
        with self._lock:
            definition = self._definitions.get(key)
            if definition is None:
                raise ValueError("explicit strategy definition is required")
            return definition

    def live_compatibility_policy(self, symbol: str | None = None) -> LiveCompatibilityPolicy:
        """Return the old symbol/global policy view for non-dry-run routing.

        Live broker admission predates strategy-specific R:R. Keep its
        symbol-scoped bounds and management settings sourced from the
        preserved legacy payload, without resolving or mutating a strategy
        override. The historical 6.0 live minimum is retained here only as
        the pre-existing live admission bound; active PAPER/research policy
        continues to use ``get(strategy_id)``.
        """
        from config import risk_settings

        symbol_key = self._key(symbol)
        with self._lock:
            payload = self._legacy_payload if isinstance(self._legacy_payload, dict) else {}
            global_values = payload.get("global", {})
            instruments = payload.get("instruments", {})
            if not isinstance(global_values, dict):
                global_values = {}
            if not isinstance(instruments, dict):
                instruments = {}
            instrument_values = next(
                (value for key, value in instruments.items()
                 if self._key(key) == symbol_key and isinstance(value, dict)),
                None,
            )
            # The old manager selected a complete instrument policy when one
            # existed; it did not field-merge that record over global values.
            # Preserve that fallback/override behavior with dataclass defaults
            # supplying fields omitted by a symbol override.
            merged = dict(
                instrument_values if instrument_values is not None
                else global_values
            )

            rr_min = float(merged.get(
                "min_rr", risk_settings.TRADING_MIN_RISK_REWARD
            ))
            rr_max = float(merged.get(
                "max_rr", risk_settings.TRADING_MAX_RISK_REWARD
            ))
            rr_min = max(rr_min, float(risk_settings.TRADING_MIN_RISK_REWARD))
            if (not math.isfinite(rr_min) or not math.isfinite(rr_max)
                    or rr_min > rr_max
                    or rr_max > float(risk_settings.TRADING_MAX_RISK_REWARD)):
                raise ValueError("invalid preserved live symbol R:R bounds")

            management_names = {
                "trailing_enabled", "trailing_activation_r",
                "trailing_distance_r", "trailing_method", "trailing_step_r",
                "auto_exit_on_opposite_signal",
            }
            management_values = {
                name: merged[name] for name in management_names if name in merged
            }
            management = TradingPolicy(**management_values).validate()
            return LiveCompatibilityPolicy(
                management=management, min_rr=rr_min, max_rr=rr_max
            )

    def capture(self, strategy_id: str | None = None,
                symbol: str | None = None,
                timeframe: str | None = None) -> CapturedTradingPolicy:
        """Capture one immutable effective policy for a stable strategy ID."""
        with self._lock:
            key = self._strategy_key(strategy_id)
            definition = self._definitions.get(key)
            if definition is None:
                raise ValueError("explicit strategy definition is required")
            if definition.status != "PAPER_READY":
                raise ValueError("strategy is not PAPER_READY")
            policy = self.get(key)
            normalized_symbol = self._key(symbol)
            if normalized_symbol and normalized_symbol not in definition.symbols:
                raise ValueError("symbol is outside the registered strategy scope")
            normalized_timeframe = str(timeframe or "").strip().casefold()
            if normalized_timeframe and normalized_timeframe not in definition.timeframes:
                raise ValueError("timeframe is outside the registered strategy scope")
            return CapturedTradingPolicy(
                capture_id=str(uuid4()),
                strategy_id=key,
                symbol=normalized_symbol,
                policy=policy,
                strategy_version=definition.strategy_version,
                policy_version=definition.policy_version,
                metadata_version=definition.metadata_version,
            )

    def snapshot(self) -> dict:
        with self._lock:
            from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID
            available = sorted(set(self._definitions) |
                               {INSTITUTIONAL_PIPELINE_STRATEGY_ID})
            return {
                "schema_version": 3,
                "global_default": asdict(self._global),
                "strategies": {key: asdict(self._overrides[key])
                                for key in sorted(self._overrides)},
                "registered_strategy_ids": sorted(self._definitions),
                "policy_entry_strategy_ids": sorted(self._registered),
                "available_strategy_ids": available,
                "definitions": {
                    key: {**asdict(definition),
                          "symbols": list(definition.symbols),
                          "timeframes": list(definition.timeframes),
                          "selected_policy": (asdict(self._overrides[key])
                                              if key in self._overrides else None),
                          "policy_saved": key in self._overrides,
                          "effective_policy": (asdict(self._overrides[key])
                              if key in self._overrides else
                              asdict(self._global) if key in self._global_default_strategy_ids
                              else None),
                          "proposed_default": asdict(self._global),
                          "policy_source": ("STRATEGY_OVERRIDE" if key in self._overrides
                              else "GLOBAL_DEFAULT" if key in self._global_default_strategy_ids
                              else "UNCONFIGURED")}
                    for key, definition in sorted(self._definitions.items())
                },
                "registry_audit": list(self._registry_audit),
                "definition_versions": self._definition_versions,
                "migration_required": self._legacy_bytes is not None,
                "legacy_sha256": (hashlib.sha256(self._legacy_bytes).hexdigest()
                                  if self._legacy_bytes is not None else None),
                "bounds": {
                    "rr_numerator": [0.5, 0.5],
                    "rr_denominator": [1, 20],
                    "trailing_methods": list(SUPPORTED_TRAILING_METHODS),
                    "trailing_step_r": [0.0, None],
                },
                "production_ready": False,
            }

    def set_strategy(self, strategy_id: str, denominator: int,
                     *, source: str = "authenticated-local-api",
                     values: dict | None = None,
                     expected_policy_version=None) -> TradingPolicy:
        key = self._strategy_key(strategy_id)
        with self._lock:
            previous_definition = self._definitions.get(key)
            if previous_definition is None:
                raise ValueError("strategy definition is required before policy update")
            if (expected_policy_version is not None and
                    expected_policy_version != previous_definition.policy_version):
                raise ValueError("stale policy version; reload strategy before updating")
            legacy_instruments = (
                self._legacy_payload.get("instruments", {})
                if isinstance(self._legacy_payload, dict) else {}
            )
            management_keys = {
                "trailing_enabled", "trailing_activation_r",
                "trailing_distance_r", "auto_exit_on_opposite_signal",
            }
            if (isinstance(legacy_instruments, dict) and
                    any(isinstance(v, dict) and management_keys.intersection(v)
                        for v in legacy_instruments.values()) and
                    not management_keys.issubset(set(values or {}))):
                raise ValueError(
                    "legacy instrument management settings require explicit "
                    "strategy-scoped values before migration"
                )
            previous = self._overrides.get(key)
            was_registered = key in self._registered
            previous_audit_value = (
                asdict(previous) if previous is not None else
                {"selection": "MISSING",
                 "legacy_evidence_sha256": (hashlib.sha256(self._legacy_bytes).hexdigest()
                    if self._legacy_bytes is not None else None)}
            )
            base = previous or self._global
            fields = asdict(base)
            fields["rr_numerator"] = 0.5
            fields["rr_denominator"] = denominator
            fields.update(values or {})
            policy = TradingPolicy(**fields).validate()
            now = datetime.now(timezone.utc).isoformat()
            self._overrides[key] = policy
            self._registered.add(key)
            changed = previous is None or policy != previous
            definition = previous_definition
            if changed:
                definition = StrategyDefinition(
                    **{**asdict(previous_definition),
                       "policy_version": previous_definition.policy_version + 1}
                )
                self._definitions[key] = definition
            previous_audit = list(self._audit)
            audit = list(previous_audit)
            audit.append({"strategy_id": key,
                          "operation": "SET_POLICY",
                          "previous": previous_audit_value,
                          "new": asdict(policy), "source": source,
                          "timestamp_utc": now,
                          "validation": "accepted"})
            self._audit = audit
            registry_audit = list(self._registry_audit)
            self._append_registry_audit({
                "event_id": str(uuid4()), "strategy_id": key,
                "operation": "SET_POLICY", "source": str(source),
                "timestamp_utc": now,
                "previous_policy_version": (definition.policy_version - 1
                                             if changed else definition.policy_version),
                "policy_version": definition.policy_version,
                "previous": previous_audit_value, "new": asdict(policy),
            })
            try:
                self._persist()
            except BaseException:
                if previous is None:
                    self._overrides.pop(key, None)
                else:
                    self._overrides[key] = previous
                if not was_registered:
                    self._registered.discard(key)
                if changed:
                    self._definitions[key] = previous_definition
                self._audit = previous_audit
                self._registry_audit = registry_audit
                raise
            return policy

    def register_new_strategy(self, strategy_id: str,
                              *, source: str = "explicit-registry-registration") -> TradingPolicy:
        raise ValueError(
            "strategy metadata is required; use register_definition()"
        )

    def reset_strategy(self, strategy_id: str, *, source: str = "authenticated-local-api",
                       expected_policy_version=None) -> None:
        key = self._strategy_key(strategy_id)
        with self._lock:
            previous_definition = self._definitions.get(key)
            if previous_definition is None:
                raise ValueError("strategy definition is required before policy reset")
            if (expected_policy_version is not None and
                    expected_policy_version != previous_definition.policy_version):
                raise ValueError("stale policy version; reload strategy before reset")
            previous = self._overrides.get(key)
            old_effective = previous or self._global
            self._overrides.pop(key, None)
            new_effective = self._global
            changed = previous is not None
            now = datetime.now(timezone.utc).isoformat()
            needs_reconfiguration = (previous is not None
                                     and key not in self._global_default_strategy_ids
                                     and previous_definition.status in {"PAPER_READY", "REGISTERED", "RESEARCH_ONLY"})
            definition = StrategyDefinition(
                **{**asdict(previous_definition),
                   "policy_version": previous_definition.policy_version + (1 if changed else 0),
                   "status": "CONFIGURATION_REQUIRED" if needs_reconfiguration else previous_definition.status,
                   "metadata_version": previous_definition.metadata_version + (1 if needs_reconfiguration else 0),
                   "updated_at_utc": (now if needs_reconfiguration else previous_definition.updated_at_utc)}
            )
            self._definitions[key] = definition
            history = self._definition_versions.setdefault(key, [])
            if needs_reconfiguration:
                history.append({"version_id": self._definition_version_id(definition),
                                "definition": self._definition_record(definition)})
            audit = list(self._audit)
            audit.append({"strategy_id": key,
                          "operation": "RESET_POLICY",
                          "previous": asdict(previous) if previous else None,
                          "new": None,
                          "source": source,
                          "actor": "authenticated bearer; principal unavailable",
                          "timestamp_utc": now,
                          "validation": "accepted; override removed"})
            self._audit = audit
            registry_audit = list(self._registry_audit)
            self._append_registry_audit({
                "event_id": str(uuid4()), "strategy_id": key,
                "operation": "RESET_POLICY", "source": str(source),
                "timestamp_utc": now,
                "policy_version": definition.policy_version,
                "previous": asdict(previous) if previous else None,
                "new": None, "status": definition.status,
            })
            try:
                self._persist()
            except BaseException:
                if previous is not None:
                    self._overrides[key] = previous
                self._definitions[key] = previous_definition
                if needs_reconfiguration:
                    self._definition_versions[key].pop()
                self._audit = audit[:-1]
                self._registry_audit = registry_audit
                raise


_manager = TradingPolicyManager()


def trading_policy(strategy_id: str | None = None) -> TradingPolicy:
    """Resolve active policy by stable strategy ID (never by display symbol)."""
    return _manager.get(strategy_id)


def trading_policy_manager() -> TradingPolicyManager:
    return _manager


def live_compatibility_policy(symbol: str | None = None) -> LiveCompatibilityPolicy:
    """Resolve retained symbol-scoped settings for the existing live route."""
    return _manager.live_compatibility_policy(symbol)


@contextmanager
def policy_override(policy: TradingPolicy, strategy_id: str | None = None):
    """Temporarily apply a validated policy for deterministic evaluation.

    A temporary strategy override restores the exact prior strategy value.
    """
    manager = _manager
    validated = policy.validate()
    key = manager._strategy_key(strategy_id) if strategy_id is not None else None
    with manager._lock:
        if key is None:
            previous = manager._global
            manager._global = validated
        else:
            previous = manager._overrides.get(key)
            was_registered = key in manager._registered
            manager._overrides[key] = validated
            manager._registered.add(key)
    try:
        yield validated
    finally:
        with manager._lock:
            if key is None:
                manager._global = previous
            elif previous is None:
                manager._overrides.pop(key, None)
                if not was_registered:
                    manager._registered.discard(key)
            else:
                manager._overrides[key] = previous
