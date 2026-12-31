"""Deterministic, evidence-linked research role views.

These views organize already captured research evidence for the optional
language-model interpreter. They do not add market claims, score or promote a
strategy, or change the campaign's experiment set.
"""

from __future__ import annotations

import math


def _finite_number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


def build_agent_role_views(*, campaign, dataset, jobs, evidence_report,
                           researcher_report, source_pair=None):
    """Return factual role-scoped summaries with exact allowlisted references."""
    generation = campaign.get("generation_config", {})
    validation = generation.get("dataset_validation", {})
    if source_pair is None:
        source_pair = {
            "dataset_sha256": validation.get("dataset_sha256"),
            "opportunity_sha256": validation.get("opportunity_sha256"),
        }
    if (not isinstance(source_pair, dict)
            or not isinstance(source_pair.get("dataset_sha256"), str)
            or not isinstance(source_pair.get("opportunity_sha256"), str)):
        raise ValueError("agent role views require a bound dataset and opportunity pair")
    dataset_ref = "dataset:" + source_pair["dataset_sha256"]
    archive_ref = "opportunity_archive:" + source_pair["opportunity_sha256"]
    campaign_ref = "campaign:" + str(campaign.get("campaign_id", ""))
    variations = campaign.get("variations", [])
    if not isinstance(variations, list):
        variations = []

    raw = dataset.get("payload", {}).get("raw", [])
    timestamps = dataset.get("timestamps", [])
    closes = [row.get("close") for row in raw if isinstance(row, dict)]
    close_return_pct = None
    if len(closes) >= 2 and all(_finite_number(value) for value in (closes[0], closes[-1])) and float(closes[0]) > 0:
        close_return_pct = (float(closes[-1]) / float(closes[0]) - 1.0) * 100.0
    market = {
        "instrument": dataset.get("symbol"),
        "timeframe": dataset.get("timeframe"),
        "bar_count": len(timestamps),
        "first_timestamp": timestamps[0] if timestamps else None,
        "last_timestamp": timestamps[-1] if timestamps else None,
        "first_to_last_close_change_pct": close_return_pct,
        "source_status": validation.get("data_provenance", "UNKNOWN"),
        "regime_classification": "NOT_ESTABLISHED",
    }

    hypotheses = researcher_report.get("hypotheses", [])
    recommendations = researcher_report.get("recommendations", [])
    if not isinstance(hypotheses, list):
        hypotheses = []
    if not isinstance(recommendations, list):
        recommendations = []
    detail_by_job = {
        row.get("job_id"): row for row in evidence_report.get("variations", [])
        if isinstance(row, dict) and row.get("job_id")
    }
    metric_fields = ("settled", "filled", "expectancy", "net_profit",
                     "profit_factor", "max_drawdown", "trades", "wins", "losses")
    linked = []
    for job in jobs:
        refs = []
        if job.get("job_id"):
            refs.append("job:" + str(job["job_id"]))
        if job.get("result_sha256"):
            refs.append("result:" + str(job["result_sha256"]))
        linked.append({
            "job_id": job.get("job_id"),
            "variation_id": job.get("variation_id"),
            "experiment_id": job.get("experiment_id"),
            "result_sha256": job.get("result_sha256"),
            "status": job.get("status"),
            "metrics": _compact_metrics(job.get("metrics"), metric_fields),
            "outcome_categories": detail_by_job.get(job.get("job_id"), {}).get(
                "outcome_categories", {}),
            "outcome_diagnostics": detail_by_job.get(job.get("job_id"), {}).get(
                "outcome_diagnostics", {}),
            "evidence_refs": refs,
        })
    if not linked:
        linked = [{
            "job_id": row.get("job_id"),
            "variation_id": row.get("variation_id"),
            "experiment_id": row.get("experiment_id"),
            "result_sha256": row.get("result_sha256"),
            "status": row.get("status"),
            "metrics": _compact_metrics(row.get("metrics"), metric_fields),
            "outcome_categories": row.get("outcome_categories", {}),
            "outcome_diagnostics": row.get("outcome_diagnostics", {}),
            "evidence_refs": (["job:" + str(row["job_id"])] if row.get("job_id") else []),
        } for row in evidence_report.get("variations", []) if isinstance(row, dict)]

    status_counts = {}
    for row in linked:
        state = str(row.get("status") or "UNKNOWN")
        status_counts[state] = status_counts.get(state, 0) + 1
    expectancy_extremes = _expectancy_extremes(linked)
    evidence_gaps = list(evidence_report.get("evidence_gaps", []))
    sample = linked[:24]
    metric_ranges = _metric_ranges(linked)
    jobs_by_experiment = {
        row.get("experiment_id"): row for row in linked
        if isinstance(row.get("experiment_id"), str) and row.get("experiment_id")
    }
    recommendation_observations = []
    recommendation_refs = set()
    for item in recommendations:
        if not isinstance(item, dict):
            continue
        evidence = item.get("evidence", [])
        if not isinstance(evidence, list):
            evidence = []
        experiment_ids = sorted({
            row.get("experiment_id") for row in evidence
            if isinstance(row, dict) and isinstance(row.get("experiment_id"), str)
            and row.get("experiment_id")
        })
        refs = [campaign_ref, dataset_ref, archive_ref]
        refs.extend("experiment:" + value for value in experiment_ids)
        for experiment_id in experiment_ids:
            linked_job = jobs_by_experiment.get(experiment_id, {})
            if linked_job.get("job_id"):
                refs.append("job:" + str(linked_job["job_id"]))
            if linked_job.get("result_sha256"):
                refs.append("result:" + str(linked_job["result_sha256"]))
        recommendation_refs.update(refs)
        recommendation_observations.append({
            "recommendation_id": item.get("recommendation_id"),
            "hypothesis_id": item.get("hypothesis_id"),
            "status": item.get("status"),
            "question": item.get("question"),
            "statement": item.get("statement"),
            "next_step": item.get("next_step"),
            "evidence": evidence,
            "experiment_ids": experiment_ids,
            "evidence_refs": sorted(set(refs)),
            "is_production_directive": False,
        })

    return [
        {
            "role": "Market Analyst",
            "status": "DESCRIPTIVE_OBSERVATION",
            "observations": [market],
            "evidence_refs": [dataset_ref],
            "limitations": ["Local candle source is unverified; this summary does not authenticate the provider or classify a market regime."],
        },
        {
            "role": "Pattern Researcher",
            "status": "HYPOTHESES_ONLY" if hypotheses else "INSUFFICIENT_EVIDENCE",
            "observations": [{"hypothesis_id": item.get("hypothesis_id"),
                              "question": item.get("question"),
                              "statement": item.get("statement")}
                             for item in hypotheses],
            "evidence_refs": [archive_ref],
            "limitations": ["These are deterministic research hypotheses from the recorded opportunity population, not established recurring patterns."],
        },
        {
            "role": "Strategy Designer",
            "status": "CONTROLLED_VARIATIONS_RECORDED" if variations else "NO_VARIATIONS",
            "observations": [{"variation_id": item.get("variation_id"),
                              "fingerprint": item.get("fingerprint"),
                              "overrides": item.get("configuration", {}).get("overrides", {})
                              if isinstance(item.get("configuration"), dict) else {}}
                             for item in variations],
            "evidence_refs": [campaign_ref],
            "limitations": ["Only the saved parameter variations are exposed; this role does not edit the original strategy or create unsupported rule semantics."],
        },
        {
            "role": "Performance Analyst",
            "status": "RESULTS_RECORDED" if linked else "NO_RESULTS",
            "observations": {"job_count": len(linked),
                             "job_status_counts": status_counts,
                             "numeric_metric_ranges": metric_ranges,
                             "highest_observed_expectancy": expectancy_extremes["highest"],
                             "lowest_observed_expectancy": expectancy_extremes["lowest"],
                             "sample_job_rows": sample},
            "evidence_refs": sorted({campaign_ref, *[ref for item in sample for ref in item["evidence_refs"]]}),
            "limitations": ["Per-run rows are sampled here; the persisted campaign report retains the complete set. Counterfactual metrics use unverified inputs and omit campaign execution costs; they are not profitability evidence."],
        },
        {
            "role": "Failure Analyst",
            "status": "FAILURES_RECORDED" if status_counts.get("FAILED", 0) else "NO_FAILED_JOBS_RECORDED",
            "observations": {"job_status_counts": status_counts,
                             "highest_observed_expectancy": expectancy_extremes["highest"],
                             "lowest_observed_expectancy": expectancy_extremes["lowest"],
                             "sample_job_ids": [item.get("job_id") for item in sample],
                             "outcome_category_counts": _sum_categories(linked),
                             "outcome_result_counts": _sum_diagnostic_counts(
                                 linked, "result_counts"),
                             "exit_reason_counts": _sum_diagnostic_counts(
                                 linked, "exit_reason_counts"),
                             "warning_counts": _sum_diagnostic_counts(
                                 linked, "warning_counts"),
                             "sample_losing_opportunity_ids": _sample_losing_ids(linked)},
            "evidence_refs": sorted({campaign_ref, *[ref for item in sample for ref in item["evidence_refs"]]}),
            "limitations": ["A missing failed-job count does not imply that a candidate succeeded; outcome categories remain separate from execution failures."],
        },
        {
            "role": "Regime Analyst",
            "status": "BLOCKED_MISSING_VERIFIED_REGIME_LABELS",
            "observations": [],
            "evidence_refs": [dataset_ref, archive_ref],
            "limitations": ["No authenticated regime labels or verified regime-specific observations were supplied; no regime comparison is claimed."],
        },
        {
            "role": "Research Coordinator",
            "status": "NEXT_STEPS_ADVISORY_ONLY",
            "observations": recommendation_observations,
            "evidence_refs": sorted(recommendation_refs or {
                campaign_ref, dataset_ref, archive_ref,
            }),
            "evidence_gaps": evidence_gaps,
            "limitations": ["The coordinator does not schedule, promote, or activate a strategy automatically."],
        },
    ]


