"""Bounded process-local observations of strategy-stage invocations."""
from collections import Counter
from threading import Lock


class StageObservations:
    def __init__(self):
        self._lock = Lock()
        self._rows = {}

    def record(self, stage, outcome, timestamp, *, accepted=0, rejected=0, intents=0,
               reasons=(), observation_errors=0):
        with self._lock:
            row = self._rows.setdefault(stage, {
                "completed": 0, "failed": 0, "paused": 0, "disabled": 0,
                "validation_skipped": 0, "accepted_candidates": 0,
                "rejected_candidates": 0, "risk_intents": 0, "reasons": Counter(),
                "observation_errors": 0,
                "last_candle_timestamp": None,
            })
            row[outcome] += 1
            row["last_candle_timestamp"] = timestamp
            row["accepted_candidates"] += accepted
            row["rejected_candidates"] += rejected
            row["risk_intents"] += intents
            row["observation_errors"] += observation_errors
            for reason in reasons:
                key = str(reason)[:120]
                if key not in row["reasons"] and len(row["reasons"]) >= 50:
                    key = "OTHER"
                row["reasons"][key] += 1

    def snapshot(self):
        with self._lock:
            return {name: {**row, "reasons": dict(row["reasons"])}
                    for name, row in self._rows.items()}

    def reset(self):
        with self._lock:
            self._rows.clear()
