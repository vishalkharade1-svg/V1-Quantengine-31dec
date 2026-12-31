"""Versioned qualification policy: mandatory gates, no threshold shopping.

Defaults are documented research-governance minima (30-trade sample
floor mirrors the existing ranking threshold; positive expectancy,
profit factor > 1, modelled costs, exact reproduction and completed
walk-forward are logical necessities, not return targets). The policy
is versioned; the engine never edits it to force a candidate through.
"""
from __future__ import annotations

from dataclasses import dataclass

from core.research.strategy_lab import CLASS_A, CLASS_B

POLICY_VERSION = "autonomous-qualification/2"


@dataclass(frozen=True)
class QualificationPolicy:
    version: str = POLICY_VERSION
    min_closed_trades: int = 30
    min_processed_bars: int = 200
    multiple_testing_threshold: int = 20
    multiple_testing_min_profit_factor: float = 1.2


def _gate(name, passed, detail):
    return {"gate": name, "passed": bool(passed), "detail": str(detail)[:300]}


def evaluate(*, integrity_ok, timing_class, metrics, stressed_metrics,
             oos_summary, reproduction_verdict, policy: QualificationPolicy,
             perturbed_metrics=None, candidates_generated=0):
    """Evaluate all mandatory gates. Returns {qualified, policy_version, gates}."""
    metrics = metrics or {}
    gates = []
    gates.append(_gate("spec_and_data_integrity", integrity_ok,
                       integrity_ok or "dataset/spec validation failed"))
    gates.append(_gate(
        "timing_class",
        timing_class in (CLASS_A, CLASS_B),
        "timing class %s (A/B required)" % timing_class))
    trades = int(metrics.get("closed_trades", metrics.get("total_trades", 0)) or 0)
    bars = int(metrics.get("processed_bars", 0) or 0)
    gates.append(_gate(
        "sample_size",
        trades >= policy.min_closed_trades and bars >= policy.min_processed_bars,
        "%d closed trades, %d bars processed" % (trades, bars)))
    costs = float(metrics.get("total_modeled_costs", 0.0) or 0.0)
    gates.append(_gate("costs_modelled", costs > 0,
                       "total modeled costs %s (zero-cost results never qualify)" % costs))
    net = float(metrics.get("net_profit", 0.0) or 0.0)
    expectancy = float(metrics.get("expectancy", 0.0) or 0.0)
    pf = float(metrics.get("profit_factor", 0.0) or 0.0)
    gates.append(_gate(
        "performance_after_costs",
        net > 0 and expectancy > 0 and pf > 1.0,
        "net=%s expectancy=%s profit_factor=%s" % (net, expectancy, pf)))
    stressed = stressed_metrics or {}
    s_net = float(stressed.get("net_profit", 0.0) or 0.0)
    s_exp = float(stressed.get("expectancy", 0.0) or 0.0)
    gates.append(_gate(
        "robustness_cost_stress",
        bool(stressed) and s_net > 0 and s_exp > 0,
        "stressed-cost twin net=%s expectancy=%s" % (s_net, s_exp)))
    perturbed = perturbed_metrics or {}
    p_net = float(perturbed.get("net_profit", 0.0) or 0.0)
    p_exp = float(perturbed.get("expectancy", 0.0) or 0.0)
    gates.append(_gate(
        "period_robustness",
        bool(perturbed) and p_net > 0 and p_exp > 0,
        "second-half perturbed twin net=%s expectancy=%s" % (p_net, p_exp)))
    gates.append(_gate(
        "multiple_testing",
        candidates_generated <= policy.multiple_testing_threshold
        or pf >= policy.multiple_testing_min_profit_factor,
        "candidates_generated=%d; profit_factor=%s (searches over %d "
        "candidates require PF >= %s)"
        % (candidates_generated, pf, policy.multiple_testing_threshold,
           policy.multiple_testing_min_profit_factor)))
    oos = oos_summary or {}
    gates.append(_gate(
        "out_of_sample_walk_forward",
        bool(oos.get("completed")) and int(oos.get("folds", 0) or 0) >= 2,
        "walk-forward folds=%s completed=%s" % (oos.get("folds", 0), oos.get("completed"))))
    gates.append(_gate(
        "reproducibility",
        reproduction_verdict == "EXACT_MATCH",
        "reproduction verdict %s" % reproduction_verdict))
    return {
        "qualified": all(g["passed"] for g in gates),
        "policy_version": policy.version,
        "gates": gates,
    }
