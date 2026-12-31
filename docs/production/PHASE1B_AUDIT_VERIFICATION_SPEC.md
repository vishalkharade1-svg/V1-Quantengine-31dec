# Phase 1B — Audit Verification Specification

## Event and export format

Registry events are JSON objects with monotonically increasing `sequence`, `event_id`, `event_version`, `timestamp_utc`, `actor_id`, `source`, `operation`, `strategy_id`, and `previous_hash`; operation-specific safe metadata is included before calculating `event_hash`. JSON canonicalization uses UTF-8, sorted keys, compact separators, and `allow_nan=False`; hashes use SHA-256. The first event references 64 zeroes. Timestamps are UTC ISO-8601 strings. Non-finite JSON numbers are rejected.

`GET /strategy-registry/audit/export` returns a deterministic `quantengine-strategy-audit-v1` envelope with `registry_id`, `event_count`, `terminal_hash`, events and `export_sha256`. `GET /strategy-registry/audit/checkpoint` returns a separately retainable checkpoint containing registry ID, event count and terminal hash, with its own SHA-256. The export digest covers all export fields except its digest; checkpoint digest covers all checkpoint fields except its digest. `/audit/verify` and `python -m core.risk.strategy_audit <preserved-export.json> --checkpoint <preserved-checkpoint.json>` verify the envelope, event ordering, duplicate IDs, previous hashes, event hashes and optional checkpoint match. The CLI is read-only and does not repair evidence.

## Interpretation and limits

A successful result means the supplied bytes are structurally self-consistent under this format. A separately retained checkpoint detects accidental truncation or mismatching exports when the checkpoint is independently kept. Both digests are unkeyed; a privileged attacker able to replace both can recompute them. The checkpoint is not a signature, external service, secret, or cryptographic trust anchor. The UI labels structural verification and reports the trust anchor unavailable. Preserve export and checkpoint separately under independent control for stronger provenance.

The actor label is `authenticated-local-operator` because the existing bearer-token API does not expose a verified human principal. It must not be interpreted as attribution to a specific person.
