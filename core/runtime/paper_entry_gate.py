"""Process-local authorization for new PAPER entries.

The gate does not stop candle evaluation or existing-position management.
It starts disarmed and is intentionally not persisted, so a process restart
requires a fresh authenticated operator action before new entries can route.
"""

from threading import RLock

from core.setup.strategy_key import validate_strategy_id


class PaperEntryGate:
    def __init__(self):
        self._lock = RLock()
        self._armed = set()

    def arm(self, strategy_id):
        key = validate_strategy_id(strategy_id)
        with self._lock:
            self._armed.add(key)
        return self.is_armed(key)

    def disarm(self, strategy_id):
        key = validate_strategy_id(strategy_id)
        with self._lock:
            self._armed.discard(key)
        return False

    def is_armed(self, strategy_id):
        try:
            key = validate_strategy_id(strategy_id)
        except (TypeError, ValueError):
            return False
        with self._lock:
            return key in self._armed

    def snapshot(self):
        with self._lock:
            return {"armed_strategy_ids": sorted(self._armed)}


class PaperStrategyEvaluationGate:
    """Process-local authorization to run strategy decision stages in PAPER.

    Market/structure stages continue while stopped. The realtime PAPER
    lifecycle may keep strategy stages enabled for an already-open position
    so existing management signals remain available. A restart starts stopped.
    """

    def __init__(self):
        self._lock = RLock()
        self._running = set()

    def start(self, strategy_id):
        key = validate_strategy_id(strategy_id)
        with self._lock:
            self._running.add(key)
        return True

    def stop(self, strategy_id):
        key = validate_strategy_id(strategy_id)
        with self._lock:
            self._running.discard(key)
        return False

    def is_running(self, strategy_id):
        try:
            key = validate_strategy_id(strategy_id)
        except (TypeError, ValueError):
            return False
        with self._lock:
            return key in self._running

    def snapshot(self):
        with self._lock:
            return {"running_strategy_ids": sorted(self._running)}
