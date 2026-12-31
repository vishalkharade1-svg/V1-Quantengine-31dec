"""Immutable, reproducible hypothesis and variation records for research.

This registry is separate from the production strategy registry. It stores
research hypotheses and controlled parameter variations only; it cannot
activate a strategy or mutate runtime policy.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import re
import threading
from typing import Iterator

from core.research.discovery.candidate_space import validate_campaign_overrides

MAX_CAMPAIGN_EXPERIMENTS = 128
MAX_CAMPAIGN_RECORD_BYTES = 256 * 1024
SCHEMA_VERSION = 1
_HYPOTHESIS_ID = re.compile(r"^H[0-9a-f]{24}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class CampaignRegistryError(ValueError):
    """A research campaign record is invalid or cannot be trusted."""


def _json_value(value, *, depth=0):
    if depth > 12:
        raise CampaignRegistryError("research hypothesis is nested too deeply")
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CampaignRegistryError("research hypothesis contains a non-finite number")
        return value
    if isinstance(value, (list, tuple)):
        return [_json_value(item, depth=depth + 1) for item in value]
    if isinstance(value, dict):
        if any(not isinstance(key, str) or not key for key in value):
            raise CampaignRegistryError("research hypothesis keys must be non-empty strings")
        return {key: _json_value(value[key], depth=depth + 1)
                for key in sorted(value)}
    raise CampaignRegistryError("research hypothesis contains an unsupported value")


def _canonical(value):
    return json.dumps(_json_value(value), sort_keys=True,
                      separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False)


def _sha256(value):
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _validate_campaign_body(body):
    hypothesis_id = body.get("hypothesis_id")
    hypothesis_fingerprint = body.get("hypothesis_fingerprint")
    if (not isinstance(hypothesis_id, str) or not _HYPOTHESIS_ID.fullmatch(hypothesis_id)
            or not isinstance(hypothesis_fingerprint, str)
            or not _SHA256.fullmatch(hypothesis_fingerprint)):
        raise CampaignRegistryError("campaign hypothesis identity is invalid")
    hypothesis = body.get("hypothesis")
    if hypothesis is not None and (
            not isinstance(hypothesis, dict)
            or _sha256(hypothesis) != hypothesis_fingerprint
            or "H" + hypothesis_fingerprint[:24] != hypothesis_id):
        raise CampaignRegistryError("campaign hypothesis identity does not match its payload")
    variations = body.get("variations")
    config = body.get("generation_config")
    if not isinstance(variations, list) or not variations or len(variations) > MAX_CAMPAIGN_EXPERIMENTS:
        raise CampaignRegistryError("campaign variation count is outside the supported budget")
    if not isinstance(config, dict):
        raise CampaignRegistryError("campaign generation configuration is inconsistent")
    try:
        ranges = validate_campaign_overrides(config.get("ranges"))
        estimated = math.prod(len(values) for values in ranges.values()) if ranges else 1
    except (TypeError, ValueError) as error:
        raise CampaignRegistryError("campaign generation ranges are invalid") from error
    budget = config.get("max_experiments")
    estimated_count = config.get("estimated_experiments")
    unique_count = config.get("unique_experiments")
    duplicate_count = config.get("duplicate_configurations_skipped")
    if (isinstance(budget, bool) or not isinstance(budget, int)
            or not 1 <= budget <= MAX_CAMPAIGN_EXPERIMENTS
            or estimated > budget
            or any(isinstance(value, bool) or not isinstance(value, int)
                   for value in (estimated_count, unique_count, duplicate_count))
            or estimated_count != estimated
            or unique_count != len(variations)
            or duplicate_count != estimated - len(variations)):
        raise CampaignRegistryError("campaign generation budget or estimate is inconsistent")
    base_configuration = config.get("base_configuration")
    if not isinstance(base_configuration, dict):
        raise CampaignRegistryError("campaign base configuration is invalid")
    variation_ids = set()
    variation_fingerprints = set()
    for variation in variations:
        if not isinstance(variation, dict) or set(variation) != {
                "variation_id", "hypothesis_id", "configuration", "fingerprint"}:
            raise CampaignRegistryError("campaign variation record is malformed")
        variation_configuration = variation.get("configuration")
        if (not isinstance(variation_configuration, dict)
                or set(variation_configuration) != {"base", "overrides", "hypothesis_id"}
                or variation_configuration.get("base") != base_configuration
                or variation_configuration.get("hypothesis_id") != body.get("hypothesis_id")
                or not isinstance(variation_configuration.get("overrides"), dict)):
            raise CampaignRegistryError("campaign variation configuration is inconsistent")
        overrides = variation_configuration["overrides"]
        if set(overrides) != set(ranges) or any(
                value not in ranges[axis] for axis, value in overrides.items()):
            raise CampaignRegistryError("campaign variation is outside its declared ranges")
        fingerprint = _sha256(variation_configuration)
        variation_id = "V" + fingerprint[:24]
        if (variation.get("fingerprint") != fingerprint
                or variation.get("variation_id") != variation_id
                or variation.get("hypothesis_id") != body.get("hypothesis_id")
                or fingerprint in variation_fingerprints or variation_id in variation_ids):
            raise CampaignRegistryError("campaign variation identity is invalid or duplicated")
        variation_fingerprints.add(fingerprint)
        variation_ids.add(variation_id)


@dataclass(frozen=True, slots=True)
class ResearchHypothesis:
    """Complete research-only hypothesis with explicit scope and provenance."""

    description: str
    market_scope: tuple[str, ...]
    instruments: tuple[str, ...]
    timeframes: tuple[str, ...]
    entry_conditions: dict
    exit_conditions: dict
    stop_definition: dict
    target_definition: dict
    indicators: dict
    regime_assumptions: tuple[str, ...]
    invalidating_conditions: tuple[str, ...]
    data_requirements: tuple[str, ...]
    provenance: dict
    parent_strategy_id: str | None = None
    lineage_type: str = "RESEARCH_CANDIDATE"
    parent_candidate_version_id: str | None = None

    def payload(self):
        if not isinstance(self.description, str) or not self.description.strip():
            raise CampaignRegistryError("hypothesis description is required")
        for field_name in ("market_scope", "instruments", "timeframes"):
            values = getattr(self, field_name)
            if not values or any(not isinstance(x, str) or not x.strip() for x in values):
                raise CampaignRegistryError("hypothesis %s must contain non-empty strings" % field_name)
        if self.lineage_type not in {
                "EXISTING_STRATEGY", "USER_HYPOTHESIS", "RESEARCH_CANDIDATE",
                "CANDIDATE_VARIATION", "IMPROVED_VERSION", "VALIDATION_VERSION"}:
            raise CampaignRegistryError("unsupported hypothesis lineage type")
        if (self.parent_candidate_version_id is not None
                and (not isinstance(self.parent_candidate_version_id, str)
                     or not self.parent_candidate_version_id.strip())):
            raise CampaignRegistryError("parent candidate version ID is invalid")
        if self.lineage_type in {"IMPROVED_VERSION", "VALIDATION_VERSION"} and not self.parent_candidate_version_id:
            raise CampaignRegistryError("improved and validation versions require a parent candidate version")
        for name in ("entry_conditions", "exit_conditions", "stop_definition",
                     "target_definition", "indicators", "provenance"):
            if not isinstance(getattr(self, name), dict):
                raise CampaignRegistryError("hypothesis %s must be an object" % name)
        if not self.provenance:
            raise CampaignRegistryError("research provenance is required")
        raw = asdict(self)
        return _json_value(raw)

    @property
    def hypothesis_id(self):
        return "H" + _sha256(self.payload())[:24]


@dataclass(frozen=True, slots=True)
class ExperimentVariation:
    variation_id: str
    hypothesis_id: str
    configuration: dict
    fingerprint: str


def generate_variations(hypothesis: ResearchHypothesis, ranges: dict, *,
                        max_experiments=32, base_configuration=None):
    """Generate deduplicated deterministic combinations on supported axes."""
    if (isinstance(max_experiments, bool) or not isinstance(max_experiments, int)
            or not 1 <= max_experiments <= MAX_CAMPAIGN_EXPERIMENTS):
        raise CampaignRegistryError(
            "experiment budget must be between 1 and %d" % MAX_CAMPAIGN_EXPERIMENTS
        )
    try:
        validated = validate_campaign_overrides(ranges)
    except (TypeError, ValueError) as error:
        raise CampaignRegistryError(str(error)) from error
    ordered_axes = sorted(validated)
    value_lists = [list(validated[axis]) for axis in ordered_axes]
    estimate = math.prod(len(values) for values in value_lists) if value_lists else 1
    if estimate > max_experiments:
        raise CampaignRegistryError(
            "estimated experiment count %d exceeds budget %d" %
            (estimate, max_experiments)
        )
    base = _json_value(base_configuration or {})
    if not isinstance(base, dict):
        raise CampaignRegistryError("base configuration must be an object")
    hypothesis_payload = hypothesis.payload()
    hypothesis_id = hypothesis.hypothesis_id
    variations = []
    seen = set()
    duplicate_count = 0
    combinations = itertools.product(*value_lists) if value_lists else [()]
    for combination in combinations:
        overrides = {axis: value for axis, value in zip(ordered_axes, combination)}
        strategy_parameters = base.get("strategy_parameters", {})
        if not isinstance(strategy_parameters, dict):
            raise CampaignRegistryError("base strategy_parameters must be an object")
        effective = {**strategy_parameters, **overrides}
        if "timeframe" in overrides:
            timeframe_sources = base.get("timeframe_sources")
            if (overrides["timeframe"] not in hypothesis_payload.get("timeframes", ())
                    or not isinstance(timeframe_sources, dict)
                    or overrides["timeframe"] not in timeframe_sources):
                raise CampaignRegistryError(
                    "timeframe variation requires a matching content-addressed source pair"
                )
        stop_mode = effective.get("stop_mode", "EXISTING_STOP")
        target_mode = effective.get("target_mode", "FIXED_RR")
        custom_stop = effective.get("custom_stop_ratio", 0.0) or 0.0
        custom_target = effective.get("custom_target_ratio", 0.0) or 0.0
        atr_period_is_non_default = effective.get("atr_period", 14) != 14
        volume_filter_ratio = effective.get("volume_filter_min_ratio")
        volume_filter_lookback = effective.get("volume_filter_lookback", 20)
        if "volume_filter_lookback" in overrides and volume_filter_ratio is None:
            raise CampaignRegistryError(
                "volume_filter_lookback has no effect without volume_filter_min_ratio"
            )
        if volume_filter_ratio is not None and "volume_filter_min_ratio" not in overrides and "volume_filter_min_ratio" not in strategy_parameters:
            raise CampaignRegistryError("volume filter threshold is not configured")
        if volume_filter_ratio is None and volume_filter_lookback != 20:
            raise CampaignRegistryError(
                "volume_filter_lookback has no effect without volume_filter_min_ratio"
            )
        if atr_period_is_non_default and not (
                effective.get("entry_offset_atr", 0.0)
                or stop_mode in {"ATR", "CUSTOM"}
                or target_mode == "ATR"):
            raise CampaignRegistryError(
                "atr_period has no effect unless an ATR-based entry, stop, or target is active"
            )
        if custom_stop and stop_mode not in {"ATR", "CUSTOM"}:
            raise CampaignRegistryError(
                "custom_stop_ratio has no effect unless stop_mode is ATR or CUSTOM"
            )
        if custom_target and target_mode not in {"ATR", "CUSTOM"}:
            raise CampaignRegistryError(
                "custom_target_ratio has no effect unless target_mode is ATR or CUSTOM"
            )
        if "custom_stop_ratio" in overrides and stop_mode not in {"ATR", "CUSTOM"}:
            raise CampaignRegistryError(
                "custom_stop_ratio has no effect unless stop_mode is ATR or CUSTOM"
            )
        if "custom_target_ratio" in overrides and target_mode not in {"ATR", "CUSTOM"}:
            raise CampaignRegistryError(
                "custom_target_ratio has no effect unless target_mode is ATR or CUSTOM"
            )
        if "rr" in overrides and target_mode != "FIXED_RR":
            raise CampaignRegistryError("rr variations require target_mode FIXED_RR")
        if stop_mode == "CUSTOM" and custom_stop <= 0:
            raise CampaignRegistryError(
                "CUSTOM stop mode requires a positive custom_stop_ratio"
            )
        if target_mode == "CUSTOM" and custom_target <= 0:
            raise CampaignRegistryError(
                "CUSTOM target mode requires a positive custom_target_ratio"
            )
        sma_relation = effective.get("sma_filter_relation")
        if "sma_filter_period" in overrides and sma_relation is None:
            raise CampaignRegistryError(
                "sma_filter_period has no effect without sma_filter_relation"
            )
        cost_axes = ("commission_bps_per_side", "slippage_bps_per_side", "spread_bps_full")
        try:
            from core.research.counterfactual.counterfactual_config import CounterfactualConfig
            CounterfactualConfig(params=effective)
        except (TypeError, ValueError) as error:
            raise CampaignRegistryError(
                "campaign variation has invalid counterfactual semantics: " + str(error)
            ) from error
        configuration = {"base": base, "overrides": overrides,
                         "hypothesis_id": hypothesis_id}
        fingerprint = _sha256(configuration)
        if fingerprint in seen:
            duplicate_count += 1
            continue
        seen.add(fingerprint)
        variations.append(ExperimentVariation(
            variation_id="V" + fingerprint[:24],
            hypothesis_id=hypothesis_id,
            configuration=configuration,
            fingerprint=fingerprint,
        ))
    cost_axes = {"commission_bps_per_side", "slippage_bps_per_side", "spread_bps_full"}
    base_strategy = base.get("strategy_parameters", {})
    if (variations and set(ordered_axes).issubset(cost_axes)
            and all(float(base_strategy.get(axis, 0.0) or 0.0) == 0.0
                    for axis in cost_axes)
            and all(float(value or 0.0) == 0.0
                    for axis in ordered_axes
                    for value in validated.get(axis, ()))):
        raise CampaignRegistryError(
            "all-zero cost assumptions have no effect; use gross baseline without a cost variation"
        )
    if not variations:
        raise CampaignRegistryError("variation generator produced no unique configurations")
    return {
        "hypothesis_id": hypothesis_id,
        "hypothesis_fingerprint": _sha256(hypothesis_payload),
        "generation_config": {
            "ranges": {axis: list(validated[axis]) for axis in ordered_axes},
            "base_configuration": base,
            "max_experiments": max_experiments,
            "estimated_experiments": estimate,
            "unique_experiments": len(variations),
            "duplicate_configurations_skipped": duplicate_count,
        },
        "variations": [asdict(item) for item in variations],
    }


class ResearchCampaignRegistry:
    """Append-only JSONL registry; existing campaign IDs are immutable."""

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.RLock()
        records = list(self.records())
        self._next_ordinal = len(records) + 1
        self._by_id = {record["campaign_id"]: record for record in records}

    def append(self, campaign):
        if not isinstance(campaign, dict):
            raise CampaignRegistryError("campaign must be an object")
        body = _json_value(campaign)
        if "campaign_id" in body:
            raise CampaignRegistryError("campaign_id is assigned by the registry")
        required = {"hypothesis_id", "hypothesis_fingerprint", "generation_config", "variations"}
        if set(body) not in (required, required | {"hypothesis"}):
            raise CampaignRegistryError("campaign record has an incomplete or unknown field set")
        if "hypothesis" in body:
            if not isinstance(body["hypothesis"], dict) or _sha256(body["hypothesis"]) != body["hypothesis_fingerprint"]:
                raise CampaignRegistryError("saved hypothesis does not match its immutable fingerprint")
        _validate_campaign_body(body)
        campaign_id = "C" + _sha256(body)[:24]
        record_body = {"campaign_id": campaign_id, **body}
        with self._lock:
            existing = self._by_id.get(campaign_id)
            if existing is not None:
                if {k: v for k, v in existing.items() if k not in {"schema_version", "ordinal"}} != record_body:
                    raise CampaignRegistryError("campaign ID conflicts with immutable stored content")
                return dict(existing)
            record = {"schema_version": SCHEMA_VERSION,
                      "ordinal": self._next_ordinal, **record_body}
            encoded = _canonical(record) + "\n"
            if len(encoded.encode("utf-8")) > MAX_CAMPAIGN_RECORD_BYTES:
                raise CampaignRegistryError("campaign record exceeds the size limit")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            self._by_id[campaign_id] = record
            self._next_ordinal += 1
            return dict(record)

    def get(self, campaign_id):
        with self._lock:
            value = self._by_id.get(campaign_id)
            return None if value is None else json.loads(_canonical(value))

    def list(self):
        with self._lock:
            return [json.loads(_canonical(self._by_id[key])) for key in self._by_id]

    def records(self) -> Iterator[dict]:
        if not self.path.exists():
            return
        previous = 0
        seen_campaign_ids = set()
        with self.path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.endswith("\n"):
                    raise CampaignRegistryError("partial campaign record at line %d" % line_number)
                try:
                    value = json.loads(line)
                except (ValueError, json.JSONDecodeError) as error:
                    raise CampaignRegistryError("invalid campaign record at line %d" % line_number) from error
                if (not isinstance(value, dict) or value.get("schema_version") != SCHEMA_VERSION
                        or value.get("ordinal") != previous + 1):
                    raise CampaignRegistryError("untrusted campaign record at line %d" % line_number)
                body = {k: v for k, v in value.items() if k not in {"schema_version", "ordinal", "campaign_id"}}
                if value.get("campaign_id") != "C" + _sha256(body)[:24]:
                    raise CampaignRegistryError("campaign fingerprint mismatch at line %d" % line_number)
                if value["campaign_id"] in seen_campaign_ids:
                    raise CampaignRegistryError("duplicate campaign identity at line %d" % line_number)
                try:
                    _validate_campaign_body(body)
                except CampaignRegistryError as error:
                    raise CampaignRegistryError(
                        "invalid campaign content at line %d: %s" % (line_number, error)
                    ) from error
                previous += 1
                seen_campaign_ids.add(value["campaign_id"])
                yield value
