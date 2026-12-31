"""Append-only research candidate-version records, separate from live strategies."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import threading

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SCHEMA = "quantengine.research-candidate-versions.v1"
_MAX_RECORD_BYTES = 256 * 1024


class ResearchCandidateRegistryError(ValueError):
    """A candidate version is invalid or its stored lineage is untrusted."""


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


class ResearchCandidateRegistry:
    """Immutable candidates that never register or activate production code."""

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._records = list(self._read_records())
        self._by_id = {item["candidate_version_id"]: item for item in self._records}
        self._by_source = {
            self._source_key(item): item for item in self._records
        }

    @staticmethod
    def _source_key(body):
        return (body["job_id"], body["result_sha256"], body["lineage_type"],
                body["variation_fingerprint"])

    @staticmethod
    def _validate(body):
        required = {
            "campaign_id", "hypothesis_id", "parent_strategy_id",
            "parent_candidate_version_id", "lineage_type", "variation_id",
            "hypothesis_lineage_type", "variation_fingerprint", "job_id", "result_sha256", "dataset_sha256",
            "symbol", "timeframe", "configuration", "metrics", "created_at",
            "status", "activation_allowed",
        }
        if not isinstance(body, dict) or set(body) != required:
            raise ResearchCandidateRegistryError("candidate version has an unsupported field set")
        for name in ("variation_fingerprint", "result_sha256", "dataset_sha256"):
            if not isinstance(body[name], str) or not _SHA256.fullmatch(body[name]):
                raise ResearchCandidateRegistryError(name + " must be a canonical SHA-256")
        for name in ("campaign_id", "hypothesis_id", "variation_id", "job_id",
                     "symbol", "timeframe", "lineage_type", "created_at"):
            if not isinstance(body[name], str) or not body[name].strip() or len(body[name]) > 160:
                raise ResearchCandidateRegistryError(name + " is required")
        if body["parent_strategy_id"] is not None and (
                not isinstance(body["parent_strategy_id"], str)
                or not body["parent_strategy_id"].strip()):
            raise ResearchCandidateRegistryError("parent strategy identity is invalid")
        if body["parent_candidate_version_id"] is not None and (
                not isinstance(body["parent_candidate_version_id"], str)
                or not body["parent_candidate_version_id"].strip()):
            raise ResearchCandidateRegistryError("parent candidate identity is invalid")
        if body["lineage_type"] not in {
                "CANDIDATE_VARIATION", "IMPROVED_VERSION", "VALIDATION_VERSION"}:
            raise ResearchCandidateRegistryError("candidate lineage type is unsupported")
        if (body["lineage_type"] in {"IMPROVED_VERSION", "VALIDATION_VERSION"}
                and body["parent_candidate_version_id"] is None):
            raise ResearchCandidateRegistryError(
                "improved and validation versions require a parent candidate"
            )
        if body["hypothesis_lineage_type"] not in {
                "EXISTING_STRATEGY", "USER_HYPOTHESIS", "RESEARCH_CANDIDATE",
                "CANDIDATE_VARIATION", "IMPROVED_VERSION", "VALIDATION_VERSION"}:
            raise ResearchCandidateRegistryError("hypothesis lineage type is unsupported")
        if not isinstance(body["configuration"], dict) or not isinstance(body["metrics"], dict):
            raise ResearchCandidateRegistryError("candidate configuration and metrics must be objects")
        if body["status"] != "RESEARCH_ONLY_NOT_REGISTERED" or body["activation_allowed"] is not False:
            raise ResearchCandidateRegistryError("research candidate cannot be registered or activated")
        try:
            _canonical(body)
        except (TypeError, ValueError) as error:
            raise ResearchCandidateRegistryError("candidate version is not finite canonical JSON") from error

    def append(self, body):
        self._validate(body)
        source = self._source_key(body)
        identity = {"campaign_id": body["campaign_id"],
                    "variation_fingerprint": body["variation_fingerprint"],
                    "result_sha256": body["result_sha256"],
                    "job_id": body["job_id"]}
        candidate_id = "R" + hashlib.sha256(_canonical(identity).encode("utf-8")).hexdigest()[:24]
        record = {"schema": _SCHEMA, "candidate_version_id": candidate_id, **body}
        encoded = _canonical(record)
        if len(encoded.encode("utf-8")) > _MAX_RECORD_BYTES:
            raise ResearchCandidateRegistryError("candidate version exceeds the record size limit")
        version_digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        record["candidate_version_sha256"] = version_digest
        encoded = _canonical(record)
        with self._lock:
            parent_id = body["parent_candidate_version_id"]
            if parent_id is not None:
                parent = self._by_id.get(parent_id)
                if parent is None:
                    raise ResearchCandidateRegistryError(
                        "candidate parent version is not present in immutable lineage"
                    )
                if parent.get("lineage_type") == "VALIDATION_VERSION":
                    raise ResearchCandidateRegistryError(
                        "validation lineage cannot be used as a candidate parent"
                    )
            existing = self._by_source.get(source)
            if existing is not None:
                if {key: value for key, value in existing.items()
                        if key not in {"created_at", "ordinal", "candidate_version_sha256"}} != {
                            key: value for key, value in record.items()
                            if key not in {"created_at", "ordinal", "candidate_version_sha256"}}:
                    raise ResearchCandidateRegistryError("candidate source identity conflicts with immutable lineage")
                return json.loads(_canonical(existing))
            if candidate_id in self._by_id:
                raise ResearchCandidateRegistryError("candidate version identity conflicts with stored content")
            record["ordinal"] = len(self._records) + 1
            encoded = _canonical(record) + "\n"
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            self._records.append(record)
            self._by_id[candidate_id] = record
            self._by_source[source] = record
            return json.loads(_canonical(record))

    def list(self):
        with self._lock:
            return [json.loads(_canonical(item)) for item in self._records]

    def get(self, candidate_version_id):
        with self._lock:
            record = self._by_id.get(candidate_version_id)
            return None if record is None else json.loads(_canonical(record))

    def _read_records(self):
        if not self.path.exists():
            return
        seen_ids = set()
        seen_sources = set()
        records_by_id = {}
        with self.path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.endswith("\n"):
                    raise ResearchCandidateRegistryError("partial candidate record at line %d" % line_number)
                try:
                    record = json.loads(line)
                except (ValueError, json.JSONDecodeError) as error:
                    raise ResearchCandidateRegistryError("invalid candidate record at line %d" % line_number) from error
                if (not isinstance(record, dict) or record.get("schema") != _SCHEMA
                        or record.get("ordinal") != line_number):
                    raise ResearchCandidateRegistryError("candidate record sequence is invalid at line %d" % line_number)
                body = {key: value for key, value in record.items()
                        if key not in {"schema", "candidate_version_id", "candidate_version_sha256", "ordinal"}}
                self._validate(body)
                parent_id = body["parent_candidate_version_id"]
                if parent_id is not None:
                    parent = records_by_id.get(parent_id)
                    if parent is None or parent.get("lineage_type") == "VALIDATION_VERSION":
                        raise ResearchCandidateRegistryError(
                            "candidate parent lineage is missing or invalid at line %d"
                            % line_number
                        )
                identity = {"campaign_id": body["campaign_id"],
                            "variation_fingerprint": body["variation_fingerprint"],
                            "result_sha256": body["result_sha256"],
                            "job_id": body["job_id"]}
                expected = "R" + hashlib.sha256(_canonical(identity).encode("utf-8")).hexdigest()[:24]
                digest_body = {key: value for key, value in record.items()
                               if key not in {"ordinal", "candidate_version_sha256"}}
                expected_digest = hashlib.sha256(_canonical(digest_body).encode("utf-8")).hexdigest()
                source = self._source_key(body)
                if (record.get("candidate_version_id") != expected
                        or record.get("candidate_version_sha256") != expected_digest
                        or expected in seen_ids or source in seen_sources):
                    raise ResearchCandidateRegistryError("candidate version fingerprint or uniqueness failure at line %d" % line_number)
                seen_ids.add(expected)
                seen_sources.add(source)
                records_by_id[expected] = record
                yield record
