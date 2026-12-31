"""Single-writer worker lease for persistent cloud/local collectors.

File-backed lease with heartbeat expiry. A second collector must not
start while a non-expired lease is held by another owner. Expired
leases are recoverable (takeover after expiry), never silently
concurrent. This is the ownership primitive referenced by the cloud
worker entrypoint; in-memory locks alone are never sufficient.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path


class LeaseHeldError(RuntimeError):
    pass


def _now():
    return datetime.now(timezone.utc)


def _parse(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


class WorkerLease:
    def __init__(self, path, owner_id, *, ttl_seconds=300):
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("owner_id is required")
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, (int, float)) \
                or not 30 <= float(ttl_seconds) <= 86400:
            raise ValueError("ttl_seconds must be in [30, 86400]")
        self.path = Path(path)
        self.owner_id = owner_id
        self.ttl_seconds = float(ttl_seconds)

    def status(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def is_stale(self, *, now=None):
        current = self.status()
        if current is None:
            return True
        expiry = _parse(current.get("expires_at"))
        moment = now or _now()
        return expiry is None or expiry <= moment

    def acquire(self, *, now=None):
        moment = now or _now()
        current = self.status()
        if current is not None and current.get("owner_id") != self.owner_id \
                and not self.is_stale(now=moment):
            raise LeaseHeldError(
                f"lease held by {current.get('owner_id')} until {current.get('expires_at')}")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "owner_id": self.owner_id,
            "acquired_at": moment.isoformat(),
            "heartbeat_at": moment.isoformat(),
            "expires_at": (moment + timedelta(seconds=self.ttl_seconds)).isoformat(),
            "ttl_seconds": self.ttl_seconds,
            "recovered_from_expired": bool(
                current is not None and current.get("owner_id") != self.owner_id),
        }
        self.path.write_text(json.dumps(record, indent=1, sort_keys=True), encoding="utf-8")
        return record

    def heartbeat(self, *, now=None):
        moment = now or _now()
        current = self.status()
        if current is None or current.get("owner_id") != self.owner_id:
            raise LeaseHeldError("cannot heartbeat a lease not owned by this worker")
        current["heartbeat_at"] = moment.isoformat()
        current["expires_at"] = (moment + timedelta(seconds=self.ttl_seconds)).isoformat()
        self.path.write_text(json.dumps(current, indent=1, sort_keys=True), encoding="utf-8")
        return current

    def release(self):
        current = self.status()
        if current is not None and current.get("owner_id") == self.owner_id:
            try:
                self.path.unlink()
            except OSError:
                pass
            return True
        return False
