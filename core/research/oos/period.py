"""
====================================================================

QuantEngine

Multi-Period Out-of-Sample Validation (Phase 9M) -- periods

Deterministic chronological partition of the opportunity population
into a DISCOVERY region and an OUT-OF-SAMPLE region, then the OOS
region into N equal, non-overlapping chronological periods.

   |---------- DISCOVERY 50% ----------|-------- OOS 50% --------|
                                        | O1 | O2 | O3 | O4 | O5 | O6 |

Transitions:
   * chronological only -- no shuffle, no randomization;
   * boundaries are INDEX boundaries into the time-ordered population
     (never invented calendar dates; no dates are fabricated);
   * purge/embargo are explicit (default 0) and applied only when the
     dataset can support the requested removal -- otherwise the
     leakage guard reports UNAVAILABLE rather than pretending;
   * the outcome-horizon leakage guard derives the required protection
     from the existing outcome/expiry semantics and reports
     NOT_REQUIRED / PROTECTED / UNAVAILABLE honestly.
====================================================================
"""

import math
from dataclasses import dataclass, field, replace

from core.research.oos.oos_types import PeriodBoundary


def _finite_numeric(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _proto_item(record):
    if hasattr(record, "decision_bar"):
        bar = record.decision_bar
        if _finite_numeric(bar):
            return bar
        return None
    order = getattr(record, "order", {}) or {}
    if order.get("created_bar") is not None:
        return order["created_bar"] if _finite_numeric(order["created_bar"]) else None
    setup = getattr(record, "setup", {}) or {}
    if setup.get("bar") is not None:
        return setup["bar"] if _finite_numeric(setup["bar"]) else None
    if hasattr(record, "bar") and _finite_numeric(record.bar):
        return record.bar
    return None


def time_key(item, index):
    """Deterministic chronological key for an opportunity.

    Mirrors the 9G split convention (decision_bar preferred) with a
    stable (canonical_id) tie-break so duplicate decision bars never
    produce ordering ambiguity.
    """
    cid = getattr(item, "canonical_id", "") or ""
    bar = _proto_item(item)
    if bar is not None and _finite_numeric(bar):
        return (0, float(bar), cid)
    if hasattr(item, "timestamp") and item.timestamp is not None:
        try:
            return (1, float(item.timestamp), cid)
        except (TypeError, ValueError, OverflowError):
            pass
    return (2, float(index), cid)


def sorted_opportunities(opportunities):
    indexed = list(enumerate(opportunities))
    indexed.sort(key=lambda t: time_key(t[1], t[0]))
    return [it for _, it in indexed]


def decision_bar(item):
    """The decision bar used for chronological positioning (aligns with
    the 9C simulator's created_bar -> setup.bar precedence)."""
    bar = _proto_item(item)
    if bar is None or not _finite_numeric(bar):
        return None
    if float(bar) != int(float(bar)):
        return None
    return int(bar)


def strict_decision_bar(item):
    """Return an actual integer bar index without numeric coercion."""
    bar = _proto_item(item)
    if isinstance(bar, bool) or not isinstance(bar, int):
        return None
    return bar


@dataclass(frozen=True)
class OosPartition:
    """The deterministic 9M partition of one opportunity population."""

    ordered: tuple = field(default_factory=tuple)
    discovery: tuple = field(default_factory=tuple)
    oos_periods: tuple = field(default_factory=tuple)  # tuple of tuples
    boundaries: tuple = field(default_factory=tuple)   # PeriodBoundary
    purge_bars: int = 0
    embargo_bars: int = 0
    leak: dict = field(default_factory=dict)

    outcome_independence: str = "UNVERIFIED_OUTCOME_BOUNDARIES"

    excluded_outcomes: tuple = field(default_factory=tuple)

    outcome_boundary_evidence_supplied: bool = False

    def period_records(self, i):
        return self.oos_periods[i]

    def n_periods(self):
        return len(self.oos_periods)

    def to_dict(self):
        data = {
            "n_total": len(self.ordered),
            "n_discovery": len(self.discovery),
            "n_oos": sum(len(p) for p in self.oos_periods),
            "n_oos_periods": len(self.oos_periods),
            "chronological": True,
            "no_shuffle": True,
            "discovery_fraction": round(
                (len(self.discovery) / len(self.ordered))
                if self.ordered else 0.0, 6),
            "purge_bars": self.purge_bars,
            "embargo_bars": self.embargo_bars,
            "leak_guard": dict(self.leak),
            "boundaries": [b.to_dict() for b in self.boundaries],
            "outcome_boundary_review": {
                "status": self.outcome_independence,
                "evidence_supplied": self.outcome_boundary_evidence_supplied,
                "confirmatory_independence": (
                    self.outcome_independence == "CERTIFIED"
                ),
                "no_temporal_leakage": (
                    self.outcome_independence == "CERTIFIED"
                ),
                "interpretation": (
                    "OUTCOME_BOUNDARIES_CERTIFIED"
                    if self.outcome_independence == "CERTIFIED"
                    else "DIAGNOSTIC_ONLY_INDEPENDENCE_UNVERIFIED"
                ),
            },
        }
        if self.outcome_boundary_evidence_supplied:
            data["outcome_independence"] = self.outcome_independence
            data["excluded_outcomes"] = [list(row) for row in self.excluded_outcomes]
        return data


def outcome_leakage(partition, outcome_bars=None, expiry=None):
    """Derive explicit temporal separation protection from the existing
    outcome/expiry semantics.

    The required gap is expiry (max bars from decision to entry) PLUS
    outcome_bars (max bars of outcome evaluation after a fill) -- the
    widest window a discovery-period outcome could extend past its
    decision bar.  When the population supports that gap the guard is
    PROTECTED; when the data cannot support it the honest answer is
    UNAVAILABLE (never pretend protection was applied).
    """
    gap = None
    if partition.discovery and partition.oos_periods:
        last_disc = decision_bar(partition.discovery[-1])
        first_oos = None
        for period in partition.oos_periods:
            if period:
                first_oos = decision_bar(period[0])
                break
        if last_disc is not None and first_oos is not None:
            gap = first_oos - last_disc

    # None means "to the end of the supplied series" in the counterfactual
    # runner, not a zero-length horizon. If either entry search or trade
    # outcome has no finite bound, a finite independence gap cannot be
    # proven from this protocol.
    if expiry is None or outcome_bars is None:
        return {
            "status": "UNAVAILABLE",
            "required_horizon_bars": None,
            "gap_bars": gap,
            "note": "finite entry-expiry and outcome-horizon bounds are both required",
        }
    required = max(0, int(expiry)) + max(0, int(outcome_bars))
    if gap is None:
        return {
            "status": "UNAVAILABLE",
            "required_horizon_bars": required,
            "gap_bars": None,
            "note": "decision bars unavailable; cannot verify a "
                    "deterministic protection gap",
        }
    if gap >= required:
        return {
            "status": "PROTECTED",
            "required_horizon_bars": required,
            "gap_bars": gap,
            "note": "discovery outcomes cannot reach the first OOS "
                    "decision bar within the derived horizon",
        }
    return {
        "status": "UNAVAILABLE",
        "required_horizon_bars": required,
        "gap_bars": gap,
        "note": "dataset cannot support the derived protection gap of "
                "%d bars (gap %d) without fabricating dates or "
                "silently dropping observations" % (required, gap),
    }


def partition(
    opportunities,
    oos_periods=6,
    discovery_fraction=0.5,
    purge_bars=0,
    embargo_bars=0,
    min_oos_opportunities_per_period=30,
    outcome_bars=None,
    expiry=None,
    outcomes=None,
):
    """Build the deterministic chronological 9M partition.

    Discovery is the leading `discovery_fraction`, the trailing region
    is divided into `oos_periods` EQUAL chronological windows. Purge
    removes the trailing `purge_bars` discovery opportunities; embargo
    removes the leading `embargo_bars` opportunities of the OOS
    region. Both are applied ONLY when the population supports them;
    otherwise they are reported as not applied (never silently
    invented).
    """
    ordered = tuple(sorted_opportunities(opportunities))
    n = len(ordered)
    if n <= 1:
        raise ValueError("9M partition requires at least two opportunities")

    disc_n = int(round(n * float(discovery_fraction)))
    diff = max(0, min(purge_bars or 0, disc_n))
    disc = list(ordered[:disc_n])
    if purge_bars:
        disc = disc[:len(disc) - diff] if diff else disc
        if diff != (purge_bars or 0):
            purge_applied = False
        else:
            purge_applied = True
    else:
        purge_applied = True

    oos_head = disc_n
    if embargo_bars:
        rem = max(0, min(int(embargo_bars), n - oos_head))
        oos_head += rem
        if rem != int(embargo_bars):
            embargo_applied = False
        else:
            embargo_applied = True
    else:
        embargo_applied = True

    oos_region = list(ordered[oos_head:])
    oos_n = len(oos_region)

    periods = []
    boundaries = []
    if oos_periods and oos_n > 0:
        chunk = int(math.ceil(oos_n / float(oos_periods)))
    else:
        chunk = 0
    for i in range(oos_periods):
        s = i * chunk
        e = min(oos_n, (i + 1) * chunk) if chunk else oos_n
        if s >= oos_n:
            sl = ordered[oos_head + oos_n:oos_head + oos_n]
            n_slice = 0
        else:
            sl = list(oos_region[s:e])
            n_slice = len(sl)
        periods.append(tuple(sl))
        boundaries.append(PeriodBoundary(
            region="OOS",
            label="OOS-%d" % (i + 1),
            period_index=i,
            start=oos_head + s,
            stop=oos_head + e,
            n=n_slice,
            sample_sufficient=(
                n_slice >= min_oos_opportunities_per_period
            ),
        ))

    boundaries.insert(0, PeriodBoundary(
        region="DISCOVERY",
        label="DISCOVERY",
        period_index=-1,
        start=0,
        stop=disc_n,
        n=len(disc),
        sample_sufficient=True,
    ))

    excluded_outcomes = []
    outcome_independence = "UNVERIFIED_OUTCOME_BOUNDARIES"
    if outcomes is not None:
        source_indices = {id(record): index for index, record in enumerate(ordered)}
        decision_counts = {}
        for record in ordered:
            value = decision_bar(record)
            if value is not None:
                decision_counts[value] = decision_counts.get(value, 0) + 1
        duplicate_source_indices = {
            index for index, record in enumerate(ordered)
            if decision_bar(record) is not None
            and decision_counts.get(decision_bar(record), 0) > 1
        }

        def outcome_for(index, record):
            for key in (index, getattr(record, "opportunity_id", None),
                        getattr(record, "canonical_id", None)):
                if key is not None and key in outcomes:
                    return outcomes[key]
            return None

        def end_of(index, record):
            if index in duplicate_source_indices:
                return None, "DUPLICATE_DECISION_TIMESTAMP"
            decision = decision_bar(record)
            if not _finite_numeric(decision):
                return None, "MISSING_OR_INVALID_DECISION_BAR"
            feature_end = getattr(record, "feature_available_through", None)
            if feature_end is None:
                feature_end = getattr(record, "feature_end_bar", None)
            if not _finite_numeric(feature_end) or feature_end >= decision:
                return None, "MISSING_OR_INVALID_FEATURE_INTERVAL"
            outcome = outcome_for(index, record)
            if outcome is None:
                return None, "MISSING_OUTCOME_RECORD"
            get = outcome.get if isinstance(outcome, dict) else lambda k, d=None: getattr(outcome, k, d)
            complete = get("complete", None)
            settled = get("settled", None)
            end = get("outcome_end_bar", None)
            if end is None:
                end = get("label_end_bar", None)
            if end is None:
                end = get("exit_bar", None)
            if end is None:
                end = get("pending_order_expiry_bar", None)
            result = str(get("result", "")).upper()
            supported_results = {"WIN", "LOSS", "BREAKEVEN", "CLOSED"}
            if complete is not None and type(complete) is not bool:
                return None, "INVALID_OUTCOME_COMPLETION_FLAG"
            if settled is not None and type(settled) is not bool:
                return None, "INVALID_OUTCOME_SETTLED_FLAG"
            if result not in supported_results:
                return None, "UNSUPPORTED_OUTCOME_RESULT"
            if complete is False:
                return None, "OUTCOME_INCOMPLETE_OR_UNRESOLVED"
            if complete is None and settled is not True:
                return None, "OUTCOME_INCOMPLETE_OR_UNRESOLVED"
            start = get("label_start_bar", decision_bar(record))
            if complete is not True or end is None:
                return None, "OUTCOME_INCOMPLETE_OR_MISSING_END"
            if (not _finite_numeric(start) or not _finite_numeric(end)
                    or end < start or end <= decision):
                return None, "INVALID_OUTCOME_INTERVAL"
            return end, None

        # Discovery labels must settle strictly before first OOS decision.
        first_oos_bar = decision_bar(ordered[oos_head]) if oos_head < n else None
        valid_discovery = []
        for index, record in enumerate(disc):
            source_index = source_indices.get(id(record), -1)
            end, reason = end_of(source_index, record)
            if reason or first_oos_bar is None or end >= first_oos_bar:
                excluded_outcomes.append((source_index, reason or "OUTCOME_CROSSES_OOS_BOUNDARY"))
            else:
                valid_discovery.append(record)
        disc = valid_discovery

        valid_periods = []
        for period in periods:
            boundary_bar = decision_bar(period[-1]) if period else None
            valid = []
            for record in period:
                source_index = source_indices.get(id(record), -1)
                end, reason = end_of(source_index, record)
                if reason or boundary_bar is None or end > boundary_bar:
                    excluded_outcomes.append((source_index, reason or "OUTCOME_CROSSES_PERIOD_END"))
                else:
                    valid.append(record)
            valid_periods.append(tuple(valid))
        periods = valid_periods
        if boundaries:
            boundaries[0] = replace(
                boundaries[0], n=len(disc), sample_sufficient=True)
            for i, period in enumerate(periods):
                if i + 1 < len(boundaries):
                    boundaries[i + 1] = replace(
                        boundaries[i + 1], n=len(period),
                        sample_sufficient=(
                            len(period) >= min_oos_opportunities_per_period))
        if not disc or not periods or any(not period for period in periods):
            outcome_independence = "NO_EVALUABLE_OBSERVATIONS"
        else:
            outcome_independence = "CERTIFIED" if not excluded_outcomes else "PARTIALLY_CERTIFIED_WITH_EXCLUSIONS"

    partition_obj = OosPartition(
        ordered=tuple(ordered),
        discovery=tuple(disc),
        oos_periods=tuple(periods),
        boundaries=tuple(boundaries),
        purge_bars=purge_bars or 0,
        embargo_bars=embargo_bars or 0,
        outcome_independence=outcome_independence,
        excluded_outcomes=tuple(sorted(set(excluded_outcomes))),
        outcome_boundary_evidence_supplied=outcomes is not None,
    )
    leak = outcome_leakage(partition_obj, outcome_bars, expiry)
    leak["purge_applied"] = purge_applied or not (purge_bars or 0)
    leak["embargo_applied"] = embargo_applied or not (embargo_bars or 0)
    object.__setattr__(partition_obj, "leak", leak)
    return partition_obj
