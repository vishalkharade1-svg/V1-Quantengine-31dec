import json
import os
from pathlib import Path

import pytest

from core.backtesting.accounting import risk_reward_allowed, selected_target_price
from core.risk.trading_policy import (
    TradingPolicy,
    TradingPolicyManager,
    policy_for_context,
)


def sid(ch):
    return "strat_" + ch * 32


def register(manager, strategy_id, denominator=None):
    definition = manager.register_definition(
        strategy_id=strategy_id, name="Test strategy", strategy_version="1.0.0",
        symbols=["BTCUSDT"], timeframes=["1m"], status="CONFIGURATION_REQUIRED",
        denominator=denominator,
    )
    # Test helper chooses and persists an explicit target, then uses the
    # explicit two-step PAPER readiness transition. Production registration
    # itself never activates a strategy.
    if denominator is None:
        manager.set_strategy(strategy_id, 20)
    definition = manager.transition_status(strategy_id, "REGISTERED",
        expected_metadata_version=definition.metadata_version)
    manager.transition_status(strategy_id, "PAPER_READY",
        expected_metadata_version=definition.metadata_version)
    return manager.definition_for(strategy_id)


def test_new_strategy_default_and_selected_ratio_domain():
    policy = TradingPolicy().validate()
    assert (policy.rr_numerator, policy.rr_denominator) == (0.5, 20)
    assert policy.effective_reward_risk == 40
    for denominator in range(1, 21):
        selected = TradingPolicy(rr_denominator=denominator).validate()
        assert selected.effective_reward_risk == denominator * 2
        assert risk_reward_allowed(denominator * 2, policy=selected)
        assert not risk_reward_allowed(denominator * 2 - 0.01, policy=selected)


@pytest.mark.parametrize("kwargs", [
    {"rr_denominator": 0}, {"rr_denominator": 21},
    {"rr_denominator": 1.5}, {"rr_denominator": True},
    {"rr_numerator": 1.0}, {"rr_numerator": float("nan")},
    {"rr_numerator": float("inf")},
])
def test_invalid_ratio_components_are_rejected(kwargs):
    with pytest.raises((TypeError, ValueError)):
        TradingPolicy(**kwargs).validate()


def test_strategy_override_is_independent_persistent_and_resettable(tmp_path):
    path = tmp_path / "policy.json"
    manager = TradingPolicyManager(path)
    first, second = sid("a"), sid("b")
    register(manager, first)
    register(manager, second)
    assert manager.get(first).rr_denominator == 20
    assert manager.get(second).rr_denominator == 20
    manager.set_strategy(first, 4)
    assert manager.get(first).rr_denominator == 4
    assert manager.get(second).rr_denominator == 20
    assert TradingPolicyManager(path).get(first).rr_denominator == 4
    manager.reset_strategy(first)
    assert manager.definition_for(first).status == "PAPER_READY"
    assert manager.get(first).rr_denominator == 20


@pytest.mark.parametrize("invalid", [None, "", "LIMIT_RETEST", "strat_" + "A" * 32])
def test_missing_or_noncanonical_strategy_identity_fails_closed(tmp_path, invalid):
    with pytest.raises(ValueError):
        TradingPolicyManager(tmp_path / "policy.json").get(invalid)


def test_legacy_bounds_are_preserved_and_never_inferred_as_a_target(tmp_path):
    from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID
    path = tmp_path / "legacy.json"
    original = b'{"global":{"min_rr":1.0,"max_rr":20.0},"instruments":{}}\n'
    path.write_bytes(original)
    manager = TradingPolicyManager(path)
    definition = manager.register_definition(
        strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID, name="Built-in",
        strategy_version="1.0.0", symbols=["BTCUSDT"], timeframes=["1m"],
        status="CONFIGURATION_REQUIRED")
    assert definition.status == "CONFIGURATION_REQUIRED"
    with pytest.raises(ValueError, match="explicit strategy R:R"):
        manager.get(INSTITUTIONAL_PIPELINE_STRATEGY_ID)
    manager.set_strategy(INSTITUTIONAL_PIPELINE_STRATEGY_ID, 7)
    definition = manager.definition_for(INSTITUTIONAL_PIPELINE_STRATEGY_ID)
    definition = manager.transition_status(INSTITUTIONAL_PIPELINE_STRATEGY_ID, "REGISTERED",
        expected_metadata_version=definition.metadata_version)
    manager.transition_status(INSTITUTIONAL_PIPELINE_STRATEGY_ID, "PAPER_READY",
        expected_metadata_version=definition.metadata_version)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["schema_version"] == 5
    assert saved["strategies"][INSTITUTIONAL_PIPELINE_STRATEGY_ID]["rr_denominator"] == 7
    assert saved["global_default"]["rr_denominator"] == 20
    assert saved["legacy_evidence"]["original_bytes_base64"]
    assert TradingPolicyManager(path).get(INSTITUTIONAL_PIPELINE_STRATEGY_ID).rr_denominator == 7


