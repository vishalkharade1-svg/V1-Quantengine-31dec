"""
====================================================

QuantEngine

Walk-Forward Tester

Rolling out-of-sample evaluation over the canonical
Backtester. The history is carved into sequential folds;
each fold trains on its window (optionally choosing the best
parameterization from `candidates` by an in-sample metric)
and then validates THAT configuration on the immediately
following, never-seen test window.

The legacy `runner` is any callable with the shape

    runner(bars, config=None) -> (account, trades)

exactly like the canonical flow (engine.run(slice) over the
shared Account + TradeRegistry). Legacy runner mode cannot prove state
isolation. Supply `runner_factory` to create a distinct runner for every
train/test execution. Fold metrics remain authoritative; overlapping fold
exposures are never reported as pooled independent totals.

Metrics are read off the shared PerformanceAnalytics report.

====================================================
"""

from dataclasses import dataclass, field

from core.analytics.performance import (
    PerformanceAnalytics,
)


@dataclass(slots=True)
class WalkForwardFold:

    index: int

    train_range: tuple

    test_range: tuple

    best_config: object = None

    in_sample: object = None

    out_of_sample: object = None

    oos_net_profit: float = 0.0

    oos_trades: int = 0

    oos_sharpe: float = 0.0

    oos_starting_balance: object = None

    train_timestamps: tuple = ()

    test_timestamps: tuple = ()

    test_indices: tuple = ()

    repeated_test_indices: tuple = ()

    repeated_test_timestamps: tuple = ()

    open_positions_at_end: int = 0

    outcome_boundary_status: str = "UNVERIFIED"


@dataclass(slots=True)
class WalkForwardResult:

    folds: list = field(default_factory=list)

    train_size: int = 0

    test_size: int = 0

    # Legacy aggregate names are intentionally unavailable unless the
    # evaluated test ranges are disjoint and fresh fold runners were
    # provided. Use exposure_sum_* for descriptive repeated exposure.
    total_trades: object = None

    net_profit: object = None

    exposure_sum_trades: int = 0

    exposure_sum_net_profit: float = 0.0

    test_windows_overlap: bool = False

    aggregate_semantics: str = "UNVERIFIED"

    repeated_test_indices: tuple = ()

    repeated_test_ranges: tuple = ()

    repeated_test_timestamps: tuple = ()

    omitted_test_ranges: tuple = ()

    fold_state_independence: str = "UNVERIFIED"

    independent_aggregation_available: bool = False

    @property
    def fold_count(self):
        return len(self.folds)

    def metrics(self):
        return {
            "fold_count": self.fold_count,
            "train_size": self.train_size,
            "test_size": self.test_size,
            "total_oos_trades": self.total_trades,
            "net_oos_profit": self.net_profit,
            "exposure_sum_oos_trades": self.exposure_sum_trades,
            "exposure_sum_net_oos_profit": self.exposure_sum_net_profit,
            "test_windows_overlap": self.test_windows_overlap,
            "aggregate_semantics": self.aggregate_semantics,
            "repeated_test_indices": self.repeated_test_indices,
            "repeated_test_ranges": self.repeated_test_ranges,
            "repeated_test_timestamps": self.repeated_test_timestamps,
            "omitted_test_ranges": self.omitted_test_ranges,
            "fold_state_independence": self.fold_state_independence,
            "independent_aggregation_available": self.independent_aggregation_available,
        }


