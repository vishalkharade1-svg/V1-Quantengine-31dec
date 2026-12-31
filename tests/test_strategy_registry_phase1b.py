from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.risk.strategy_registry import RegistryConflict, StrategyRegistryService
from core.risk.trading_policy import TradingPolicyManager
from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID


def sid(ch):
    return "strat_" + ch * 32


def request(ch="a", **overrides):
    value = {"strategy_id": sid(ch), "name": "Research strategy",
             "description": "Explicitly registered test definition",
             "strategy_type": "RULE_BASED", "strategy_version": "1.0.0",
             "implementation_ref": "core/setup/trade_setup_builder.py",
             "symbols": ["BTCUSDT"], "timeframes": ["1m"],
             "status": "CONFIGURATION_REQUIRED"}
    value.update(overrides)
    return value


def test_registration_is_idempotent_nonactive_and_does_not_select_policy(tmp_path):
    manager = TradingPolicyManager(tmp_path / "policy.json")
    service = StrategyRegistryService(manager)
    first = service.register(request())
    assert first["result"] == "REGISTERED"
    assert first["definition"]["status"] == "CONFIGURATION_REQUIRED"
    assert manager.snapshot()["definitions"][sid("a")]["selected_policy"] is None
    with pytest.raises(ValueError, match="explicit strategy R:R"):
        manager.get(sid("a"))
    with pytest.raises(ValueError, match="not PAPER_READY"):
        manager.capture(sid("a"), "BTCUSDT", "1m")
    assert service.register(request())["result"] == "ALREADY_REGISTERED"
    with pytest.raises(RegistryConflict):
        service.register(request(name="different"))
    assert len(manager.definition_versions(sid("a"))) == 1


@pytest.mark.parametrize("changes", [
    {"strategy_id": "bad"}, {"strategy_version": "v1"},
    {"symbols": []}, {"timeframes": []}, {"symbols": ["btc/usdt"]},
    {"timeframes": ["1fortnight"]}, {"implementation_ref": "../secret"},
    {"status": "LIVE_ENABLED"}, {"status": "PAPER_READY"},
])
def test_registration_rejects_invalid_identity_scope_and_status(tmp_path, changes):
    service = StrategyRegistryService(TradingPolicyManager(tmp_path / "policy.json"))
    with pytest.raises(ValueError):
        service.register(request(**changes))


def test_explicit_policy_status_transitions_versions_and_capture_history(tmp_path):
    manager = TradingPolicyManager(tmp_path / "policy.json")
    service = StrategyRegistryService(manager)
    service.register(request())
    manager.set_strategy(sid("a"), 5)
    d = manager.definition_for(sid("a"))
    d = manager.transition_status(sid("a"), "REGISTERED",
                                  expected_metadata_version=d.metadata_version)
    d = manager.transition_status(sid("a"), "PAPER_READY",
                                  expected_metadata_version=d.metadata_version)
    capture = manager.capture(sid("a"), "BTCUSDT", "1m")
    assert capture.policy.rr_denominator == 5
    assert capture.strategy_version == "1.0.0"
    with pytest.raises(ValueError, match="stale metadata"):
        manager.transition_status(sid("a"), "DISABLED", expected_metadata_version=1)
    changed = service.update(sid("a"), {"expected_metadata_version": d.metadata_version,
        "strategy_version": "2.0.0", "name": "Renamed strategy"})
    assert changed.strategy_version == "2.0.0"
    assert changed.status == "CONFIGURATION_REQUIRED"
    versions = manager.definition_versions(sid("a"))
    assert len(versions) == 4
    assert versions[1]["definition"]["strategy_version"] == "1.0.0"
    assert capture.strategy_version == "1.0.0"
    assert manager.definition_for(sid("a")).strategy_version == "2.0.0"
    reloaded = TradingPolicyManager(tmp_path / "policy.json")
    assert reloaded.definition_for(sid("a")).strategy_version == "2.0.0"
    assert len(reloaded.definition_versions(sid("a"))) == 4


def test_scope_update_requires_trade_evidence_and_blocks_open_trade(tmp_path):
    manager = TradingPolicyManager(tmp_path / "policy.json")
    service = StrategyRegistryService(manager, open_trades_provider=lambda: None)
    service.register(request())
    with pytest.raises(ValueError, match="cannot be verified"):
        service.update(sid("a"), {"expected_metadata_version": 1,
            "strategy_version": "2.0.0", "symbols": ["ETHUSDT"]})
    trade = type("Trade", (), {"strategy_id": sid("a"), "status": "OPEN"})()
    service = StrategyRegistryService(manager, open_trades_provider=lambda: [trade])
    with pytest.raises(ValueError, match="open trades"):
        service.update(sid("a"), {"expected_metadata_version": 1,
            "strategy_version": "2.0.0", "symbols": ["ETHUSDT"]})
    service = StrategyRegistryService(manager, open_trades_provider=lambda: [])
    updated = service.update(sid("a"), {"expected_metadata_version": 1,
        "strategy_version": "2.0.0", "symbols": ["ETHUSDT"]})
    assert updated.symbols == ("ETHUSDT",)
    assert manager.definition_versions(sid("a"))[0]["definition"]["symbols"] == ["BTCUSDT"]


