# Windows Platform Contract and Capture Security Decision

**Date:** 2026-11-20  
**Repository baseline:** `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Branch:** `codex/production-hardening-next`  
**Decision status:** Proposed contract for review; not adopted. Isolated native prototype **not authorized by the evidence gate and not created**. Production application and tests are unchanged.

## Decision summary

The current repository does not define a Windows release, architecture, or filesystem compatibility contract. Its README asks users to use Python 3.12; Windows CI workflows use `windows-latest` and Python 3.12, which do not pin an operating-system release. The local baseline run was on Windows 10 Pro 22H2, build 19045, with CPython 3.12.10 64-bit AMD64. Windows 10 22H2 Home/Pro reached end of regular Microsoft support on 2025-10-14. ESU enrollment for this particular machine was not established, so this machine is useful as diagnostic evidence but cannot establish behavior or support on a currently serviced Windows release. [Microsoft Windows 10 lifecycle](https://learn.microsoft.com/en-us/lifecycle/announcements/windows-10-end-of-support).

**Recommendation:** adopt a narrower Windows contract if Windows capture persistence is a product requirement, but require explicit owner acceptance of the scope below. The contract must not be represented as already supported. A narrowly scoped implementation is technically plausible for path traversal, reparse handling, exclusive creation, ACL isolation, and no-replace publication. It is **not currently defensible as a complete implementation** because no supported user-mode operation has been established to make the parent-directory entry durable across OS crash or power loss. Since durable resume is part of the existing feature, retain Windows fail-closed behavior and do not build the prototype under this milestone’s gate.

## Proposed platform contract — not yet adopted

| Dimension | Proposed supported scope | Explicitly excluded |
|---|---|---|
| Windows client | Windows 11 25H2 and 26H2, on fully serviced x64 editions/builds. | Windows 10; Windows 11 24H2, 26H1, and earlier releases; Insider/preview builds; x86 and ARM64. Version 26H1 is excluded because it is a distinct device-scoped release and is outside the proposed test matrix. |
| Windows Server | Windows Server 2022 and 2025 LTSC, fully patched, x64, Desktop Experience only. | Server 2019 and earlier; Server Core; SAC/preview releases; ARM64. Server 2022 remains within extended support through 2031-10-14; mainstream support has ended. |
| Python | CPython 3.12.x, x64 AMD64 only, matching the repository README and Windows CI Python version. Require a security-maintained distribution and record its exact patch/build. | PyPy, embedded/Store variants until separately tested, 32-bit x86, ARM64, CPython versions other than 3.12.x. |
| Filesystem | Local, fixed, basic NTFS volume only; standard NTFS files/directories and ACLs. | ReFS, FAT/FAT32, exFAT, CSVFS, Dev Drive, deduplicated/storage-space/provider-backed variants until tested, unknown file systems, and any volume whose required capabilities cannot be verified. |
| Namespace | Operator-provisioned per-user capture directory on the same local NTFS volume as its volume-GUID root. Walk from a verified volume-root handle, one component at a time. | UNC paths, SMB, mapped/network drives, removable media, optical media, device paths, `GLOBALROOT`, drive-relative names such as `C:foo`, alternate data streams, DOS device aliases, mounted-folder/reparse components, and ambiguous DOS path spellings. |
| Process/security boundary | Unelevated process under one non-service interactive operator SID; owner and `SYSTEM` are the only allowed principals for capture data. Administrator/kernel and same-SID processes are outside the threat model. | Elevated/admin execution, shared multi-user capture directories, service identities until separately specified, and claims of tamper-proof storage against the owner or administrators. |

Windows 11 25H2 and 26H2 are currently serviced releases; 24H2 Home/Pro passed end of servicing on 2026-10-13. Windows Server 2025 and 2022 are the proposed server releases. These are a recommendation based on current lifecycle information, not a claim that the repository has tested them. [Windows 11 release status](https://learn.microsoft.com/en-us/windows/release-health/supported-versions-windows-client), [Windows Server release status](https://learn.microsoft.com/en-us/windows-server/get-started/windows-server-release-info).

Python 3.12 remains in security-fixes-only maintenance through October 2028. Python.org’s current 3.12 release notes say later security releases are source-only and the last full bug-fix release with Windows binary installers was 3.12.10. The project must name its security-maintained Windows CPython distribution or move the tested runtime contract to a newer maintained branch before adopting this contract. [Python version status](https://devguide.python.org/versions/), [Python 3.12.16 release notes](https://www.python.org/downloads/release/python-31216/).

### Storage root and volume identity

The proposed contract requires the operator/deployer to provision a dedicated capture directory on a local fixed NTFS volume, under a parent chain that untrusted principals cannot modify. Provisioning records the canonical volume GUID path, volume serial, and capture-root `FILE_ID_INFO` in access-controlled configuration. The path must not be a drive-relative path or UNC name. On every process start:

1. Open the volume root as a directory handle using the canonical volume-GUID root, with directory/open-reparse semantics.
2. Query filesystem and volume information through the opened handle. Require filesystem name `NTFS`, persistent ACL and hard-link support flags, local fixed-volume classification, and matching volume identity. Use the canonical volume-GUID path plus the handle-reported volume serial; if the current volume namespace cannot be bound to the recorded identity or local/fixed status is ambiguous, fail closed.
3. Traverse from that handle one literal path component at a time. Reject any component that is a reparse point, volume crossing, device/ADS alias, or invalid directory. Require the trusted root and all parent directories to have ACLs that prevent untrusted principals from adding, deleting, or renaming path components. Compare the final capture root’s owner, protected DACL, volume serial, and file ID with the provisioned values.
4. Treat the held handle as the authority for the operation; a file ID is an identity check, not a lifetime lock, and may be reused after deletion. Revalidate the recorded identity after opening the root on every process start.
5. Keep the root and plan-directory handles open for the duration of operations; perform every later child operation relative to those handles, never by reopening a full path.

`GetVolumeInformationByHandleW` can report filesystem and volume information for an opened file handle; `FILE_ID_INFO` reports a volume serial and file ID. Those queries are useful checks, but they do not themselves prove that a root namespace was safely acquired, that a path chain cannot be replaced, or that writes are durable. [GetVolumeInformationByHandleW](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-getvolumeinformationbyhandlew), [FILE_ID_INFO](https://learn.microsoft.com/en-us/windows/desktop/api/winbase/ns-winbase-file_id_info).

The project must explicitly accept this narrower contract and make its Windows CI use pinned VM images for each supported release. `windows-latest` is not sufficient evidence for a release-specific security contract.

## Native-operation guarantees and remaining assumptions

| Property | Candidate operation and documented guarantee | Remaining assumption / acceptance requirement |
|---|---|---|
| 1. Handle-relative traversal | User-mode `NtCreateFile` accepts a `RootDirectory` handle and a relative object name. Use exactly one validated component per call, `FILE_DIRECTORY_FILE` for directories, and a previously held parent handle. | `RootDirectory` makes lookup relative to the supplied directory object; it does not authenticate that the correct root handle was chosen or promise that the named child cannot be replaced before the call. The starting volume-GUID root and every ancestor’s ACL must be trusted; test replacement races and fail closed if that trust is absent. Never set `OBJ_DONT_REPARSE` as a required guarantee: Microsoft’s user-mode reference documents `OBJECT_ATTRIBUTES.Attributes` as zero or `OBJ_CASE_INSENSITIVE`, not a supported `OBJ_DONT_REPARSE` contract. |
| 2. Reparse rejection on the same handle | Open each single component with `FILE_OPEN_REPARSE_POINT`, then query that returned handle with `GetFileInformationByHandleEx(FileAttributeTagInfo)` and reject `FILE_ATTRIBUTE_REPARSE_POINT`. Microsoft documents that normal reparse processing is bypassed and the reparse-point object itself is opened. | This avoids relying on a path precheck and catches junctions, mount points, symlinks, and unknown tags if the file system returns the documented attributes. Test this exact sequence on every supported build/NTFS version; any query failure or unknown behavior fails closed. A multi-component relative name would invalidate the single-component argument and is forbidden. |
| 3. Directory/file identity | On the same handle, require directory attributes for directories and `FILE_NON_DIRECTORY_FILE` plus non-directory/regular-file checks for artifacts. Compare `FILE_ID_INFO` and volume serial against the root; retain handles. | File IDs are diagnostic identity values, not locks, and may be reused over time. Handle lifetime is the primary protection against path replacement after open. Reject volume-ID mismatch and any type/query failure. |
| 4. Exclusive temp creation | `NtCreateFile` with `RootDirectory=plan_handle`, one random component, `CreateDisposition=FILE_CREATE`, and `FILE_NON_DIRECTORY_FILE`. Microsoft documents that `FILE_CREATE` fails if the name already exists. | Use restrictive share flags and explicit create security. Verify returned handle type, reparse status, volume, and file ID. A create collision is not retried by opening an existing temp file. |
| 5. Owner and DACL | Create directories/files with explicit owner SID and protected DACL; query owner and DACL from each existing directory/file handle. Require DACL present and protected; allow only the current operator SID and LocalSystem with narrowly defined rights. Reject unknown, inherited, broad, null-DACL, or ambiguous ACE patterns. | DACL ACE evaluation, group membership, owner implicit rights, `OWNER RIGHTS`, deny ACEs, inherited ACEs, SYSTEM access, and administrator override must be specified and tested. The owner can change its own DACL; same-SID actors and administrators remain out of scope. A protected DACL prevents parent ACE inheritance, not administrator/kernel access. |
| 6. Immutable no-replace publication | Keep the newly created temp file handle open with the required `DELETE` access; flush its data; publish via `SetFileInformationByHandle(FileRenameInfo)` on that same source handle, with the held plan directory as `FILE_RENAME_INFO.RootDirectory`, a single final component, and `ReplaceIfExists=FALSE`. The Win32 reference documents relative target names and failure if destination exists. | The project must demonstrate this operation on every supported NTFS build, including concurrent destination creation. On collision, safely open and verify the existing final artifact; never replace. Do not use `CreateHardLinkW` or a source pathname to publish because a name-based reopen is raceable. |
| 7. Concurrent directory/artifact replacement | Held directory handles bind operations to the opened parent object; `FILE_CREATE` and no-replace rename perform collision decisions at the filesystem operation rather than an existence-check/open sequence. | A same-SID process can modify the owner’s directory, bypassing the inter-principal DACL boundary. Test separate-process races before and after handle acquisition. If a parent is writable by an untrusted principal, refuse the storage root. Establish post-success lookup visibility and recovery semantics under concurrent delete/rename attempts. |
| 8. Hard links | Use rename for publication, so no second link is required. Query `nNumberOfLinks` from handle information and require exactly one for temp/final artifacts if the file system reports it reliably. Reject pre-existing artifacts with more than one link. | NTFS hard links are not reparse points; a “no reparse point” check does not reject them. Link-count checks are snapshot observations, not a lock against a same-SID writer. Test same-volume external links, replacement races, counts before/after rename, and fail closed when link count is unsupported. |
| 9. File-data flush | Write all bytes through the held file handle, check every write, then call `FlushFileBuffers` on that file handle and require success before publication. | This establishes the documented file-buffer flush request, not power-loss guarantees of the storage device and not parent-directory entry durability. Hardware/controller caches and filesystem behavior remain in scope for acceptance. |
| 10. Directory-entry durability | No accepted operation is identified. `FlushFileBuffers` documents flushing buffers for a file and requires `GENERIC_WRITE`; it does not establish that a normal user-mode directory handle durably commits a create/rename. | **Unresolved blocker.** Process-crash behavior can be tested after a successful rename while the OS remains running, but OS crash/power-loss persistence cannot be claimed from file-data flush alone. A filesystem crash-consistency guarantee is not a guarantee that this particular acknowledged namespace update survives sudden power loss. Do not implement durable resume until this requirement is met or product owners explicitly revise the durability contract. |

Relevant Microsoft API references: [NtCreateFile](https://learn.microsoft.com/en-us/windows/win32/api/winternl/nf-winternl-ntcreatefile), [CreateFile reparse behavior](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew), [reparse points](https://learn.microsoft.com/en-us/windows/win32/fileio/reparse-points), [SetFileInformationByHandle](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-setfileinformationbyhandle), [FILE_RENAME_INFO](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_rename_info), [FlushFileBuffers](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-flushfilebuffers), [protected DACL control](https://learn.microsoft.com/en-us/windows/win32/secauthz/security-descriptor-control), and [hard links and junctions](https://learn.microsoft.com/en-us/windows/win32/fileio/hard-links-and-junctions).

## Prototype decision

**No prototype is created.** The platform scope can be bounded, but Task 2 does not establish the required directory-entry durability after OS crash or power loss. The user’s explicit gate says to stop if any required guarantee cannot be established. A prototype that proves only path confinement, ACLs, and process-level atomicity would not satisfy durable capture resume and could create false assurance. Do not substitute `OBJ_DONT_REPARSE`, a path-based fallback, an existence check, or an unverified directory flush.

The proposed API path below is a review hypothesis only, not an implementation or proven guarantee:

1. Open the trusted volume-GUID root and validate its handle-based NTFS/volume identity.
2. Traverse one component at a time with `NtCreateFile(RootDirectory=held_parent, FILE_DIRECTORY_FILE|FILE_OPEN_REPARSE_POINT)`, then query the same handle and reject any reparse attribute, unexpected file ID/volume, or ACL.
3. Create the plan directory with `FILE_CREATE` and a protected explicit security descriptor; if it already exists, open and validate it before use.
4. Create a random temp file relative to the held plan handle with `FILE_CREATE`, a non-directory requirement, explicit ACL, and restrictive access/share flags.
5. Write/flush through the open file handle; perform no-replace rename of that exact handle with `SetFileInformationByHandle(FileRenameInfo)` and a relative root-directory handle.
6. Read/reconcile final artifacts through a newly opened handle relative to the held plan directory, reject reparse/non-regular/multi-link entries, and compare digest.
7. Refuse all roots/filesystems/namespaces outside the proposed contract.

Every primitive beyond the published API’s narrow behavior requires a platform-specific race test; the sequence above is not certified security equivalence.

## Acceptance evidence matrix

No prototype means new adversarial tests were not run. The existing Phase206/207 suites were not modified, weakened, or skipped. The Windows baseline fails closed before most filesystem assertions can exercise their intended branch.

| Acceptance area | Required evidence | Current evidence/result |
|---|---|---|
| Symlink | Open a symlink component itself, reject on same-handle reparse query; verify outside sentinel unchanged and adapter not called. | Not demonstrated by a Windows backend. Existing Phase207 symlink assertions remain unchanged; they fail at the current platform guard. |
| Junction | Same as symlink at each ancestor, plan directory, temp, and artifact. | Not demonstrated. |
| Volume mount point | Reject mount point at each traversed component; verify volume ID never changes. | Not demonstrated. |
| Unknown reparse tag | Create an unknown/test filter reparse tag and reject every tag, not only symlink/junction tags. | Not demonstrated. |
| Parent replacement race | Race rename/reparse substitution before and after parent handle open; prove operations remain relative to the held parent or fail closed. | Not demonstrated. |
| Child replacement race | Race ordinary-directory and reparse substitution before child open and after child handle acquisition; verify documented policy and handle identity. | Not demonstrated. |
| Concurrent plan creation | Barrier-start competing processes; exactly one `FILE_CREATE` succeeds; losers validate owner/DACL or fail; no escape. | Not demonstrated. |
| Concurrent artifact creation | Barrier-start competing publishers; one final name only; no overwrite; matching digest is idempotent; different digest fails. | Not demonstrated. |
| Temporary-entry replacement | Replace temp directory entry after file creation but before rename; prove final name is bound to original open file ID, never the replacement path. | Not demonstrated. |
| ACL inheritance/broad grants | Test protected/unprotected DACL, inherited and explicit broad allow, owner mismatch, group SID, null DACL, deny ACE order, SYSTEM, and owner-rights. | Not demonstrated. Existing POSIX mode assertion is unchanged and fails at the Windows platform guard. |
| Hard links | Create same-volume external hard link, verify `nNumberOfLinks`, ensure it is rejected; test link-count races. | Not demonstrated. |
| Unsupported filesystem/namespace | Assert fail-closed for UNC/SMB, mapped drive, removable, ReFS, FAT/exFAT, CSVFS, device paths, ADS, drive-relative names, and volume crossings. | Not demonstrated. |
| File-data flush | Inject short writes and flush failures; require no publication after failure. | Not demonstrated. |
| Process-crash recovery | Kill process before/after file flush, before/after rename, and after success; validate temp cleanup/quarantine and final digest. | Not demonstrated for a Windows prototype. Existing durable-resume tests fail before writes on Windows. |
| OS crash/power loss | Use a controlled VM/storage fault harness across rename/flush boundaries; verify acknowledged final directory entry and bytes survive or state a weaker approved contract. | **Blocking; no documented directory flush guarantee established.** |
| Phase206/207 unchanged | Preserve all current assertions and run focused tests on every supported Windows and POSIX build. | Test files unchanged. Current Windows focused result from prior baseline: Phase206 28 passed/11 failed; Phase207 13 passed/32 failed. All 43 share the no-follow-operation guard. |
| Full canonical suite | Run `python -m pytest tests/ -q` on every pinned supported Windows and POSIX platform, with pass/fail/skip/subtest counts and captured logs. | Windows clean-baseline on this unsupported Windows 10 22H2 host: 5,334 passed, 43 failed, 67 skipped, 462 subtests passed; all 43 are Phase206/207. No full-suite run on proposed Windows 11/Server targets in this milestone. Prior CI was not a pin to specific Windows releases and does not substitute for this matrix. |

## Baseline and risk status

- Clean baseline at the required SHA: `5,334 passed, 43 failed, 67 skipped, 462 subtests passed, 2 warnings` (`python -m pytest tests/ -q`); exact 43 failures are in [BASELINE_ISOLATION_AND_WINDOWS_SECURITY_REVIEW.md](C:/Users/Admin/Projects/ORIGINAL-QUANTENGINE-30OCT/docs/production/BASELINE_ISOLATION_AND_WINDOWS_SECURITY_REVIEW.md) and the full log at `C:\Users\Admin\Projects\quantengine-baseline-logs\clean-baseline-full-suite.txt`.
- Documentation branch: the exact 18 repository-integrity node IDs pass after Git index metadata refresh; the previous extra failures were stale-index status noise, not added files or changed research content.
- Current local test platform: Windows 10 Pro 22H2 build 19045, CPython 3.12.10 x64 AMD64. Because this Windows release is out of support, its test result is diagnostic only.
- No native prototype/security tests were run; no Windows security guarantee is claimed.

| Priority | Risk | Status |
|---|---|---|
| P0 | Historical Delta credential exposure | Open. Continue treating it as compromised until the account owner independently confirms provider-side rotation/revocation. No credential use or rotation occurred. |
| P1 | Phase206/207 capture persistence on Windows | Open; currently fail-closed because Python lacks required POSIX flags. No Windows backend was implemented. |
| P1 | Supported Windows/CPython/filesystem contract | Undefined by project today. Proposed restricted matrix above requires explicit owner adoption and pinned CI before any support claim. |
| P1 | Maintained CPython 3.12 Windows distribution | Python 3.12 is security-only; current upstream security releases are source-only. The project has not identified a maintained x64 Windows distribution or adopted a newer tested CPython branch. |
| P1 | OS-crash/power-loss directory-entry durability | Unresolved blocker; no documented supported user-mode operation or prototype evidence establishes it. |
| P1 | Security equivalence of native traversal, ACLs, rename, and races | Unproven until adversarial tests pass on each supported Windows build and local NTFS target. |

**Final recommendation:** keep Windows capture persistence fail-closed. Consider adopting the narrow contract above only after owner review, CPython distribution selection, and a documented resolution for directory-entry durability. No application behavior, execution control, or POSIX implementation was changed. PAPER/RESEARCH ONLY; LIVE remains NO-GO.

## Milestone 2 status

The Milestone 1 failure register remains the source for the 43 Phase206/207 node IDs and their exact Windows failure mechanism. This milestone did not rerun those tests or implement a filesystem backend. The supported Windows/filesystem contract remains undefined and the capture path must remain fail-closed; the 43 failures are not evidence that a permissive fallback is safe. No OS-crash or power-loss guarantee is established.

## Milestone 3 carry-forward

Milestone 3 did not modify or rerun the Phase206/207 capture implementation. Its current environment is Windows 10.0.19045 / CPython 3.12.10 x64, which is not within the proposed support contract above. The historical 43 failures remain an explicit platform-support issue; no permissive fallback or native security equivalence is inferred. **Fail-closed behavior remains required, and Windows durable capture support remains unapproved.**
