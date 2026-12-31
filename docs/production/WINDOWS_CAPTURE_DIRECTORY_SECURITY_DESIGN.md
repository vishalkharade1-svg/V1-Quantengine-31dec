# Windows Capture Directory Security Design

**Status:** Design for review; no implementation change is included.  
**Affected code:** `core/execution/historical_capture_orchestrator.py`, especially `_open_capture_plan_directory`, `_read_capture_artifact_at`, and `_safe_json_write_at`.  
**Affected regression suites:** `tests/test_phase206_historical_capture_pipeline.py` and `tests/test_phase207_durable_capture_resume.py`.

## Problem and security goal

On Windows, the current helper rejects the platform when `os.O_NOFOLLOW` or `os.O_DIRECTORY` is missing. The failing full-suite run showed 43 Phase206/Phase207 failures for this shared reason. The guard is fail-closed: it prevents filesystem operations from proceeding without the guarantees the current implementation expects.

The implementation must keep these properties:

- Reject unsafe plan and artifact names before filesystem access.
- Walk every storage-root ancestor without following symbolic links or other reparse points.
- Hold the verified directory identity while opening child directories and files, so replacing a path after validation cannot redirect later operations.
- Create plan directories with access limited to the current operator, with equivalent ACL checks on Windows.
- Read only regular files and refuse reparse points.
- Create temporary artifacts exclusively, write and flush complete contents, and publish immutable final names atomically without overwriting existing evidence.
- Accept an existing artifact only when it is a regular file whose bytes match the expected digest.
- Preserve fail-closed behavior whenever a required Windows primitive or filesystem guarantee is unavailable.

## Existing POSIX guarantees

`_open_capture_plan_directory` validates `plan_id`, opens the filesystem root with `O_DIRECTORY|O_NOFOLLOW`, and walks each storage-root component relative to an already-open parent descriptor. It creates missing storage-root components relative to that descriptor, then opens the plan directory the same way. It checks the plan directory mode for group/other access.

Artifact reads use `openat`-style `dir_fd` access with `O_NOFOLLOW`, then verify with `fstat` that the opened object is a regular file. Writes create a random temporary file using `O_CREAT|O_EXCL|O_NOFOLLOW`, write and `fsync` it, and publish with a no-follow hard link in the same opened directory. Existing final names are never replaced: matching bytes are idempotently accepted and different bytes are refused. The directory descriptor is synced after publication, and the temporary name is removed in a `finally` block.

The important guarantee comes from descriptor-relative operations on a held directory handle. A check of a string path followed by a normal open would leave a directory-substitution race.

## Windows API assessment

Python’s Windows `os` module does not provide the POSIX `dir_fd`, `O_NOFOLLOW`, and `O_DIRECTORY` contract used by these functions. `Path.resolve()`, `Path.open()`, and checking `is_symlink()` before opening are not equivalent: an ancestor can be replaced between the check and the open, and Windows reparse points include junctions and mount points in addition to symbolic links.

The design candidate is a small, isolated Windows filesystem backend using handle-relative native operations:

1. Open and retain a handle to the trusted volume/root directory.
2. Open each path component relative to the previously retained directory handle with `NtCreateFile` and a `RootDirectory` handle. Use `FILE_OPEN_REPARSE_POINT` and `OBJ_DONT_REPARSE` where supported, request directory-only opens for directory components, and verify the returned handle’s file type and reparse attributes with handle-based information queries before proceeding.
3. Use only a single validated component name at each relative open. Reject separators, drive/volume syntax, alternate data stream colons, dot components, and names that the target filesystem treats as device aliases. Preserve the existing UUID-like plan/capture identity constraints.
4. Retain the plan-directory handle throughout read/write operations. Open artifact files relative to it, request non-directory opens, inspect the opened handle for reparse status and regular-file characteristics, and never reopen via an unchecked absolute path.
5. Create temporary files with create-new semantics (`FILE_CREATE`) relative to the held plan handle. Write and flush through that file handle. Publish the completed immutable artifact through a same-directory handle-based link/rename operation that fails if the destination exists; do not emulate exclusivity with an existence check followed by creation.
6. Validate the plan directory’s owner and DACL through the opened handle. Permit only the operator and explicitly required system principals to access it; reject inherited or explicit grants that allow other principals to read or modify capture evidence. Define this check in SID/ACL terms rather than mapping POSIX mode bits mechanically.
7. Close all handles on every path. If native relative opens, no-reparse enforcement, exclusive creation, ACL validation, or required durability cannot be established on a filesystem, return the existing fail-closed persistence error.

