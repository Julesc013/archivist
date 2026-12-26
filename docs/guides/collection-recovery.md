# Recover a collection from several archive sets

Use **Collection restore** when one immutable plan was staged or copied into more
than one separately sealed archive set. It restores into one new directory and
can wait for another disk or cartridge while retaining already verified members.
Ordinary `RESTORE.py` continues to recover each individual set independently.
The collection coordinator requires Archivist, but neither the original source
files nor their original workspace is required; a fresh workspace can run it.

## Start with all sets available

Keep the output parent on ordinary writable disk storage, outside every source
archive. The output directory itself must not exist.

```sh
python archivist.py --workspace ./recovery-workspace collection-restore /media/disk-a/set /media/disk-b/set --output /restore/collection
```

Review the collection and immutable plan identities, source namespaces, package
selection, missing packages, largest expanded file and current destination
identity. The command asks for confirmation. `--yes` is available for a previously
reviewed noninteractive operation. `--permissions` requests ordinary permission
bits; absent that option, file contents and modification times are still checked.
An archive requiring user attributes needs a capable destination, or the explicit
`--discard-xattrs` loss choice.

The review separates `coverage_complete` from `capacity_ready`. Its `capacity`
record budgets available expanded file bytes, filesystem allocation rounding,
missing directories, entry names, native streams and cached manifests.
The session estimate uses the SQLite page size, schema, package records and
catalogues. It allows a second copy for rollback and space for the session
marker, journal framing and publication. The [allocation basis](resources.md#restore-space)
is visible at review. Quotas, actual metadata overhead and later writes can
still exhaust a volume. Only freshly read and checksum-matched existing files
earn reuse credit. Unreadable files receive no credit during read-only review. Unknown manifests on missing media remain unknown, and do not produce
a claim that the complete future collection fits.

Insufficient current space refuses before session creation. Execution repeats
the current review and rechecks after the owned storage exercise, before caching
manifests or reading payloads. It continues to check space at member boundaries.
Other processes can still consume space during an operation; refusal retains the
owned partial session and never publishes incomplete output.

For an [offline selection](archive-fleet.md#keep-an-external-archive-catalogue),
repeat `--catalogue-id ID` to require the same collection and immutable plan
as each recorded set. The current replica can be at a different location.
After approval, a changed catalogue or checksum list stops the attempt.
Reattach the expected set and repeat the review.

Use `--package PACKAGE_ID` to choose packages and their declared directory
metadata dependencies. Repeat `--member 'namespace/path'` to write just those
files or directory trees and their parents from that selection. Copy names
from the catalogue, preserving case and spaces. A directory can span packages.
Leave package IDs blank to include every part of the tree in the plan.
The desktop accepts one path per line. Use the shell for names with line breaks.

A review checks the decoders used by selected packages on the attached
media. If a decoder is missing, note the reported package ID. Connect the
matching reader or select independent packages by ID. A member filter
alone cannot skip verification of other packages in the selection. Repeat
the review after reconnecting media or changing the available tools.

The reader checks all the bytes in each chosen package. A missing volume keeps
the session waiting even when some requested files are present. Once all
selected manifests are available, any unmatched path blocks publication.
Resume without specifying paths to reuse the recorded selection. A different
selection requires a new session. A partial restore cannot establish that a
complete backup is recoverable.
Duplicate matching replicas do not duplicate logical members. Different plans,
conflicting package identities, colliding paths and changed existing files refuse.

## Rotate disks or cartridges

```sh
python archivist.py --workspace ./recovery-workspace collection-restore /media/current/set --output /restore/collection
```

If packages remain unavailable, the result is `WAITING_MEDIA`, with an owned
`session` path and the missing package evidence. It is not successful completion.
The desktop and CLI suggest the lowest known missing package ID. The
`next_media` field in JSON identifies the collection and plan. It includes the
source namespace and previous location when known. A range in
`missing_payload_ranges` includes both endpoints and may span many media.
Older sets sometimes identify only the remaining count.

Any matching set can come next. A previous path is a hint. The review checks
the current contents even when a drive letter or mount point is reused.
Attach a set and supply the exact returned session path.

```sh
python archivist.py --workspace ./recovery-workspace collection-restore /media/current/next-set --session /restore/.collection.archivist-restore-SESSION_ID
```

The placeholder `SESSION_ID` must be replaced by the returned path. Previously
attached media can be offline after their members were restored and verified.
The session caches checked manifests and collection declarations, rechecks present
restored bytes and retains progress in its own SQLite database. It is a recovery
work area, not a replacement archive format or an additional archival copy.

## Interruption and publication

A new session is initialized in a distinct private sibling directory, with its
ownership marker and complete database, then published without replacement.
A crash during initialization retains the `.initializing-*` scratch separately;
it does not turn an incomplete database into a resumable session. A retry may
initialize a fresh session without adopting or deleting that retained scratch.

Native Windows FAT/exFAT sessions additionally bind the unchanged `work` and
`manifests` child identities. Those filesystems can change a directory's file ID
when it is renamed, so the root ID alone cannot recognize the same published
session. Before final output publication, an immutable `PUBLICATION.json` binds
the exact top-level child identities, session intent and output parent. A retry
requires those identities and full member readback; copied replacement trees,
missing children and foreign publication records are refused. Empty sources
still contain their explicit source directory. A truly empty tree cannot supply
an ownership anchor. Other filesystems and older sessions keep their strict
root-identity contract. The native image qualification records the actual driver
behavior; modeled rename tests exercise the interruption protocol separately.

Each file is written to an owned temporary object, checked and published without
replacement. Cancellation retains partial objects. Completed member bytes can be
rechecked and reused; a conflicting file or unexpected entry is retained and
blocks completion. A fresh call performs the current review again. No operation
merges into an unrelated populated directory.

After an interruption, the same review and result show any matching partial
files still in the session's `work` directory. The shell reports
`capacity.retained_partials` at review and `retained_partials` on return.
The count covers regular, single-link member, manifest and native metadata
temporary files at the last capacity check. Compare `logical_bytes` with
`allocated_bytes`, the filesystem's reported allocation in 512-byte blocks
converted to bytes. Sparse files can have positive length with zero blocks.
If an entry cannot be counted, `complete` is false. Allocation is `null` for
an incomplete count or missing block information. An empty, completely
observed set uses zero bytes. Shared extents, compression, snapshots and
metadata can change what is actually freed. Check the restore state and
package coverage separately.

Partial files already affect free space. They earn no reuse credit, so the
next attempt still budgets the full size of an unfinished member. Each retry
can leave more partials. Keep the session through verification and any
reconciliation. A matching name alone cannot establish ownership. Archivist
leaves the files in place even after successful recovery.

### Retire an interrupted session

1. Stop every writer and keep the exact session path and last result.
   If the process stopped at publication, reconnect the same media and
   resume that session first. An existing output directory alone cannot
   establish success.
2. Keep the session while coverage is incomplete, a retry is possible,
   an expected file differs or the destination is in doubt. Free unrelated
   space or use another target if a complete retry cannot fit.
3. After `RESTORED_VERIFIED`, confirm the expected selection, contents,
   metadata and independent retained archive. Preserve the verification
   record outside the session. A selected restore covers only its selection.
4. Retire only a disposable session directory whose origin and entire
   contents you can account for. Review the exact path separately from the
   output, archive and workspace. If a link, replacement or unfamiliar
   file is present, keep it for inspection. Never sweep a parent directory
   using a name pattern. Retiring the session ends its ability to resume.

Directory metadata is applied last. While the session remains private, a retry
may restore the owner access needed to check bytes and reapply interrupted
restrictive metadata. Once the final output is published, reconciliation reads
it without silently repairing its contents, timestamps, permission bits or user
attributes. Observed timestamp/mode differences are reported; changed required
user attributes refuse. If published permissions prevent reading a member, that
readback cannot complete until the operator resolves access explicitly.

The final directory appears only after the required package coverage is complete.
If a crash follows that rename, a retry recognizes the same owned directory,
rechecks its contents and metadata, repeats the parent-directory durability
barrier and records completion. A changed output or parent identity refuses.
The protocol establishes these application checks; it does not establish a
controller or filesystem's behavior during physical power loss.

## Evidence

`tests/test_collection_restore.py` exercises multi-set recovery without original
sources/workspace, sequential media availability, duplicate replicas, missing or
changed files, foreign entries, cached-manifest damage, cancellation during file
and manifest work, restrictive metadata retry, metadata changes after publication,
and actual process death during initialization and after member/session publication.
Native release reports establish which operating systems ran those checks.
