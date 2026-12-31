"""
====================================================

QuantEngine

ML / Statistical Research -- temporal dataset splitting (Phase 9G)

Deterministic, chronological dataset splitting for the 9G ML layer.

The dataset is a sequence of OPPORTUNITIES, each carrying a decision
bar / timestamp. Splitting MUST respect time ordering: an
opportunity may never be in TRAIN if it occurred AFTER an OOS TEST
opportunity (temporal leakage). There is NO random shuffling across
time in any split builder -- wind bent only forward.

   temporal_split(items, m):  TRAIN | VALIDATION | OOS on time order.
   walk_forward(items, ...):  expanding-window [TRAIN][TEST] folds.

An `item` is any object exposing:
   .decision_bar or .timestamp  (position in the sequence)

If an item carries neither, the order in the supplied sequence is
used as its time position (list order == time order).
====================================================
"""

from dataclasses import dataclass, field
from datetime import datetime
import math


def _finite_bar(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _time_key(item, index):
    if hasattr(item, "decision_bar"):
        bar = item.decision_bar
        if _finite_bar(bar):
            return (0, float(bar))
    if hasattr(item, "timestamp"):
        ts = item.timestamp
        if ts is not None:
            if isinstance(ts, datetime):
                if ts.tzinfo is not None and ts.utcoffset() is not None:
                    return (1, ts.timestamp())
                return (2, float(index))
            try:
                return (1, float(ts))
            except (TypeError, ValueError):
                pass
    if hasattr(item, "bar"):
        bar = item.bar
        if _finite_bar(bar):
            return (0, float(bar))
    return (2, float(index))


def _sorted(items):
    indexed = list(enumerate(items))
    indexed.sort(key=lambda t: _time_key(t[1], t[0]))
    return [it for _, it in indexed]


def _explicit_time_key(item):
    """Return a comparable, explicit time key; never infer from list order."""
    value = _value(item, "decision_bar")
    if _finite_bar(value):
        return (0, float(value))
    value = _value(item, "timestamp")
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            return None
        return (1, value.timestamp())
    if _finite_bar(value):
        return (1, float(value))
    value = _value(item, "bar")
    if _finite_bar(value):
        return (0, float(value))
    return None


def _chronology_verified(items):
    keys = [_explicit_time_key(item) for item in items]
    return (bool(keys) and all(key is not None for key in keys)
            and len({key[0] for key in keys}) == 1 and all(
        left < right for left, right in zip(keys, keys[1:])
    ))


def _duplicate_decision_indices(items):
    counts = {}
    for item in items:
        value = _value(item, "decision_bar")
        if _finite_bar(value):
            key = float(value)
            counts[key] = counts.get(key, 0) + 1
    return {index for index, item in enumerate(items)
            if _finite_bar(_value(item, "decision_bar"))
            and counts.get(float(_value(item, "decision_bar")), 0) > 1}


@dataclass(frozen=True)
class Fold:
    """A named subset of the dataset (indices into the sorted items)."""

    name: str
    indices: tuple

    def __len__(self):
        return len(self.indices)

    @property
    def empty(self):
        return len(self.indices) == 0


@dataclass(frozen=True)
class TemporalSplit:
    """TRAIN / VALIDATION / OOS split over time-ordered items."""

    train: Fold
    validation: Fold
    oos: Fold
    items: tuple = field(default_factory=tuple)

    independence_status: str = "UNVERIFIED_OUTCOME_BOUNDARIES"

    excluded_observations: tuple = field(default_factory=tuple)

    outcome_evidence_supplied: bool = False

    chronology_verified: bool = False

    def item(self, i):
        return self.items[i]

    @property
    def oos_is_empty(self):
        return self.oos.empty

    def _fold_items(self, fold):
        return tuple(self.items[i] for i in fold.indices)

    def train_items(self):
        return self._fold_items(self.train)

    def validation_items(self):
        return self._fold_items(self.validation)

    def oos_items(self):
        return self._fold_items(self.oos)

    def to_dict(self):
        data = {
            "train_size": len(self.train),
            "validation_size": len(self.validation),
            "oos_size": len(self.oos),
            "chronological": self.chronology_verified,
            "no_shuffle": True,
            "no_temporal_leakage": self.independence_status == "CERTIFIED",
            "outcome_independence": self.independence_status,
            "outcome_boundary_evidence_supplied": self.outcome_evidence_supplied,
            "confirmatory_independence": self.independence_status == "CERTIFIED",
            "interpretation": (
                "CONFIRMATORY_ELIGIBILITY_UNVERIFIED"
                if self.independence_status != "CERTIFIED"
                else "OUTCOME_BOUNDARIES_CERTIFIED"
            ),
        }
        if self.outcome_evidence_supplied:
            data["excluded_observations"] = list(self.excluded_observations)
        return data


def _value(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _outcome_for(item, outcomes, index):
    if outcomes is None:
        return None
    for key in (index, _value(item, "opportunity_id"),
                _value(item, "canonical_id")):
        if key is not None and key in outcomes:
            return outcomes[key]
    return item


def _interval(item, outcome):
    """Return actual finite feature/outcome intervals or a fail-closed reason."""
    decision = _value(item, "decision_bar")
    if not _finite_bar(decision):
        return None, "MISSING_DECISION_BAR"
    feature_end = _value(item, "feature_available_through")
    if feature_end is None:
        feature_end = _value(item, "feature_end_bar")
    if feature_end is None:
        return None, "MISSING_FEATURE_AVAILABILITY_END"
    if not _finite_bar(feature_end):
        return None, "INVALID_FEATURE_AVAILABILITY_END"
    if feature_end >= decision:
        return None, "FEATURES_EXTEND_AFTER_DECISION"

    start = _value(outcome, "label_start_bar", decision)
    end = _value(outcome, "outcome_end_bar")
    if end is None:
        end = _value(outcome, "label_end_bar")
    if end is None:
        end = _value(outcome, "exit_bar")
    if end is None:
        end = _value(outcome, "pending_order_expiry_bar")
    complete = _value(outcome, "complete")
    result = str(_value(outcome, "result", "")).upper()
    settled = _value(outcome, "settled")
    supported_results = {"WIN", "LOSS", "BREAKEVEN", "CLOSED"}
    if complete is not None and type(complete) is not bool:
        return None, "INVALID_OUTCOME_COMPLETION_FLAG"
    if settled is not None and type(settled) is not bool:
        return None, "INVALID_OUTCOME_SETTLED_FLAG"
    if result not in supported_results:
        return None, "UNSUPPORTED_OUTCOME_RESULT"
    # Explicit false is contradictory even when result text looks settled.
    # Legacy outcome objects may expose only a strict `settled is True`.
    if complete is False or (complete is None and settled is not True):
        return None, "OUTCOME_INCOMPLETE_OR_UNRESOLVED"
    if not _finite_bar(start) or not _finite_bar(end):
        return None, "MISSING_OR_INVALID_OUTCOME_INTERVAL"
    if end < start or end <= decision:
        return None, "INVALID_OUTCOME_INTERVAL"
    return (decision, feature_end, start, end), None


def _apply_outcome_boundaries(ordered, outcomes, partitions):
    """Filter unsupported/cross-boundary labels and explain every exclusion.

    `partitions` is a mapping of name -> mutable index list; callers retain
    the chronological diagnostic split even when this certification removes
    rows from confirmatory subsets.
    """
    intervals = {}
    excluded = []
    duplicate_indices = _duplicate_decision_indices(ordered)
    for index, item in enumerate(ordered):
        if index in duplicate_indices:
            excluded.append((index, "DUPLICATE_DECISION_TIMESTAMP"))
            continue
        outcome = _outcome_for(item, outcomes, index)
        interval, reason = _interval(item, outcome)
        if reason:
            excluded.append((index, reason))
        else:
            intervals[index] = interval

    names = list(partitions)
    starts = {name: (_value(ordered[inds[0]], "decision_bar") if inds else None)
              for name, inds in partitions.items()}
    ends = {name: (_value(ordered[inds[-1]], "decision_bar") if inds else None)
            for name, inds in partitions.items()}
    for name, indices in partitions.items():
        keep = []
        next_name = names[names.index(name) + 1] if names.index(name) + 1 < len(names) else None
        boundary = starts.get(next_name) if next_name else ends.get(name)
        for index in indices:
            iv = intervals.get(index)
            if iv is None:
                continue
            _decision, _feature_end, _label_start, outcome_end = iv
            # Training labels must end strictly before the next evaluation
            # region. Evaluation labels may end on the final observed bar.
            crosses = (outcome_end >= boundary if next_name and boundary is not None
                       else outcome_end > boundary if boundary is not None else True)
            if crosses:
                excluded.append((index, "OUTCOME_CROSSES_%s_BOUNDARY" %
                                 (next_name or name)))
                continue
            keep.append(index)
        partitions[name] = keep
    retained = sum(len(indices) for indices in partitions.values())
    if (not ordered or not retained
            or any(not indices for indices in partitions.values())):
        status = "NO_EVALUABLE_OBSERVATIONS"
    else:
        status = "CERTIFIED" if not excluded else "PARTIALLY_CERTIFIED_WITH_EXCLUSIONS"
    return status, tuple(sorted(set(excluded)))


def temporal_split(items, validation_fraction=0.2, oos_fraction=0.2,
                   outcomes=None):
    """Deterministic chronological TRAIN | VALIDATION | OOS split.

    fractions are of the FULL dataset (validation = the earliest
    trailing block, OOS = the latest block, TRAIN = everything before
    validation). No random permutation is performed.
    """
    ordered = _sorted(items)
    n = len(ordered)
    oos_n = int(round(n * oos_fraction))
    val_n = int(round(n * validation_fraction))
    # OOS is the newest; validation sits before it; train is oldest
    oos_start = max(0, n - oos_n)
    val_start = max(0, oos_start - val_n)
    train_idx = tuple(range(0, val_start))
    val_idx = tuple(range(val_start, oos_start))
    oos_idx = tuple(range(oos_start, n))
    partitions = {"train": list(train_idx), "validation": list(val_idx),
                  "oos": list(oos_idx)}
    independence = "UNVERIFIED_OUTCOME_BOUNDARIES"
    excluded = ()
    if outcomes is not None:
        independence, excluded = _apply_outcome_boundaries(
            ordered, outcomes, partitions)
    return TemporalSplit(
        train=Fold("TRAIN", tuple(partitions["train"])),
        validation=Fold("VALIDATION", tuple(partitions["validation"])),
        oos=Fold("OOS", tuple(partitions["oos"])),
        items=tuple(ordered),
        independence_status=independence,
        excluded_observations=excluded,
        outcome_evidence_supplied=outcomes is not None,
        chronology_verified=_chronology_verified(ordered),
    )


@dataclass(frozen=True)
class WalkForwardFold:
    """One expanding-window [TRAIN][TEST] fold."""

    fold_index: int
    train: Fold
    test: Fold

    independence_status: str = "UNVERIFIED_OUTCOME_BOUNDARIES"

    purged_indices: tuple = ()

    excluded_test_indices: tuple = ()

    embargoed_indices: tuple = ()


@dataclass(frozen=True)
class WalkForward:
    """Expanding-window walk-forward split (chronological only)."""

    folds: tuple  # of WalkForwardFold

    independence_status: str = "UNVERIFIED_OUTCOME_BOUNDARIES"

    excluded_observations: tuple = ()

    outcome_evidence_supplied: bool = False

    chronology_verified: bool = False

    def iter_folds(self):
        return self.folds

    def to_dict(self):
        data = {
            "walk_forward": True,
            "expanding_window": True,
            "no_shuffle": True,
            "chronological": self.chronology_verified,
            "no_temporal_leakage": self.independence_status == "CERTIFIED",
            "outcome_independence": self.independence_status,
            "outcome_boundary_evidence_supplied": self.outcome_evidence_supplied,
            "confirmatory_independence": self.independence_status == "CERTIFIED",
            "interpretation": (
                "CONFIRMATORY_ELIGIBILITY_UNVERIFIED"
                if self.independence_status != "CERTIFIED"
                else "OUTCOME_BOUNDARIES_CERTIFIED"
            ),
            "folds": [
                {
                    "fold": f.fold_index,
                    "train_size": len(f.train),
                    "test_size": len(f.test),
                }
                for f in self.folds
            ],
        }
        if self.outcome_evidence_supplied:
            data["excluded_observations"] = list(self.excluded_observations)
            data["folds"] = [
                dict(row, outcome_independence=fold.independence_status,
                     purged_indices=list(fold.purged_indices),
                     excluded_test_indices=list(fold.excluded_test_indices),
                     embargoed_indices=list(fold.embargoed_indices))
                for row, fold in zip(data["folds"], self.folds)
            ]
        return data


def walk_forward(items, train_size=0.5, step=0.2, min_oos=3,
                 purge_bars=0, embargo_bars=0, outcomes=None):
    """Deterministic expanding-window walk-forward folds with optional
    PURGE + EMBARGO (AFML 7.4).

    train_size / step are FRACTIONS; train window grows forward;
    each TEST block is the *next* `step` window after train end
    (disjoint, no overlap, no lookahead). `purge_bars` removes the
    last N train items whose labels overlap test horizon; `embargo_bars`
    skips the first N test items after train. Returns empty if not enough data.

    For backward compat, test window is `step` (not to end). Previous
    behavior (test to end) was nested/overlapping and is retired.
    """
    ordered = _sorted(items)
    n = len(ordered)
    folds = []
    start = int(round(n * train_size))
    step_n = max(1, int(round(n * step)))
    purge_n = max(0, int(purge_bars))
    embargo_n = max(0, int(embargo_bars))
    while start < n - 1:
        test_end = min(start + step_n, n)
        # Purge: drop last purge_n of train
        train_start = 0
        train_end = max(train_start, start - purge_n)
        # Embargo: shift test start forward
        test_start = min(start + embargo_n, test_end)
        if test_end - test_start < min_oos:
            # Not enough OOS in this fold — try next start
            start += step_n
            continue
        if train_end - train_start < 1:
            start += step_n
            continue
        train_idx = tuple(range(train_start, train_end))
        test_idx = tuple(range(test_start, test_end))
        # Ensure disjoint and chronological
        if train_idx and test_idx:
            # train strictly before test (with purge/embargo, already)
            pass
        folds.append(WalkForwardFold(
            fold_index=len(folds),
            train=Fold("TRAIN", train_idx),
            test=Fold("TEST", test_idx),
            purged_indices=tuple(range(train_end, start)),
            embargoed_indices=tuple(range(start, test_start)),
        ))
        start += step_n
        if start >= n:
            break
    excluded_all = []
    if outcomes is None:
        status = "UNVERIFIED_OUTCOME_BOUNDARIES"
        if not folds:
            status = "NO_EVALUABLE_OBSERVATIONS"
        return WalkForward(tuple(folds), status,
                           outcome_evidence_supplied=False,
                           chronology_verified=_chronology_verified(ordered))

    certified_folds = []
    for fold in folds:
        duplicate_indices = _duplicate_decision_indices(ordered)
        test_indices = list(fold.test.indices)
        test_start = (_value(ordered[test_indices[0]], "decision_bar")
                      if test_indices else None)
        test_end = (_value(ordered[test_indices[-1]], "decision_bar")
                    if test_indices else None)
        train_keep = []
        test_keep = []
        purged = list(fold.purged_indices)
        excluded_test = []
        for index in fold.train.indices:
            if index in duplicate_indices:
                purged.append(index)
                excluded_all.append((index, "DUPLICATE_DECISION_TIMESTAMP"))
                continue
            interval, reason = _interval(
                ordered[index], _outcome_for(ordered[index], outcomes, index))
            if reason:
                excluded_all.append((index, reason))
            elif test_start is None or interval[3] >= test_start:
                purged.append(index)
                excluded_all.append((index, "TRAIN_OUTCOME_REACHES_TEST_BOUNDARY"))
            else:
                train_keep.append(index)
        for index in fold.test.indices:
            if index in duplicate_indices:
                excluded_test.append(index)
                excluded_all.append((index, "DUPLICATE_DECISION_TIMESTAMP"))
                continue
            interval, reason = _interval(
                ordered[index], _outcome_for(ordered[index], outcomes, index))
            if reason:
                excluded_test.append(index)
                excluded_all.append((index, reason))
            elif test_end is None or interval[3] > test_end:
                excluded_test.append(index)
                excluded_all.append((index, "TEST_OUTCOME_CROSSES_FOLD_END"))
            else:
                test_keep.append(index)
        if not test_keep or not train_keep:
            status = "NO_EVALUABLE_OBSERVATIONS"
        else:
            status = "CERTIFIED" if not purged and not excluded_test else "PARTIALLY_CERTIFIED_WITH_EXCLUSIONS"
        certified_folds.append(WalkForwardFold(
            fold_index=fold.fold_index,
            train=Fold("TRAIN", tuple(train_keep)),
            test=Fold("TEST", tuple(test_keep)),
            independence_status=status,
            purged_indices=tuple(purged),
            excluded_test_indices=tuple(excluded_test),
            embargoed_indices=fold.embargoed_indices,
        ))
    if not certified_folds or not any(fold.test.indices for fold in certified_folds):
        overall = "NO_EVALUABLE_OBSERVATIONS"
    else:
        overall = "CERTIFIED" if not excluded_all else "PARTIALLY_CERTIFIED_WITH_EXCLUSIONS"
    return WalkForward(tuple(certified_folds), overall,
                       tuple(sorted(set(excluded_all))), True,
                       chronology_verified=_chronology_verified(ordered))