`NtCreateFile`, `OBJECT_ATTRIBUTES.RootDirectory`, and `OBJ_DONT_REPARSE` require careful Windows-specific validation. Before implementation, confirm supported Windows versions, Python ABI/handle types, NTSTATUS mapping, volume and UNC behavior, and compatibility with the filesystems QuantEngine supports. A `CreateFileW`-only full-path implementation is insufficient unless the same ancestor-substitution protection is independently proven; holding a final handle after a path-based open does not undo a race in resolving its ancestors.

The existing POSIX implementation remains authoritative for non-Windows systems. The Windows backend must not change the POSIX path or its guarantees.

## Alternatives considered

- **Normal `Path.open()` or `open()` after `resolve()`/`is_symlink()`: rejected.** These are check-then-use sequences and do not prevent path substitution.
- **Only use `CreateFileW(FILE_FLAG_OPEN_REPARSE_POINT)`: insufficient by itself.** It controls treatment of the final component, while ancestor components may already have been traversed by name.
- **Skip the failing tests or weaken symlink assertions: rejected.** That would hide a platform coverage gap and remove existing safety requirements.
- **Keep Windows fail-closed: acceptable interim behavior.** If a handle-relative backend cannot be demonstrated to preserve the threat model, document the unsupported platform and retain refusal to read/write capture artifacts there.

## Threat model and limits

The storage root and its ancestors may contain malicious symlinks, junctions, mount points, or be replaced concurrently by another process with write access. Artifact names and existing artifact entries may be malicious. The capture process must not escape the configured storage root, follow a reparse point, overwrite immutable evidence, or accept a non-regular artifact.

ACL checks protect confidentiality/integrity against other local principals. They cannot make data private from an administrator, kernel, or the same user account with equivalent authority. Hard links and network filesystem semantics must be explicitly assessed; if they make identity or durability guarantees ambiguous, reject those storage targets or document a narrower supported-filesystem contract.

## Required security tests before implementation can be accepted

- Preserve existing plan-id traversal rejection, symlinked root and ancestor rejection, symlinked plan directory rejection, symlinked artifact rejection, and group/other access rejection.
- Add Windows cases for junctions and other reparse tags at every ancestor, plan directory, and artifact component.
- Exercise directory replacement between parent open and child open; prove the held-handle relative operation stays within the original parent or fails closed.
- Exercise concurrent attempts to create the same plan and artifact names; assert one create wins, no overwrite occurs, and readers never observe a partially published final file.
- Test pre-existing matching and mismatching artifact bytes, non-regular files, access-denied ACLs, inherited broad ACL entries, and unsupported filesystems.
- Test volume roots, drive-relative paths, UNC paths, alternate data streams, reserved names, and traversal encodings.
- Inject failures during temp creation, write, flush, publish, directory durability operation, and cleanup; verify no unsafe final artifact appears and recovery behavior remains deterministic.
- Keep all tests asserting no adapter call occurs after storage validation fails.
- Run Phase206, Phase207, security-focused tests, and the complete canonical suite on Windows and Linux without skips added for this behavior.

## Acceptance gate

Do not implement until this design is reviewed. Implementation acceptance requires a documented primitive-by-primitive mapping to the POSIX guarantees above, adversarial Windows tests that demonstrate the race and reparse protections, preserved immutable publication semantics, and a full cross-platform test result. If any guarantee cannot be demonstrated, retain Windows fail-closed behavior and record the limitation.