class WalkForwardTester:

    METRICS = ("net_profit", "sharpe")

    def __init__(
        self,
        runner,
        history,
        train_size,
        test_size,
        step=None,
        candidates=None,
        metric="net_profit",
        runner_factory=None,
        state_isolation_validator=None,
    ):

        if train_size <= 0 or test_size <= 0:
            raise ValueError(
                "WalkForwardTester: train_size and test_size "
                "must be positive."
            )

        if metric not in self.METRICS:
            raise ValueError(
                f"WalkForwardTester: unknown metric {metric!r}; "
                f"choose from {self.METRICS}."
            )

        self.runner = runner

        if runner_factory is not None and not callable(runner_factory):
            raise TypeError("runner_factory must be callable")
        self.runner_factory = runner_factory
        if (state_isolation_validator is not None
                and not callable(state_isolation_validator)):
            raise TypeError("state_isolation_validator must be callable")
        self.state_isolation_validator = state_isolation_validator
        self._runner_instances = []
        self._runner_state_handles = []
        self._fold_state_isolation_verified = True
        self._fold_state_contract_failed = False
        self._fold_state_collision_detected = False

        self.history = list(history)

        self.train_size = int(train_size)

        self.test_size = int(test_size)

        self.step = (
            int(step) if step is not None else self.test_size
        )

        if self.step <= 0:
            raise ValueError(
                "WalkForwardTester: step must be positive."
            )

        self.candidates = list(candidates) if candidates else []

        self.metric = metric

    # -------------------------------------------------

    def _score(self, account, trades):

        report = PerformanceAnalytics.analyze(account, trades)

        if self.metric == "net_profit":
            return float(report.net_profit)

        return float(report.sharpe)

    def _run_runner(self, bars, config):
        runner = self.runner
        if self.runner_factory is not None:
            runner = self.runner_factory()
            if not callable(runner):
                raise TypeError("runner_factory must return a callable runner")
            if any(runner is previous for previous in self._runner_instances):
                raise ValueError("runner_factory returned a reused runner")
            self._runner_instances.append(runner)
        result = runner(bars, config)
        if self.runner_factory is not None:
            if not isinstance(result, (tuple, list)) or len(result) != 2:
                self._fold_state_isolation_verified = False
                return result
            account, trades = result
            handles = self._state_handles(account, trades)
            prior = tuple(self._runner_state_handles)
            shares_mutable_state = any(
                handle is previous
                for handle in handles
                for previous in prior
            )
            contract_verified = False
            if self.state_isolation_validator is not None and handles:
                try:
                    contract_verified = (
                        self.state_isolation_validator(handles, prior) is True
                    )
                except Exception:
                    contract_verified = False
            if shares_mutable_state:
                self._fold_state_collision_detected = True
                self._fold_state_isolation_verified = False
            elif self.state_isolation_validator is not None and not contract_verified:
                self._fold_state_contract_failed = True
                self._fold_state_isolation_verified = False
            self._runner_state_handles.extend(handles)
        return result

    @staticmethod
    def _state_handles(account, trades):
        """Expose common mutable state for cross-run identity checks.

        The caller-supplied isolation validator is still required: arbitrary
        runner closures can capture state that is not returned here.
        """
        values = [account, getattr(account, "state", None), trades]
        for name in ("_trades", "_open", "_closed", "trades"):
            value = getattr(trades, name, None)
            if value is not None:
                values.append(value)
        for name in ("all", "open", "closed"):
            method = getattr(trades, name, None)
            if callable(method):
                try:
                    values.extend(tuple(method()))
                except Exception:
                    # The validator must reject a state view that cannot be
                    # enumerated; returning an empty handle set cannot prove
                    # isolation.
                    return ()
        if isinstance(trades, (list, tuple, set, frozenset)):
            values.extend(trades)
        return tuple(value for value in values if value is not None)

    # -------------------------------------------------

    def _train(self, train_bars):

        if not self.candidates:

            account, trades = self._run_runner(train_bars, None)

            return None, self._score(account, trades), None

        best_config = None

        best_score = None

        best_report = None

        for config in self.candidates:

            account, trades = self._run_runner(train_bars, config)

            score = self._score(account, trades)

            if (
                best_score is None
                or score > best_score
            ):
                best_score = score
                best_config = config
                best_report = PerformanceAnalytics.analyze(
                    account, trades
                )

        return best_config, best_score, best_report

    # -------------------------------------------------

    def _test(self, test_bars, config):

        account, trades = self._run_runner(test_bars, config)

        boundary_known = False
        if callable(getattr(trades, "open", None)):
            report = PerformanceAnalytics.analyze(account, trades)
            open_count = len(trades.open())
            boundary_known = True
        else:
            try:
                values = list(trades)
            except TypeError:
                values = []
            report = PerformanceAnalytics.analyze(account, values)
            if values and all(hasattr(trade, "status") for trade in values):
                open_count = sum(1 for trade in values
                                 if getattr(trade, "status", "") == "OPEN")
                boundary_known = True
            else:
                open_count = 0
        return report, open_count, boundary_known

    # -------------------------------------------------

    def run(self):

        folds = []

        self._runner_instances = []
        self._runner_state_handles = []
        self._fold_state_isolation_verified = True
        self._fold_state_contract_failed = False
        self._fold_state_collision_detected = False

        i = 0

        total = len(self.history)

        while i + self.train_size + self.test_size <= total:

            train_bars = self.history[i:i + self.train_size]

            test_bars = self.history[
                i + self.train_size:
                i + self.train_size + self.test_size
            ]

            best_config, _, in_sample = self._train(
                train_bars
            )

            tested = self._test(test_bars, best_config)
            if len(tested) == 2:  # compatibility for custom legacy overrides
                out_of_sample, open_count = tested
                boundary_known = False
            else:
                out_of_sample, open_count, boundary_known = tested

            train_start = i
            train_end = i + self.train_size
            test_start = train_end
            test_end = test_start + self.test_size
            train_ts = tuple(getattr(bar, "timestamp", None)
                             for bar in train_bars)
            test_ts = tuple(getattr(bar, "timestamp", None)
                            for bar in test_bars)
            prior_test_indices = {
                index for prior in folds for index in prior.test_indices
            }
            current_indices = tuple(range(test_start, test_end))
            repeated = tuple(index for index in current_indices
                             if index in prior_test_indices)
            prior_timestamps = {
                timestamp for prior in folds
                for timestamp in prior.test_timestamps
                if timestamp is not None
            }
            repeated_timestamps = tuple(
                timestamp for timestamp in test_ts
                if timestamp is not None and timestamp in prior_timestamps
            )

            folds.append(
                WalkForwardFold(
                    index=len(folds),
                    train_range=(train_start, train_end),
                    test_range=(test_start, test_end),
                    best_config=best_config,
                    in_sample=in_sample,
                    out_of_sample=out_of_sample,
                    oos_net_profit=(
                        float(out_of_sample.net_profit)
                        if out_of_sample is not None
                        else 0.0
                    ),
                    oos_trades=(
                        int(out_of_sample.total_trades)
                        if out_of_sample is not None
                        else 0
                    ),
                    oos_sharpe=(
                        float(out_of_sample.sharpe)
                        if out_of_sample is not None
                        else 0.0
                    ),
                    oos_starting_balance=(
                        float(out_of_sample.starting_balance)
                        if out_of_sample is not None
                        and getattr(out_of_sample, "starting_balance", None) is not None
                        else None
                    ),
                    train_timestamps=train_ts,
                    test_timestamps=test_ts,
                    test_indices=current_indices,
                    repeated_test_indices=repeated,
                    repeated_test_timestamps=repeated_timestamps,
                    open_positions_at_end=open_count,
                    outcome_boundary_status=(
                        "UNVERIFIED_OPEN_POSITION_STATE" if not boundary_known
                        else "CENSORED_OPEN_POSITIONS" if open_count
                        else "NO_OPEN_POSITIONS"
                    ),
                )
            )

            i += self.step

        result = WalkForwardResult(
            folds=folds,
            train_size=self.train_size,
            test_size=self.test_size,
        )

        result.exposure_sum_trades = sum(
            fold.oos_trades for fold in folds
        )

        result.exposure_sum_net_profit = sum(
            fold.oos_net_profit for fold in folds
        )

        counts = {}
        for fold in folds:
            for index in fold.test_indices:
                counts[index] = counts.get(index, 0) + 1
        repeated_indices = tuple(sorted(
            index for index, count in counts.items() if count > 1
        ))
        intersections = []
        for left, first in enumerate(folds):
            for second in folds[left + 1:]:
                start = max(first.test_range[0], second.test_range[0])
                end = min(first.test_range[1], second.test_range[1])
                if start < end:
                    intersections.append((start, end))
        result.test_windows_overlap = bool(repeated_indices)
        result.repeated_test_indices = repeated_indices
        result.repeated_test_ranges = tuple(intersections)
        timestamp_counts = {}
        timestamp_values = {}
        for fold in folds:
            for index in fold.test_indices:
                timestamp = getattr(self.history[index], "timestamp", None)
                if timestamp is None:
                    continue
                key = (type(timestamp).__name__, repr(timestamp))
                timestamp_counts[key] = timestamp_counts.get(key, 0) + 1
                timestamp_values[key] = timestamp
        result.repeated_test_timestamps = tuple(
            timestamp_values[key] for key in sorted(timestamp_counts)
            if timestamp_counts[key] > 1
        )

        covered = sorted(set(index for fold in folds
                             for index in fold.test_indices))
        omitted = []
        cursor = folds[0].test_range[0] if folds else total
        for index in covered:
            if cursor < index:
                omitted.append((cursor, index))
            cursor = index + 1
        if cursor < total:
            omitted.append((cursor, total))
        result.omitted_test_ranges = tuple(omitted)

        all_outcomes_closed = all(
            fold.outcome_boundary_status == "NO_OPEN_POSITIONS"
            for fold in folds
        )
        state_proven = (
            self.runner_factory is not None
            and self.state_isolation_validator is not None
            and self._fold_state_isolation_verified
        )
        if state_proven:
            result.fold_state_independence = "VALIDATED_FRESH_MUTABLE_STATE"
        elif (self._fold_state_collision_detected
              or self._fold_state_contract_failed):
            result.fold_state_independence = "MUTABLE_STATE_REUSE_OR_CONTRACT_FAILURE"
        else:
            result.fold_state_independence = "ISOLATION_CONTRACT_NOT_PROVIDED"
        if result.test_windows_overlap:
            result.aggregate_semantics = "OVERLAPPING_FOLD_EXPOSURE_SUM"
        elif not state_proven:
            result.aggregate_semantics = "DISJOINT_RANGES_STATE_INDEPENDENCE_UNVERIFIED"
        elif not all_outcomes_closed:
            result.aggregate_semantics = "DISJOINT_RANGES_WITH_CENSORED_OPEN_POSITIONS"
        elif (not folds or any(fold.oos_starting_balance is None
                               for fold in folds)
              or len({fold.oos_starting_balance for fold in folds}) != 1):
            result.aggregate_semantics = "DISJOINT_FOLD_STARTING_CAPITAL_UNVERIFIED_OR_MISMATCHED"
        else:
            result.aggregate_semantics = "DISJOINT_FOLD_SUM"
            result.independent_aggregation_available = True
            result.total_trades = result.exposure_sum_trades
            result.net_profit = result.exposure_sum_net_profit

        return result
