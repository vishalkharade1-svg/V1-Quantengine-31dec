"""Check historical identity pins and the separate current unregistered snapshot."""
from __future__ import annotations

import json
from pathlib import Path


def assert_unregistered_identity(case, identities: dict, root: Path) -> None:
    root = Path(root)
    report = json.loads(
        (root / "reports" / "PHASE206_RELEASE_GATES.json").read_text(
            encoding="utf-8"
        )
    )
    current = json.loads(
        (root / "reports" / "CURRENT_STRATEGY_IDENTITY_OBSERVATION.json").read_text(
            encoding="utf-8"
        )
    )
    observation = report["strategy_identity_observation"]
    baseline = observation["phase22_registered_baseline"]
    current_observed = current["observed_current_worktree"]

    case.assertEqual(report["gates"]["strategy_identity"],
                     "BLOCKED_UNREGISTERED_CURRENT_IDENTITY_DRIFT")
    case.assertEqual(observation["status"], "OBSERVED_UNREGISTERED")
    case.assertIs(observation["approved_for_research"], False)
    case.assertEqual(
        identities["historical_phase14_pinned_hash"],
        observation["historical_phase14_pin"],
    )
    case.assertEqual(current["schema"],
                     "quantengine.strategy-identity-current-observation.v1")
    case.assertEqual(current["status"],
                     "BLOCKED_UNREGISTERED_CURRENT_IDENTITY_DRIFT")
    case.assertIs(current["approved_for_research"], False)
    case.assertIs(current["historical_phase206_report_modified"], False)
    case.assertEqual(identities["strategy_core"]["sha256"],
                     current_observed["strategy_core"])
    case.assertEqual(identities["runtime_infrastructure"]["sha256"],
                     current_observed["runtime_infrastructure"])
    case.assertEqual(
        identities["composite_legacy_9_files"]["canonical_lf_sha256"],
        current_observed["composite_legacy_9_files"],
    )
    case.assertNotEqual(current_observed["strategy_core"],
                        observation["observed_current_unregistered"]["strategy_core"])
    case.assertNotEqual(identities["strategy_core"]["sha256"],
                        baseline["strategy_core"])
    case.assertNotEqual(identities["runtime_infrastructure"]["sha256"],
                        baseline["runtime_infrastructure"])
    case.assertNotEqual(
        identities["composite_legacy_9_files"]["canonical_lf_sha256"],
        baseline["composite_legacy_9_files"],
    )
