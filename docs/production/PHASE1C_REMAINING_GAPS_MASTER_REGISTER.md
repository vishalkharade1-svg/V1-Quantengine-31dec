# Phase 1C — Remaining Gaps Master Register

**Status: DESIGN REGISTER ONLY — no proposed control is implemented by this document.**

| Gap | Current evidence | Failure consequence | Proposed control | Dependencies | Validation needed | Authorization required | Status |
|---|---|---|---|---|---|---|---|
| Trade-ID uniqueness domain | In-memory per-`OrderRegistry` sequence; `positions.trade_id` is unique within one SQLite DB; lifecycle databases are per instrument/timeframe | Duplicate identifiers can exist across registries/databases or after reused order IDs; a same-DB collision rejects insert | First decide uniqueness scope; then select and version an ID scheme with legacy links preserved | Consumer and historical-record inventory; ownership scope definition | Fresh registries, restart/reused IDs, multiple DBs, concurrent allocation, duplicate insert | Owner decision on required uniqueness domain; separate implementation approval | UNVERIFIED globally |
| Ownership on every management API | Coordinator checks owner/instrument in supported PAPER lifecycle; simulator `update`/`request_exit` accept no requester identity | Direct or stale callers cannot be distinguished by simulator methods; unsupported bypass could mutate/close a Trade | Establish a single controlled PAPER management boundary or explicit requester context at mutation entry points | Caller inventory; API compatibility; stale-runtime fencing | A/B stop/target/exit/close/adoption across all public paths; missing identity; two runtimes | Separate ownership-boundary implementation approval | PARTIAL |
| Origin-identity mutation protection | `Trade` is mutable; store checks linked fields on load; no general immutable origin guard | Accidental in-process mutation may be serialized; coherent manual database edits are not authenticated | Separate origin identity from operational Trade state and validate origin against a durable baseline | Field writer inventory; schema compatibility; ownership model | Mutate each origin field; test valid stop/trailing/close updates; partial and coherent persisted edits | Separate model/schema approval if new fields or migration needed | NOT ESTABLISHED |
| Simulator-to-store atomicity | Store methods use local SQLite transactions; simulator mutation and store commits are separate; `IN_PROGRESS`/`UNRESOLVED` startup state blocks | Fill/close may be changed in memory before its lifecycle commit; restart can see incomplete attempt and require reconciliation | Define authoritative transition protocol and explicit ambiguous-state resolution; do not infer no-fill from store exception | Ownership and ID scheme; persistence authority; operator resolution workflow | Fault injection before/during/after simulator and each SQLite commit; prove no retry or duplicate accounting | Phase 1D separately authorized | NOT ESTABLISHED |
| Interrupted write and restart recovery | SQLite integrity/foreign-key/ledger validation exists; two narrow store process-exit tests cover pre-commit rollback and candle-start interruption | Disk/I/O/commit ambiguity, simulator handoff, close replay and power failure remain untested | Fault-model-based recovery design, preserved evidence, operator-blocked unresolved states | Failure-state matrix; storage assumptions; no shared-ledger conflation | Busy/locked, disk full, process kill at every boundary, corrupt snapshots, inconsistent records, repeated close; power test only in controlled environment | Phase 1D authorization; appropriate controlled environment for power-loss claims | PARTIAL / NOT ESTABLISHED for durability |
| Historical digest discrepancy | Canonical ordered 9-file SHA-256 process reproduced; current `a257a6...`, expected HEAD `ab8885...`, pin `c52e64...`; seven inputs differ from HEAD | Cannot claim strategy identity equivalence or transfer frozen findings based solely on current source | Preserve pin and artifacts; obtain original mint-time inputs and research protocol evidence; otherwise leave unresolved | Trusted archived source bytes, complete evaluation record, reproducible environment | Compare all nine mint-time bytes and repeat approved research protocol under a separately versioned identity | Separate historical evidence review; no pin rewrite authorized | UNRESOLVED |
| Frozen artifact identity | Phase 33 artifact remains at expected SHA-256 | Artifact integrity is preserved, but does not establish current-code digest equivalence | Continue byte-preservation checks; never regenerate without separate authorization | Read-only hash method and known expected digest | Recompute SHA-256 read-only at each relevant closeout | No current implementation authorization | VERIFIED unchanged at this task closeout |
| Full-suite coverage | Focused prior Phase 1C lifecycle group was reported passing; full canonical suite not run | Unrelated integration failures remain unknown | Run only after test side effects and frozen artifact writers are isolated | Safe test harness and bounded test plan | Canonical suite in a disposable, guarded copy with artifact-writing behavior isolated | Separate test-run authorization if it can alter frozen evidence | NOT RUN |

## Dependency and non-equivalence notes

- Unique trade IDs do not prove the requester owns a Trade.
- Ownership checks do not make simulator and SQLite state atomic.
- A persisted policy capture does not prove identity-field immutability or tamper resistance.
- A SQLite primary key is scoped to that database, not automatically global across per-instrument stores.
- Process-exit rollback tests do not prove OS-crash or power-loss durability.
- An unchanged Phase 33 artifact proves that artifact bytes were preserved; it does not resolve the current nine-file digest mismatch.
- Current pipeline identity is not historical Trade ownership and must never be used to repair missing origin identity.

## Proposed implementation order after separate approvals

1. Decide identifier uniqueness scope and inventory historical consumers before touching IDs.
2. Define the supported PAPER ownership boundary, including direct simulator and stale-runtime behavior.
3. Specify origin-versus-operational field contract and compatibility tests; add schema only if an approved design requires it.
4. Authorize Phase 1D failure injection and recovery design for simulator/store boundaries. Keep unresolved outcomes blocked and operator-resolved.
5. Investigate historical digest only with trusted mint-time inputs; do not rewrite pin or artifacts to force a match.

These steps are proposals, not approvals. No Phase 1D, Phase 2, shared portfolio, or live-execution work is authorized here.

## Audit execution and preservation record

- Audit date: 2026-11-26 (Asia/Calcutta).
- Repository: `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`; branch `codex/production-hardening-next`; HEAD `501014b59ce2d325846eb751ea2d407a42f5a49f`.
- Task-start snapshot: `C:\Users\Admin\Projects\quantengine-phase1c-rem-durability-preservation-20261126-025747`; 213 pre-existing files inventoried and hash-verified, staged diff empty, unstaged diff preserved.
- No tests were run in this audit. The digest recertification command was read-only and did not rerun research.
- No runtime source, schema, migration, strategy setting, identity pin, or research artifact was changed. Six design documents were added; the canonical build manifest was refreshed per repository procedure.
- Final preservation comparison, exact Git counts, protected hashes, links, manifest verification and diff check are recorded in the task closeout. No commit or push occurred.
