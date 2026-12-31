# Exported Tree Reconciliation

**Compared:** preserved export at `C:\Users\Admin\Downloads\ORIGINAL-QUANTENGINE-30OCT-main\ORIGINAL-QUANTENGINE-30OCT-main` against authentic remote `main` at `501014b59ce2d325846eb751ea2d407a42f5a49f`.  
**Working branch:** `codex/production-hardening-next`, created from that exact SHA.  
**Scope:** file paths and SHA-256 content comparison. Text-file line endings were normalized for comparison because the export uses LF and this Windows checkout initially materialized CRLF under Git for Windows `core.autocrlf=true`.

## Results

- Remote `main` contains 2,684 files at the compared commit.
- The export contains 2,685 non-cache source/evidence files, including the forensic baseline produced in the preceding milestone.
- All 2,684 paths found in both trees match after newline normalization except `BUILD_MANIFEST.sha256`.
- The sole export-only source/document file is `docs/production/REPOSITORY_FORENSIC_BASELINE.md`; it was retained in this branch because remote `main` did not contain it.
- The exported manifest differs from the remote manifest because the export manifest was regenerated to cover the added baseline report. The newer remote manifest was not overwritten with that export version. After retaining the report and adding reconciliation/design/baseline records, the canonical generator produced the branch manifest (2,688 entries), and `--verify --strict` passed with 0 problems against the exact Git archive plus the retained documents.
- No remote-only paths were found. No export-only application source, configuration, script, or research artifact was found.
- The export also contained 1,167 generated files created by the earlier Windows test run: 1,162 Python bytecode files and 5 pytest cache files. These were omitted from the authentic checkout. The complete path list is in `EXPORTED_TREE_OMITTED_GENERATED_FILES.txt`.

## Classification

| Class | Files | Decision |
|---|---|---|
| A. Already present in remote `main` | 2,683 common files other than the manifest | Use the remote versions. Their normalized content matches the export. |
| B. Useful local-only documentation/reports | `docs/production/REPOSITORY_FORENSIC_BASELINE.md` | Retained in the branch unchanged from the preserved export. |
| C. Useful local-only source changes | None found | No source files copied. |
| D. Generated/cache/environment files | 1,167 listed in `EXPORTED_TREE_OMITTED_GENERATED_FILES.txt` | Omitted from the branch. They remain in the preserved evidence export. |
| E. Conflicting or unexplained differences | Export `BUILD_MANIFEST.sha256` | Not copied. It includes the local report and is tied to the exported tree. The authentic branch manifest is regenerated canonically after documentation additions. |

## Preservation and provenance notes

The exported folder was not deleted, renamed, or overwritten. Its baseline report and current manifest remain there. The branch starts at remote `main` SHA `501014b59ce2d325846eb751ea2d407a42f5a49f`, and PR #59 merge `501014b59ce2d325846eb751ea2d407a42f5a49f` is in its ancestry. No application-code changes have been made as part of this reconciliation.