def _compact_metrics(metrics, fields):
    if not isinstance(metrics, dict):
        return {}
    return {key: metrics[key] for key in fields if key in metrics}


def _sum_categories(linked):
    totals = {}
    for item in linked:
        categories = item.get("outcome_categories", {})
        if not isinstance(categories, dict):
            continue
        for category, count in categories.items():
            if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
                totals[str(category)] = totals.get(str(category), 0) + count
    return dict(sorted(totals.items()))


def _metric_ranges(linked):
    values = {}
    for item in linked:
        metrics = item.get("metrics", {})
        if not isinstance(metrics, dict):
            continue
        for key, value in metrics.items():
            if _finite_number(value):
                values.setdefault(key, []).append(float(value))
    return {key: {"count": len(samples), "min": min(samples), "max": max(samples)}
            for key, samples in sorted(values.items())}


def _expectancy_extremes(linked):
    """Summarize comparable campaign expectancy extremes without ranking claims."""
    observed = []
    for item in linked:
        metrics = item.get("metrics", {})
        expectancy = metrics.get("expectancy") if isinstance(metrics, dict) else None
        if (item.get("status") == "COMPLETED" and _finite_number(expectancy)
                and item.get("job_id")):
            observed.append((float(expectancy), str(item["job_id"]), item))
    observed.sort(key=lambda row: (row[0], row[1]))

    def compact(row):
        if row is None:
            return None
        value, job_id, item = row
        return {
            "job_id": job_id,
            "variation_id": item.get("variation_id"),
            "expectancy": value,
            "evidence_refs": list(item.get("evidence_refs", [])),
            "interpretation": "Highest/lowest observed campaign expectancy only; not a validated winner or profitability claim.",
        }

    return {"highest": compact(observed[-1] if observed else None),
            "lowest": compact(observed[0] if observed else None)}


def _sum_diagnostic_counts(linked, field):
    totals = {}
    for item in linked:
        diagnostics = item.get("outcome_diagnostics", {})
        counts = diagnostics.get(field, {}) if isinstance(diagnostics, dict) else {}
        if not isinstance(counts, dict):
            continue
        for name, count in counts.items():
            if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
                totals[str(name)] = totals.get(str(name), 0) + count
    return dict(sorted(totals.items()))


def _sample_losing_ids(linked, limit=100):
    values = []
    for item in linked:
        diagnostics = item.get("outcome_diagnostics", {})
        ids = diagnostics.get("losing_opportunity_ids_sample", []) if isinstance(diagnostics, dict) else []
        if isinstance(ids, list):
            values.extend(str(value) for value in ids if isinstance(value, str))
    return sorted(set(values))[:limit]
