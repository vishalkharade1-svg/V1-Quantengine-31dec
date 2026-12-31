# Phase 1C — Historical Identity Evidence Decision

**Recommendation: PRESERVE THE DIGEST DISCREPANCY AS UNRESOLVED. Do not rewrite the pin or frozen artifact.**

## Evidence currently available

`core/research/strategy_identity.py` defines an ordered nine-file input set, normalizes CRLF to LF, computes SHA-256 for each file, concatenates the lowercase file digests in listed order, then hashes the concatenated string. The read-only `scripts/recertify_strategy_digest.py --json` run reported:

- Historical pin: `c52e648ca24fb03b9ba818ebb766e32b035b48df201d5a2a1b254d04f7f3d5a6`
- Current worktree recomputation: `a257a6feb3256a312109db57feded4c65982fea0e61df890fba842227449e695`
- Expected-HEAD content recomputation: `ab888553092d997a46815a4455f5ddc334b8a2fe6f164a885643af003e6e270d`
- Earlier recorded recomputation: `4ef0cce69c535f6261548fa44378ce0e564b3d9426aa6a491cd0e3a669c4871d`
- Seven of nine current input files differ from expected HEAD contents.
- Original mint-time source bytes are unavailable in the inspected evidence.
- Phase 33 artifact SHA-256 remains `D5CB5F8B93E9A6E51279162B813DF82C5DDDA9EA2BECD38BCFE70C4B7C69E1C4`.

The difference between `4ef0cce...` and `a257a6...` shows that the source inputs changed between the earlier report and the later recertification. Canonical line-ending normalization, file ordering and hash construction are explicit in source; current-vs-HEAD divergence is content-based. That alone cannot identify when each edit entered relative to historical research, nor prove the pin's mint-time tree.

## Is further investigation feasible?

Further investigation is feasible **only if** a trusted, dated source archive or repository object representing the actual mint-time nine inputs can be located, together with its provenance. A source archive without Git metadata may still be useful if its bytes and chain of custody are independently established. To establish result equivalence, source bytes alone are insufficient: the original research protocol, dataset identity, environment, configuration and execution record are also needed.

If those inputs cannot be obtained, the historical discrepancy should remain unresolved. Current or expected-HEAD source is not a substitute for mint-time evidence. Re-running current research would create a new result identity; it would not validate the historical result or authorize changing its pin.

## Decision requested

**Is a trusted mint-time source archive and research record available for read-only investigation?** If yes, separately authorize inspection and hash comparison only. If no, retain the mismatch as an explicit historical limitation. In either case, do not update `HISTORICAL_PHASE14_STRATEGY_HASH`, regenerate Phase 33, or label current results historically equivalent.
