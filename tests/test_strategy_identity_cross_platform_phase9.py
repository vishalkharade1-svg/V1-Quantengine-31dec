"""Canonical strategy identity is stable across checkout line endings."""
from pathlib import Path

from core.research.strategy_identity import (
    STRATEGY_FILES,
    canonical_strategy_digest,
)


def _write_fixture_tree(root: Path, newline: bytes) -> None:
    for name in STRATEGY_FILES:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"first line" + newline + b"second line" + newline)


def test_strategy_digest_is_identical_for_lf_and_crlf_checkout_bytes(tmp_path):
    lf_root = tmp_path / "lf"
    crlf_root = tmp_path / "crlf"
    _write_fixture_tree(lf_root, b"\n")
    _write_fixture_tree(crlf_root, b"\r\n")

    lf_digest, lf_files = canonical_strategy_digest(lf_root)
    crlf_digest, crlf_files = canonical_strategy_digest(crlf_root)

    assert lf_digest == crlf_digest
    assert lf_files == crlf_files
    assert [entry["file"] for entry in lf_files] == STRATEGY_FILES


def test_phase17_to_phase19_builders_share_the_canonical_digest():
    from scripts.build_phase17_artifact import strategy_hash as phase17_hash
    from scripts.build_phase18_artifact import strategy_hash as phase18_hash
    from scripts.build_phase19_artifact import strategy_hash as phase19_hash

    expected, _ = canonical_strategy_digest(Path(__file__).resolve().parents[1])
    assert phase17_hash() == expected
    assert phase18_hash() == expected
    assert phase19_hash() == expected