def test_bad_v2_configuration_fails_closed(tmp_path):
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({
        "schema_version": 2,
        "global_default": {"rr_numerator": 0.5, "rr_denominator": 21},
        "strategies": {},
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid persisted trading policy"):
        TradingPolicyManager(path)


def test_target_geometry_uses_literal_0_5_n_for_both_sides():
    policy = TradingPolicy(rr_denominator=5).validate()
    assert selected_target_price("BULLISH", 100, 90, policy) == 200
    assert selected_target_price("BEARISH", 200, 210, policy) == 100


def test_paper_capture_must_match_strategy_identity(tmp_path):
    from types import SimpleNamespace

    manager = TradingPolicyManager(tmp_path / "policy.json")
    register(manager, sid("d"))
    capture = manager.capture(sid("d"), "BTCUSDT")
    context = SimpleNamespace(policy_capture=capture)
    assert policy_for_context(sid("d"), context) == capture.policy
    with pytest.raises(ValueError, match="identity mismatch"):
        policy_for_context(sid("e"), context)


def test_historical_frozen_rr_constant_is_unchanged():
    from core.research.strategy_identity import FROZEN_ERA_MIN_RR
    assert FROZEN_ERA_MIN_RR == 6.0


def test_default_policy_path_remains_repository_anchored():
    from core.risk import trading_policy as module

    assert os.path.isabs(str(module._POLICY_PATH))
    repo_root = Path(module.__file__).resolve().parents[2]
    assert module._POLICY_PATH == repo_root / "data" / "runtime" / "risk_policy_overrides.json"
    assert TradingPolicyManager().path == module._POLICY_PATH


def test_registry_versions_capture_explicit_definition_and_policy_changes(tmp_path):
    manager = TradingPolicyManager(tmp_path / "policy.json")
    strategy_id = sid("e")
    definition = register(manager, strategy_id)
    assert definition.metadata_version == 3
    assert definition.policy_version == 2
    assert manager.snapshot()["definitions"][strategy_id]["policy_saved"]
    captured = manager.capture(strategy_id, "BTCUSDT")
    assert captured.strategy_version == "1.0.0"
    assert captured.policy_version == 2
    assert captured.metadata_version == 3
    assert captured.policy.rr_denominator == 20

    updated = manager.update_definition(strategy_id, name="Renamed test strategy",
                                        strategy_version="2.0.0",
                                        expected_metadata_version=3)
    assert updated.metadata_version == 4
    assert updated.policy_version == 2
    manager.set_strategy(strategy_id, 5, expected_policy_version=2)
    current = manager.definition_for(strategy_id)
    assert current.metadata_version == 4
    assert current.policy_version == 3
    current = manager.transition_status(strategy_id, "REGISTERED",
        expected_metadata_version=current.metadata_version)
    manager.transition_status(strategy_id, "PAPER_READY",
        expected_metadata_version=current.metadata_version)
    assert captured.policy_version == 2
    assert len(manager.definition_versions(strategy_id)) == 6


def test_registry_audit_tamper_fails_closed_on_reload(tmp_path):
    path = tmp_path / "policy.json"
    manager = TradingPolicyManager(path)
    register(manager, sid("f"))
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["registry_audit"][0]["operation"] = "ALTERED"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid persisted trading policy"):
        TradingPolicyManager(path)


def test_registry_registration_persist_failure_leaves_no_partial_definition(tmp_path, monkeypatch):
    manager = TradingPolicyManager(tmp_path / "policy.json")
    def fail_persist():
        raise OSError("injected persistence failure")
    monkeypatch.setattr(manager, "_persist", fail_persist)
    with pytest.raises(OSError, match="injected persistence failure"):
        register(manager, sid("8"))
    with pytest.raises(ValueError, match="definition"):
        manager.definition_for(sid("8"))
    assert sid("8") not in manager.snapshot()["registered_strategy_ids"]
    assert manager.snapshot()["registry_audit"] == []


def test_valid_but_unregistered_identity_does_not_implicitly_resolve(tmp_path):
    manager = TradingPolicyManager(tmp_path / "policy.json")
    with pytest.raises(ValueError, match="explicit strategy definition"):
        manager.get(sid("9"))


def test_policy_capture_enforces_registered_scope(tmp_path):
    manager = TradingPolicyManager(tmp_path / "policy.json")
    strategy_id = sid("a")
    register(manager, strategy_id)
    assert manager.capture(strategy_id, "BTC/USDT", "1M").symbol == "BTCUSDT"
    with pytest.raises(ValueError, match="outside the registered strategy scope"):
        manager.capture(strategy_id, "ETHUSDT", "1m")
    with pytest.raises(ValueError, match="outside the registered strategy scope"):
        manager.capture(strategy_id, "BTCUSDT", "5m")
