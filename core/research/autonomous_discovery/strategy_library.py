"""Approved research strategy library: qualified-only, append-only, hash-chained."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from core.research.strategy_lab import canonical_sha256


class LibraryError(ValueError):
    pass


class StrategyLibrary:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._entries = []
        self._events = []
        self._load()

    def _load(self):
        if not self.path.exists():
            return
        previous = ""
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            digest = record.get("entry_sha256")
            body = {k: v for k, v in record.items() if k != "entry_sha256"}
            if canonical_sha256(body) != digest or record.get("prev_sha256") != previous:
                raise LibraryError("strategy library hash chain is broken")
            previous = digest
            if record.get("kind") == "ENTRY":
                self._entries.append(record)
            elif record.get("kind") == "EVENT":
                self._events.append(record)

    def _append(self, record):
        previous = self._entries[-1]["entry_sha256"] if self._entries else ""
        if self._events and not self._entries:
            previous = ""
        # Chain over the last appended record of either kind.
        last = None
        if self.path.exists():
            lines = [l for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]
            if lines:
                last = json.loads(lines[-1]).get("entry_sha256", "")
        record = {**record, "prev_sha256": last or ""}
        record["entry_sha256"] = canonical_sha256(record)
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return record

    def admit(self, *, candidate, metrics, timing_class, policy_version,
              gates, experiment_job_id, output_fingerprint):
        if not (isinstance(gates, dict) and gates.get("qualified")):
            raise LibraryError("only fully qualified strategies may enter the library")
        library_id = "lib-" + canonical_sha256({
            "candidate": candidate.get("fingerprint"),
            "policy": policy_version,
        })[:24]
        with self._lock:
            for entry in self._entries:
                if entry.get("library_id") == library_id \
                        and self._status(entry["library_id"]) == "ACTIVE":
                    raise LibraryError("strategy version already admitted: %s" % library_id)
            record = self._append({
                "kind": "ENTRY",
                "library_id": library_id,
                "status_on_admission": "ACTIVE",
                "candidate": candidate,
                "metrics": metrics,
                "data_timing_class": timing_class,
                "qualification_policy_version": policy_version,
                "qualification_gates": gates.get("gates", []),
                "experiment_job_id": experiment_job_id,
                "output_fingerprint": output_fingerprint,
            })
            self._entries.append(record)
            return record

    def _status(self, library_id):
        status = "ACTIVE"
        for event in self._events:
            if event.get("library_id") == library_id:
                status = event.get("status", status)
        return status

    def retire(self, library_id, reason, *, status="RETIRED"):
        if status not in ("RETIRED", "STALE", "INVALIDATED"):
            raise LibraryError("unsupported library status: %s" % status)
        with self._lock:
            if not any(e.get("library_id") == library_id for e in self._entries):
                raise LibraryError("library entry not found: %s" % library_id)
            record = self._append({
                "kind": "EVENT", "library_id": library_id,
                "status": status, "reason": str(reason)[:300],
            })
            self._events.append(record)
            return record

    def list_entries(self, *, symbol=None, status="ACTIVE"):
        out = []
        for entry in self._entries:
            current = self._status(entry["library_id"])
            if status is not None and current != status:
                continue
            candidate = entry.get("candidate") or {}
            if symbol is not None and candidate.get("symbol") != symbol:
                continue
            out.append({**entry, "current_status": current})
        return out

    def get(self, library_id):
        for entry in self._entries:
            if entry.get("library_id") == library_id:
                return {**entry, "current_status": self._status(library_id)}
        return None