def test_policy_stale_write_is_rejected_and_reset_requires_configuration_again(tmp_path):
    manager = TradingPolicyManager(tmp_path / "policy.json")
    StrategyRegistryService(manager).register(request())
    with pytest.raises(ValueError, match="stale policy"):
        manager.set_strategy(sid("a"), 7, expected_policy_version=99)
    manager.set_strategy(sid("a"), 7, expected_policy_version=1)
    d = manager.definition_for(sid("a"))
    d = manager.transition_status(sid("a"), "REGISTERED",
                                  expected_metadata_version=d.metadata_version)
    d = manager.transition_status(sid("a"), "PAPER_READY",
                                  expected_metadata_version=d.metadata_version)
    manager.reset_strategy(sid("a"), expected_policy_version=d.policy_version)
    assert manager.definition_for(sid("a")).status == "CONFIGURATION_REQUIRED"
    with pytest.raises(ValueError):
        manager.get(sid("a"))


def test_audit_export_independent_verifier_detects_tampering(tmp_path):
    manager = TradingPolicyManager(tmp_path / "policy.json")
    StrategyRegistryService(manager).register(request())
    manager.update_definition(sid("a"), strategy_version="2.0.0",
                              expected_metadata_version=1, name="Version two")
    export = manager.export_registry_audit()
    checkpoint = manager.checkpoint_registry_export(export)
    assert StrategyRegistryService.verify_export(export)["valid"]
    assert StrategyRegistryService.verify_export(export, checkpoint)["valid"]
    assert TradingPolicyManager(tmp_path / "policy.json").export_registry_audit()["registry_id"] == export["registry_id"]
    other = TradingPolicyManager(tmp_path / "other.json")
    StrategyRegistryService(other).register(request("b"))
    assert not StrategyRegistryService.verify_export(other.export_registry_audit(), checkpoint)["valid"]
    changed_checkpoint = json.loads(json.dumps(checkpoint))
    changed_checkpoint["terminal_hash"] = "0" * 64
    assert not StrategyRegistryService.verify_export(export, changed_checkpoint)["valid"]
    altered = json.loads(json.dumps(export))
    altered["events"][0]["operation"] = "ALTERED"
    assert not StrategyRegistryService.verify_export(altered)["valid"]
    deleted = json.loads(json.dumps(export))
    deleted["events"] = []
    assert not StrategyRegistryService.verify_export(deleted)["valid"]
    reordered = json.loads(json.dumps(export))
    reordered["events"].append(reordered["events"].pop(0))
    assert not StrategyRegistryService.verify_export(reordered)["valid"]
    duplicated = json.loads(json.dumps(export))
    duplicated["events"].append(dict(duplicated["events"][0]))
    assert not StrategyRegistryService.verify_export(duplicated)["valid"]
    assert StrategyRegistryService.verify_export(export)["valid"]


def test_builtin_migration_preview_is_read_only_and_registration_has_no_target(tmp_path):
    path = tmp_path / "legacy.json"
    original = b'{"global":{"min_rr":1,"max_rr":20},"instruments":{}}\n'
    path.write_bytes(original)
    manager = TradingPolicyManager(path)
    service = StrategyRegistryService(manager, open_trades_provider=lambda: [],
        runtime_symbols=["BTCUSDT"], runtime_timeframes=["1m"])
    before = path.read_bytes()
    preview = service.builtin_preview()
    assert preview["registration_safe"] is True
    assert preview["policy_available"] is False
    assert path.read_bytes() == before
    payload = {"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
        "name": "InstitutionalPipeline", "strategy_version": "1.0.0",
        "strategy_type": "BUILT_IN", "implementation_ref": "core/runtime/paper_main.py",
        "symbols": ["BTCUSDT"], "timeframes": ["1m"],
        "status": "CONFIGURATION_REQUIRED"}
    result = service.register_builtin(payload)
    assert result["definition"]["status"] == "CONFIGURATION_REQUIRED"
    with pytest.raises(ValueError, match="explicit strategy R:R"):
        manager.get(INSTITUTIONAL_PIPELINE_STRATEGY_ID)
    assert manager.snapshot()["definitions"][INSTITUTIONAL_PIPELINE_STRATEGY_ID]["selected_policy"] is None
    with pytest.raises(RegistryConflict):
        service.register_builtin(payload)
    reloaded = TradingPolicyManager(path)
    assert reloaded.definition_for(INSTITUTIONAL_PIPELINE_STRATEGY_ID).status == "CONFIGURATION_REQUIRED"
    assert reloaded.snapshot()["definitions"][INSTITUTIONAL_PIPELINE_STRATEGY_ID]["selected_policy"] is None


def test_persisted_registry_history_tampering_fails_closed(tmp_path):
    path = tmp_path / "policy.json"
    manager = TradingPolicyManager(path)
    StrategyRegistryService(manager).register(request())
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["definition_versions"][sid("a")][0]["definition"]["name"] = "tampered"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid persisted trading policy"):
        TradingPolicyManager(path)
