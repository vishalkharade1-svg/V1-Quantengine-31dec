# Phase 1B — Test Evidence

Fresh verification is intentionally run only in a disposable isolated copy because `tests/conftest.py` may restore manifest-covered files after tests. Exact commands, result counts, exit status, duration, and snapshot-guard output are recorded here after isolated execution.

The focused groups are: registry service/version/status/scope/audit tests; strategy policy tests; PAPER lifecycle tests; backtester tests; API authorization and registration routes. No full canonical suite, frozen OOS evaluation, Phase 33 builder, broker route, or live engine is authorized or claimed.

The source checkout's saved policy file is compared byte-for-byte with the pre-edit preservation hash. Frozen strategy identity and Phase 33 hashes are read-only checked. Manifest generation and strict verification use the canonical script; `git diff --check` and local Markdown-link validation are separately recorded. Any skipped or failing group remains explicit.

## Fresh disposable-checkout results (2026-11-25)

Validation copy: `C:\Users\Admin\Projects\quantengine-phase1b-validation-20261125-211000` (separate directory, `.git` excluded). The session guard reported `tree_pristine_at_session_start=true`, no restores, and no files added by tests for each pytest session. These results validate the synchronized copy, not tests executed in the source checkout.

| Exact command | Result | Duration | Notes |
|---|---:|---:|---|
| `python -m pytest tests/test_strategy_registry_phase1b.py tests/test_trading_policy.py tests/test_strategy_rr_policy_m10.py -q` | exit 0; 78 passed | 3.67 s | Registry, policy, and active R:R focused tests. |
| `python -m pytest tests/test_api_server_9pf.py::TestRiskPolicyApi tests/test_api_server_9pf.py::TestStrategyRegistryApi -q` | exit 0; 6 passed | 4.66 s | API policy and registry route tests. |
| `python -m pytest tests/test_paper_policy_lifecycle_store.py tests/test_paper_runtime_h3_lifecycle.py -q --tb=short` | exit 0; 43 passed, 6 subtests passed | 25.98 s | After aligning synthetic fixture policy version to registered strategy capture (1) and metadata version (3). Initial attempt found stale fixture values; no production behavior change. |
| `python -m pytest tests/test_backtester_breakout.py -q` | exit 0; 14 passed | 2.18 s | Active backtester focused tests. |

The isolated checkout strict manifest verification passed with 2,793 entries and zero problems. The canonical full suite, frozen OOS evaluation, Phase 33 artifact-writing tests, live route, and live engine were not run. No runtime tests were run in the source checkout.

### Failed characterization runs and resolution

The first combined registry/policy/R:R validation run exposed a policy-version bookkeeping defect in the implementation tests; the code was corrected before the final 78-pass run. The PAPER lifecycle run initially failed because synthetic lifecycle records and engine test OrderIntents hard-coded policy version 2 while registration with an explicit denominator produced version 1; metadata version 3 correctly reflected the two status transitions. Test-only fixtures were aligned to the actual captured versions, and the final PAPER lifecycle run passed. The production lifecycle implementation was not changed to accommodate those stale fixtures. These initial runs are diagnostic history, not final validation results.
