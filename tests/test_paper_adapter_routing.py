from unittest.mock import patch

import pytest

from tests import test_paper_runtime_h3_lifecycle as fixtures


@pytest.mark.parametrize("adapter_result", ["accept", "refuse", "wrong_identity", "error"])
def test_active_paper_routes_through_adapter_before_simulation(tmp_path, adapter_result):
    pipeline = fixtures.Pipeline(fixtures.make_order())
    runtime = fixtures.PaperRuntime(
        pipeline.instrument, pipeline, lifecycle_store_path=tmp_path / "paper.sqlite3"
    )
    manager = fixtures.Manager()
    original_execute = runtime.port.execute

    def execute(order):
        if adapter_result == "error":
            raise ValueError("test adapter failure")
        if adapter_result == "refuse":
            return {"success": False}
        if adapter_result == "wrong_identity":
            return {"success": True, "response": {"mode": "paper", "order_id": "other"}}
        return original_execute(order)

    simulator = runtime._engine._simulator
    try:
        with patch("core.risk.trading_policy.trading_policy_manager", return_value=manager), \
             patch.object(runtime.port, "execute", side_effect=execute) as adapter, \
             patch.object(simulator, "open_trade", wraps=simulator.open_trade) as fill:
            runtime.process_closed_candle(fixtures.Candle(1000))
        order = pipeline.context.order_registry.get("H3-ORDER")
        adapter.assert_called_once_with(order)
        if adapter_result == "accept":
            fill.assert_called_once()
            assert runtime.port.executed == [order]
            assert order.status == fixtures.FILLED
            assert runtime.current_trade.order_id == order.order_id
        else:
            fill.assert_not_called()
            assert runtime.current_trade is None
            assert order.status == fixtures.REJECTED
    finally:
        runtime.retire()
