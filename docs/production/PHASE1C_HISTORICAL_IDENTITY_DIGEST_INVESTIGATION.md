# Phase 1C — Historical Strategy Identity Digest Investigation

**Status: UNRESOLVED — historical pin and artifacts were not changed. This investigation is read-only.**

## Canonical procedure

`core/research/strategy_identity.py::canonical_strategy_digest` hashes the ordered `LEGACY_9_FILES` list. Each file's bytes are normalized from CRLF to LF, SHA-256 hashed, and the nine lowercase per-file hex digests are concatenated in the declared order and SHA-256 hashed again. `scripts/recertify_strategy_digest.py` is a read-only compatibility wrapper and explicitly reports BLOCKED absent source archive/mint-time bytes and a recorded research rerun.

The ordered inputs are:

1. `core/execution/entry_model.py`
2. `core/setup/trade_setup_builder.py`
3. `core/setup/decision_engine.py`
4. `core/execution/execution_engine.py`
5. `core/risk/risk_engine.py`
6. `core/backtesting/accounting.py`
7. `backtesting/backtester.py`
8. `core/paper_trading/paper_trading_engine.py`
9. `config/risk_settings.py`

## Recomputed evidence at this task start

Read-only command:

```text
python scripts/recertify_strategy_digest.py --json
```

It returned exit 0 and reported:

- Recorded historical pin: `c52e648ca24fb03b9ba818ebb766e32b035b48df201d5a2a1b254d04f7f3d5a6`
- Current working-tree canonical digest: `a257a6feb3256a312109db57feded4c65982fea0e61df890fba842227449e695`
- Match: `false`; status: `BLOCKED`.
- Current task-start snapshot recomputation: same `a257a6...` value.
- Expected-HEAD content recomputation: `ab888553092d997a46815a4455f5ddc334b8a2fe6f164a885643af003e6e270d`.

The prior reported `4ef0cce...` value is not the current recomputation; the digest inputs changed again before this task. It should be retained as a historical report value, not reused as current evidence.

| Input | Current normalized per-file SHA-256 | Differs from expected HEAD content? |
|---|---|---|
| `core/execution/entry_model.py` | `8cb0fb2f45f87f1bcd42072e5ea48b30a982193d8eabeb158fd704c2f5234a82` | No |
| `core/setup/trade_setup_builder.py` | `8106bbe60cbdc82c4f3db097cdb212abddb3cf8a22cebf1a784c38d61016e2b6` | Yes |
| `core/setup/decision_engine.py` | `f54395254fefde322be218130ef3e8852e72ce77baa1de6bbe4ee2cfbbcc3ea8` | Yes |
| `core/execution/execution_engine.py` | `19a469e1980828dde28ebe8d5728ce5d4a5c6c1e5c935628ea3ee8bfddd249c4` | No |
| `core/risk/risk_engine.py` | `e6d93f2c221ec31b5786c659336a6dc8d924d71b2e45be5da6386293275138d4` | Yes |
| `core/backtesting/accounting.py` | `dda3147b53bd498189a46146bba30873fcc67d545a9233df86f25f7f8a6e5aab` | Yes |
| `backtesting/backtester.py` | `b22fbb2a50c26234029706f4c0531daca596a6d596413b9fdb4dcda096d46a9b` | Yes |
| `core/paper_trading/paper_trading_engine.py` | `6a4c02b4f74c581cfce8ad93c4c169bd175f237b48a07304adefa7fb7afabddd` | Yes |
| `config/risk_settings.py` | `38b07d39cd9bb2cb66a899cd9cae89786462d9af7baabcf4ff80ee8b178c82b4` | Yes |

The expected-HEAD comparison establishes that seven of nine current digest inputs differ from the expected commit's contents. The snapshot confirms these bytes were already present at task start; this task changed none of them. Since the canonical procedure fixes normalization, ordering and algorithm, current-vs-HEAD divergence is content-based, not a line-ending, order or environment variation in this recomputation.

## What this does and does not establish

- **CONFIRMED:** current recomputation differs from the historical pin; current input bytes differ from expected HEAD for seven listed inputs; the recertification script reports BLOCKED.
- **NOT ESTABLISHED:** which exact edits originally caused the historical pin mismatch, whether all were present when the original research ran, or whether the recorded pin's mint-time input bytes equal expected HEAD. The original mint-time checkout/archive is unavailable in this evidence set.
- **NOT ESTABLISHED:** historical behavioral equivalence. Hash mismatch alone does not prove a particular result changed; it prevents claiming identity continuity under this nine-file hash contract.
- **CONFIRMED PRESERVED:** the Phase 33 JSON artifact SHA-256 remains `D5CB5F8B93E9A6E51279162B813DF82C5DDDA9EA2BECD38BCFE70C4B7C69E1C4` at closeout. It was not opened for modification or regenerated.

No frozen evaluation, artifact builder, pin update, or evidence rewrite was performed. Reproducible command for a future read-only recomputation remains `python scripts/recertify_strategy_digest.py --json`; it is a digest computation, not a historical re-execution.
