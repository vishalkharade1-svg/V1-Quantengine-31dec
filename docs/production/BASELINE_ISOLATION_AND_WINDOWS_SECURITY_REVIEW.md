# Baseline Isolation and Windows Capture Security Review

**Review date:** 2026-11-20  
**Branch:** `codex/production-hardening-next` at `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Status:** Review and evidence only. No tests or application behavior were changed; no commit was created.

## Baseline isolation

### Starting state and worktrees

- Documentation branch `HEAD`: `501014b59ce2d325846eb751ea2d407a42f5a49f`.
- Branch: `codex/production-hardening-next`.
- Branch worktree at review completion: `M BUILD_MANIFEST.sha256` and `?? docs/production/` (six milestone documents); no staged changes. Tracked source and research files are content-clean after refreshing the Git index stat cache. Canonical manifest has 2,689 entries and strict verification passes (`MANIFEST_PASS (0 problems)`).
- Clean comparison worktree: `C:\Users\Admin\Projects\quantengine-clean-baseline`, detached at `501014b59ce2d325846eb751ea2d407a42f5a49f`, with clean Git status at creation.

### Full-suite evidence

The canonical command is `python -m pytest tests/ -q`.

| Tree | Result | Evidence |
|---|---|---|
| Clean baseline | **5,334 passed, 43 failed, 67 skipped, 462 subtests passed, 2 warnings**, 39m18s, exit 1. Snapshot guard: 5,444 tests, `tree_pristine_at_session_start=true`, no files added by tests, no restores. All failures are in Phase206/207. | `C:\Users\Admin\Projects\quantengine-baseline-logs\clean-baseline-full-suite.txt` |
| Documentation branch | Prior completed run: 5,316 passed, 61 failed, 67 skipped, 462 subtests passed, 2 warnings, 37m54s. This run began while Git’s stat cache made unchanged tracked audit/research files appear modified. After index refresh, the exact 18 repository-integrity cases were rerun on this final six-document branch: **18 passed in 6.01s**, snapshot guard pristine at start, 2,689 files covered. | `C:\Users\Admin\Projects\quantengine-baseline-logs\full-suite.txt`; `C:\Users\Admin\Projects\quantengine-baseline-logs\documentation-branch-integrity-tests-final.txt` |
| Documentation branch, exact 18 repository-integrity tests after index refresh | 18 passed in 10.35s. Snapshot guard: 18 tests, 2,688 covered files, no test-created files/restores, tree pristine at test start. | `C:\Users\Admin\Projects\quantengine-baseline-logs\documentation-branch-integrity-tests.txt` |

### Attribution of the 18 previously reported failures

The earlier report attributed these failures to the untracked reports and regenerated manifest. That attribution is not supported and is corrected here.

In the previous full-suite log, the failures in `test_researcher_11g_n.py` and companion suites read `git status --porcelain` and saw unchanged files under `docs/audit/phase11g_*` and `research/` as modified. The source/content diff was empty for those tracked files; the Windows checkout’s stale Git index stat data made status report them as changed. The `test_research_byte_unchanged` failure came from the same false dirty-tree state. After refreshing the index cache with `git add -u` followed by resetting only the manifest’s index entry, status showed tracked source/research files clean, with only the intended manifest and documentation changes. The exact same 18 test node IDs then passed on the documentation branch while those reports and regenerated manifest remained present.

The 18 exact node IDs are:

```text
tests/test_researcher_11g_n.py::TestRepositoryHead::test_tree_clean_except_notes
tests/test_researcher_11g_n.py::TestProductionIsolation::test_no_production_paths
tests/test_researcher_11g_o.py::TestRepositoryHead::test_tree_only_expected
tests/test_researcher_11g_o.py::TestProductionIsolation::test_no_production_paths
tests/test_researcher_11g_p.py::TestRepositoryHead::test_tree_only_expected
tests/test_researcher_11g_p.py::TestProductionIsolation::test_no_production_paths
tests/test_researcher_11g_q.py::TestStartingState::test_tree_only_expected
tests/test_researcher_11g_q.py::TestProductionIsolation::test_no_production_paths
tests/test_researcher_11g_r.py::TestStartingState::test_tree_only_expected
tests/test_researcher_11g_r.py::TestProductionIsolation::test_no_production_paths
tests/test_researcher_11g_s.py::TestStartingState::test_tree_only_expected
tests/test_researcher_11g_s.py::TestProductionIsolation::test_no_production_paths
tests/test_researcher_11g_t.py::TestStartingState::test_tree_only_expected
tests/test_researcher_11g_t.py::TestProductionIsolation::test_no_production_paths
tests/test_researcher_11g_u.py::TestStartingState::test_tree_only_expected
tests/test_researcher_11g_u.py::TestProductionIsolation::test_no_production_paths
tests/test_researcher_15.py::TestMultipleTestingPreserved::test_no_new_hypothesis_family
tests/test_stage4_paper_certification.py::TestRepoIntegrity::test_research_byte_unchanged
```

Initial attribution by requested category:

| Candidate cause | Finding |
|---|---|
| Untracked documentation | Not causal for the 18: all 18 passed with `docs/production/` still untracked. |
| Regenerated manifest | Not causal for the 18: they passed while `BUILD_MANIFEST.sha256` remained modified. |
| Tracked repository content | No tracked research/audit content change was found. Git’s stale index stat view falsely reported those unchanged bytes as modified. |
| Independent test defects | Not demonstrated: the tests passed once Git status accurately reflected file contents. The tests exposed a checkout/index-state problem, though a follow-up could make their diagnostics clearer when status metadata is stale. |

All 18 node IDs also passed in the clean baseline full suite. The clean-baseline summary has exactly 43 failures, all Phase206/207, confirming that the other 18 from the earlier documentation-branch run were not independent test failures and were not caused by documentation, the regenerated manifest, or tracked source changes.

The narrow correction is operational and evidentiary: refresh the Git index stat metadata after the Windows tree materialization and correct the earlier report’s attribution. Do not change tests or application code to mask the stale status. The full documentation-branch suite has not been rerun after this refresh; only the same 18 affected integrity tests were rerun there, as requested.

### Exact clean-baseline failing test node IDs

All listed tests fail at `_open_capture_plan_directory` with `CapturePersistenceError: platform lacks no-follow directory operations` because `os.O_NOFOLLOW` or `os.O_DIRECTORY` is unavailable on this Windows Python build. This is one platform compatibility defect, not 43 independent logic defects.

```text
tests/test_phase206_historical_capture_pipeline.py::test_trusted_callback_and_authenticated_fake_adapter_allow_fixture_exercise
tests/test_phase206_historical_capture_pipeline.py::test_orchestrator_persists_capture_and_preserves_scope
tests/test_phase206_historical_capture_pipeline.py::test_incomplete_capture_is_partial
tests/test_phase206_historical_capture_pipeline.py::test_record_budget_stops_capture
tests/test_phase206_historical_capture_pipeline.py::test_total_record_budget_stops_further_adapter_reads
tests/test_phase206_historical_capture_pipeline.py::test_repeated_captures_reconcile_against_prior_observation
tests/test_phase206_historical_capture_pipeline.py::test_orchestrator_uses_only_adapter_capture_method
tests/test_phase206_historical_capture_pipeline.py::test_atomic_persistence_is_immutable_and_idempotent
tests/test_phase206_historical_capture_pipeline.py::test_endpoint_snapshots_are_isolated_and_wallet_is_not_product_scoped
tests/test_phase206_historical_capture_pipeline.py::test_capture_plan_can_limit_endpoint_scope
tests/test_phase206_historical_capture_pipeline.py::test_phase206_persists_partial_records_after_later_page_failure
tests/test_phase207_durable_capture_resume.py::test_restart_skips_verified_complete_endpoint_window_slots
tests/test_phase207_durable_capture_resume.py::test_restart_retries_partial_slot_without_overwriting_prior_evidence
tests/test_phase207_durable_capture_resume.py::test_resume_fails_closed_when_persisted_capture_is_corrupt
tests/test_phase207_durable_capture_resume.py::test_resume_rejects_capture_identity_not_derived_from_its_slot
tests/test_phase207_durable_capture_resume.py::test_resume_rejects_malformed_or_out_of_scope_page_provenance
tests/test_phase207_durable_capture_resume.py::test_resume_rejects_page_provenance_over_total_page_budget
tests/test_phase207_durable_capture_resume.py::test_resume_can_be_disabled_explicitly
tests/test_phase207_durable_capture_resume.py::test_resume_rejects_unknown_artifact_schema_instead_of_silently_skipping
tests/test_phase207_durable_capture_resume.py::test_adjacent_windows_are_reconciled_without_treating_absence_as_deletion
tests/test_phase207_durable_capture_resume.py::test_resume_reconstructs_same_window_repeat_reconciliation_reports
tests/test_phase207_durable_capture_resume.py::test_completed_recovered_slots_do_not_consume_capture_run_budget
tests/test_phase207_durable_capture_resume.py::test_resume_rejects_missing_capture_content_checksum
tests/test_phase207_durable_capture_resume.py::test_resume_rejects_inconsistent_capture_record_count
tests/test_phase207_durable_capture_resume.py::test_resume_rejects_changed_collection_policy_under_same_explicit_plan_id
tests/test_phase207_durable_capture_resume.py::test_resume_rejects_changed_adapter_source_identity_under_same_plan_id
tests/test_phase207_durable_capture_resume.py::test_resume_rejects_fixture_artifacts_for_authenticated_mode
tests/test_phase207_durable_capture_resume.py::test_resume_rejects_malformed_page_provenance
tests/test_phase207_durable_capture_resume.py::test_invalid_new_page_provenance_stops_capture_without_becoming_partial
tests/test_phase207_durable_capture_resume.py::test_adapter_source_identity_change_during_capture_fails_closed
tests/test_phase207_durable_capture_resume.py::test_artifact_records_non_secret_adapter_identity_for_audit
tests/test_phase207_durable_capture_resume.py::test_resume_rejects_plan_directory_symlink_escape
tests/test_phase207_durable_capture_resume.py::test_resume_rejects_group_or_world_accessible_plan_directory
tests/test_phase207_durable_capture_resume.py::test_resume_rejects_symlinked_artifact_file
tests/test_phase207_durable_capture_resume.py::test_authenticated_resume_validates_page_provenance_per_endpoint_slot
tests/test_phase207_durable_capture_resume.py::test_compatibility_writer_rejects_symlinked_storage_root
tests/test_phase207_durable_capture_resume.py::test_orchestrator_rejects_symlinked_storage_root[False]
tests/test_phase207_durable_capture_resume.py::test_orchestrator_rejects_symlinked_storage_root[True]
tests/test_phase207_durable_capture_resume.py::test_orchestrator_rejects_symlinked_storage_root_ancestor[False]
tests/test_phase207_durable_capture_resume.py::test_orchestrator_rejects_symlinked_storage_root_ancestor[True]
tests/test_phase207_durable_capture_resume.py::test_resume_rejects_invalid_capture_timestamp
tests/test_phase207_durable_capture_resume.py::test_resume_rejects_endpoint_status_that_contradicts_completeness
tests/test_phase207_durable_capture_resume.py::test_resume_rejects_non_boolean_completeness_flags
```

## Windows security design review

### Existing POSIX operations and proposed Windows mapping

| Existing property / operation | Current POSIX mechanism | Candidate Windows operation | Review finding |
|---|---|---|---|
| Reject path traversal and restrict names | `plan_id` and artifact name component checks; relative one-component syscalls | Validate a single Win32/NT component before each relative open; reject separators, colon/ADS, dot names, device aliases, trailing dot/space ambiguity, and reserved names | Required but incomplete in draft. Validation must occur after normalization policy is fixed; never concatenate an untrusted multi-component path. |
| Walk storage root without following links | Open `/`, then each component with `openat`-style `dir_fd`, `O_DIRECTORY|O_NOFOLLOW` | Hold a root directory handle; for each child use user-mode `NtCreateFile` with `RootDirectory`, one relative component, `FILE_DIRECTORY_FILE|FILE_OPEN_REPARSE_POINT`; query the returned handle and reject `FILE_ATTRIBUTE_REPARSE_POINT` | `RootDirectory` relative naming is documented. Opening the reparse object itself and rejecting it avoids depending on `OBJ_DONT_REPARSE` for each single component. Must verify status and attributes on NTFS in adversarial tests. Starting root/volume identity is not specified in the draft. |
| Keep verified directory identity | Keep parent and plan directory descriptors open, perform later operations relative to them | Keep each verified directory `HANDLE` alive and use it as the next `RootDirectory`; retain final plan handle through all artifact operations | Plausible if every operation truly remains handle-relative. Native handle lifetime, access/share modes, delete/rename sharing, and teardown must be explicit. |
| Plan directory private to operator | `mkdir(..., 0700)` then `fstat` rejects group/other bits | Create with an explicit protected security descriptor and owner SID; on existing directory query owner/DACL through its handle; reject broad allow ACEs and unprotected inheritance | Not equivalent by simple mode-bit mapping. Exact allowed SIDs, deny/allow evaluation, owner rights, inherited ACEs, service/system/admin policy, and parent inheritance remain to be specified. |
| Read only regular, non-link artifact | `openat` + `O_NOFOLLOW`, then `fstat` regular-file check | Open one child relative to held plan handle with `FILE_NON_DIRECTORY_FILE|FILE_OPEN_REPARSE_POINT`; query handle attributes/tag and file type; reject every reparse tag and directories/devices | Must use handle queries on the same opened object; never perform a path check followed by a second open. Unknown tags fail closed. |
| Exclusive temporary creation | `O_CREAT|O_EXCL|O_NOFOLLOW` in held directory | `NtCreateFile` relative to held plan handle with create-only `FILE_CREATE` disposition, one random component, and restrictive create security | `FILE_CREATE` expresses fail-if-exists at the native create operation; document exact desired access/share modes and query the returned handle. Test collision races. |
| Complete temp data before publish | Write, flush, close file descriptor | Write through held file handle, check short writes, call `FlushFileBuffers` on the file handle, then publish from that same file object handle | File-data flush is documented; this alone does not prove directory-entry durability. A staged file must not be reopened by temporary pathname for publication. |
| Atomic immutable publication, no replace | `linkat` equivalent `os.link` within held directory; EEXIST then verify digest; unlink temp | Candidate: `SetFileInformationByHandle(FileRenameInfo)` on the already-open staged file handle, `RootDirectory=plan handle`, one final component, `ReplaceIfExists=FALSE`; on collision open/read existing handle and compare digest | The Win32 rename structure documents relative root handle and no-replace behavior. The draft currently proposes a handle-based hard link without naming a supported API. Win32 `SetFileInformationByHandle` does not list `FileLinkInfo`; native `FileLinkInformation` is not yet established as a supported user-mode API. A rename design may be simpler, but needs Windows/filesystem race tests and an approved failure-recovery contract. |
| Sync directory metadata | `fsync(directory_fd)` after publication | No accepted primitive established yet | Unproven. `FlushFileBuffers` requires a writable handle and its public contract does not specify flushing an ordinary directory handle/name binding. Do not claim durability parity or silently ignore failure. |
| Existing final artifact | `O_NOFOLLOW`, regular-file check, digest comparison; never overwrite | Open final name relative to held plan handle without following reparse points; verify same-handle type/tag and digest | Plausible subject to same namespace/API guarantees and handling of concurrent deletion/rename. Hard links need a policy; a hard link is a regular file, not a reparse point. |

Microsoft documents `NtCreateFile` as a user-mode API and documents `RootDirectory` relative names; its `OBJECT_ATTRIBUTES.Attributes` field is documented as zero or `OBJ_CASE_INSENSITIVE`, not `OBJ_DONT_REPARSE`. Therefore the draft must not rely on `OBJ_DONT_REPARSE` as a normative guarantee. A one-component `FILE_OPEN_REPARSE_POINT` open followed by same-handle reparse-attribute rejection is a more defensible candidate for each component, but still requires demonstrated behavior on the supported filesystems and Windows releases. See [NtCreateFile](https://learn.microsoft.com/en-us/windows/win32/api/winternl/nf-winternl-ntcreatefile), [reparse points](https://learn.microsoft.com/en-us/windows/win32/fileio/reparse-points), and [CreateFile reparse semantics](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew).

The draft’s `NtCreateFile`-relative + `OBJ_DONT_REPARSE` does not on its own prove that returned handles are directories/regular files, ACL-safe, bound to the intended parent identity, or durable. Query the returned handle and establish each property independently. Junctions and volume mount points are reparse points; NTFS/ReFS and filter drivers can implement other tags. Reject all reparse points, rather than maintaining an allowlist. See [Microsoft’s reparse-point overview](https://learn.microsoft.com/en-us/windows/win32/fileio/reparse-points) and [hard links and junctions](https://learn.microsoft.com/en-us/windows/win32/fileio/hard-links-and-junctions).

### Platform, ABI, filesystems, and namespace assumptions

The repository’s CI evidence covers Python 3.12 on `windows-latest` for its Windows jobs; the repository also uses Python 3.11 in other jobs. It does not declare a Windows minimum version, 32-bit versus 64-bit Python support, an NTFS/ReFS contract, or UNC support. Do not infer these requirements from `windows-latest`.

Any `ctypes` binding must use pointer-sized `HANDLE`/pointer fields; fixed-width `ULONG`/`NTSTATUS`; correctly aligned `OBJECT_ATTRIBUTES`, `UNICODE_STRING`, and `IO_STATUS_BLOCK`; explicit function signatures; careful UTF-16 byte lengths; and deterministic handle ownership. A pure-Python binding must be tested under every supported CPython version and architecture. The least-risk initial scope, if later approved, is local fixed NTFS volumes only; reject UNC/SMB, mapped drives, removable/FAT/exFAT, ReFS, CSVFS, and unknown filesystems until independently demonstrated. This is a proposed narrowing, not a project-established compatibility promise.

- **Junctions and mount points:** reject any `FILE_ATTRIBUTE_REPARSE_POINT` on each opened component, including directory and volume mount-point tags.
- **Other reparse tags:** reject all tags, including cloud/filter-provider tags; do not try to interpret target data.
- **Hard links:** do not confuse a hard link with a reparse point. The current POSIX code accepts any regular file and does not check link count. For Windows, rely on a protected plan directory and publish from a held newly created file handle; decide whether existing files with link count greater than one should be rejected. Test that policy. A same-volume hard-link publish cannot cover cross-volume storage.
- **UNC/SMB:** reject in the initial scope. Server-side semantics, sharing races, durability, and reparse behavior differ; Win32 docs enumerate SMB capability differences for file information operations.
- **Volume roots:** define how the root handle is obtained and pinned. Reject drive-relative paths (`C:foo`), device namespaces, and ambiguous DOS aliases. Prefer an explicit local volume identity and verify filesystem type; a path-rooted `CreateFileW` call alone does not establish safe traversal of preceding user-controlled components.
- **Concurrent replacement:** parent handles prevent later operations from being redirected by replacing the parent pathname. Tests must race replacement of a child entry before open, after open, and during create/publish. Before open, an attacker with write access to that parent may substitute another ordinary child; validate identity/ACL and explicitly define whether any same-parent substitution is acceptable. Once a handle is returned, subsequent I/O must remain on that handle’s object.

### Required security tests

1. Run existing Phase206/207 POSIX traversal, symlink, mode, artifact-integrity, idempotence, no-overwrite, and adapter-not-called assertions unchanged on Linux.
2. On every supported Windows/filesystem combination, test symlinks, junctions, volume mount points, and representative unknown reparse tags at every root component, plan directory, temp file, final artifact, and preexisting artifact. Assert failure occurs before adapter access and outside sentinel files remain byte-identical.
3. Race parent and child directory replacement before and after handle acquisition. Use barriers and repeated adversarial schedules; assert operations either stay within the exact held directory identity or fail closed.
4. Concurrently create the same plan and final artifact. Assert one exclusive create wins, no final artifact is overwritten, collision with matching bytes is idempotent, differing bytes fail, and readers never see partial content.
5. Replace the temp directory entry after creation but before publication. Prove publication binds the final name to the original open file handle, never a raced path. Inspect file IDs before/after publication.
6. ACL matrix: protected and unprotected DACLs; owner mismatch; broad inherited and explicit read/write/delete grants; deny ACEs; SYSTEM and any explicitly allowed service SID; owner-rights ACE; null/empty DACL; ACL change during setup. Verify no unsupported ACE pattern is silently accepted.
7. Test hard links to external same-volume files, link count, cross-volume behavior, cleanup, and the selected reject/allow rule.
8. Test local NTFS, unsupported filesystems, UNC/SMB, mapped and drive-relative paths, volume GUID paths, ADS (`:`), device names, trailing dots/spaces, case collisions, reserved names, and long paths. Unsupported targets must fail closed.
9. Inject failure/crash between create, write, file flush, rename/publish, directory metadata durability, digest verification, and temp cleanup. Specify what recovery promises after process crash versus OS crash/power loss.
10. Demonstrate supported Windows versions and x86/x64 ABI behavior in CI, including real concurrent/reparse adversaries; run Phase206/207 and full canonical suites on every supported platform. No new skips or weakened assertions.

### Decision and unresolved risks

The problem is technically addressable for a narrowly defined local-filesystem scope using handle-relative operations, per-component reparse-point opens/rejection, handle-bound creation and publication, and strict ACL checks. However, **a security-equivalent implementation is not yet established for this project’s compatibility requirements**: the project does not define Windows versions/architectures/filesystems, `OBJ_DONT_REPARSE` lacks a documented user-mode contract in the API reference, ACL policy is incomplete, and directory-entry crash durability is not established. The safer current decision is to retain Windows fail-closed behavior. A later reviewed implementation may target only a narrowed platform/filesystem contract after the required experiments and acceptance tests.

| Priority | Risk | Status / gate |
|---|---|---|
| P0 | Historical Delta credential exposure | Open pending account owner’s independent provider-side rotation/revocation confirmation; treat as compromised. |
| P1 | Windows capture persistence unavailable | Confirmed platform limitation; retain fail-closed behavior. |
| P1 | Native relative-open/reparse behavior and Windows ACL policy | Unproven for supported versions/filesystems; define target matrix and demonstrate all adversarial tests before implementation. |
| P1 | Published-artifact durability after OS crash/power loss | Unproven for directory entry persistence; document weaker guarantee or retain fail-closed if equivalent durability is required. |
| P1 | Existing 18 integrity-test failures from prior run | Reclassified as stale Git index stat metadata, not docs/manifest/source change; exact 18 pass after index refresh. Confirm clean baseline run below. |

## References

- Microsoft, [NtCreateFile (winternl.h)](https://learn.microsoft.com/en-us/windows/win32/api/winternl/nf-winternl-ntcreatefile).
- Microsoft, [Reparse points](https://learn.microsoft.com/en-us/windows/win32/fileio/reparse-points).
- Microsoft, [CreateFileW](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew).
- Microsoft, [FILE_RENAME_INFO](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_rename_info) and [SetFileInformationByHandle](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-setfileinformationbyhandle).
- Microsoft, [FlushFileBuffers](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-flushfilebuffers).
- Microsoft, [Hard links and junctions](https://learn.microsoft.com/en-us/windows/win32/fileio/hard-links-and-junctions).
