# Export, transfer, review and run an archival plan

Use this workflow when preparing an archive on one host and executing it on
another. Consult the exact release receipt for native Windows/Linux/macOS handoff
coverage; the candidate gate now requires every ordered pair for ordinary files. Do not run foreign host-bound command text or edit the platform field
of a frozen intent. All paths below are examples; select actual existing
directories and distinct new outputs. Review every requested permission.

## 1. Plan on the producing host

In Sources, scan each mounted source and enable recorded file SHA-256 when
practical; this reads the complete files. Accept only reviewed exclusions.
In Plan, choose observations, grouping and encoding. Save the revision.

- **Export plan review** shows one page with directory dependencies from
  the selected sources. If those IDs exceed the available memory allowance,
  the report counts the omitted packages and withholds recovery commands.
  Review fewer sources or retry with more memory. Use a complete portable
  plan to transfer the decisions.
- **Export complete portable plan** includes all membership and source evidence
  and a selected build closure, without file payloads or permissions.
- **Operation details → Save execution file** freezes one complete local
  operation for the same application version/platform and workspace. It
  performs a separate reviewed file export, not the operation.

CLI equivalents using the portable entry point:

```sh
python archivist.py --workspace CONTROL handoff export PLAN_ID --output /safe/export/plan.handoff.jsonl
python archivist.py --workspace CONTROL export-intent build --arguments-json '{"plan_id":"PLAN_ID","output":"/safe/stage/new-set"}' --output /safe/export/build.intent.json
python archivist.py invoke --intent-file /safe/export/build.intent.json
```

In PowerShell or another shell, quote the JSON according to its own native
argument rules or use the GUI's exact file export. The saved intent omits
automatic approval; `--yes` is deliberate CLI consent to the current reviewed
operation, not a reusable media permission. A command file is not a script.

Choose an export directory outside all source, control, staging and registered
destination paths. Inspect exact counts and the full digest:

```sh
python archivist.py handoff inspect /safe/export/plan.handoff.jsonl --json
```

## 2. Receive on the execution host

Transfer the portable file and attach the actual originals. The file contains
metadata, not copies of their contents. Inspect it before opening any new
workspace. Use its observation IDs and historical source designations to write
a local binding file. Example (replace every ID and path):

```json
{
  "format": "ArchivistHandoffBindings/1",
  "sources": [
    {"snapshot_id": "scan-REPLACE", "root": "/mnt/original-a"},
    {"snapshot_id": "scan-REPLACE-SECOND", "root": "/mnt/original-b"}
  ],
  "protection": [
    {"original_root": "E:\\", "root": "/mnt/original-a"}
  ]
}
```

The protection array must list exactly the historical designations in the
inspection report; use an empty array if there are none. It is not a grant.
When any historical whole-media designation exists, every current source is
also conservatively designated. Use separate control, staging, export and
recovery/scratch storage. Read-only mounts/hardware write blockers remain
separate protections. Unknown native separation refuses.

With an absent or newly chosen control workspace, use this specialized CLI path
before GUI startup. It validates the control file and bindings before any
control or output write:

```sh
python archivist.py --workspace /safe/control handoff bind /safe/export/plan.handoff.jsonl --bindings /safe/export/bindings.json --expected-digest INSPECTED_SHA256 --staging /safe/stage/new-set --output /safe/export/local-build.intent.json
```

Review the current roots and explicit protection. After scanning and hashing,
the receiver compares the exact historical membership. A timestamp or ordinary
mode difference is a separate decision; inspect the refusal and, only if
acceptable, request reconciliation again with
`--accept-metadata-differences`. The receiving observation, not a fabricated
old timestamp, becomes local evidence. `--accept-unhashed` explicitly accepts
the weaker historical basis for files with no recorded digest. It does not
permit changed recorded timestamps, known hash mismatches, or changed
membership. New/missing/unreadable/changed members require an actual revised
plan. A foreign native-metadata profile is not silently changed to ordinary
files. The RC requires all mapped observations available to reconcile the
complete plan; later selected staging can use the existing partial-build route.

The optional staging and intent-output arguments must occur together. Omit both
to save only the local reconciled plan, then choose staging later. The GUI
provides **File → Inspect / reconcile portable plan** for an already approved
workspace. If the input has protection designations, establish them through the
new-workspace CLI procedure first; never temporarily clear protection.

## 3. Execute one phase at a time

Run the locally bound build intent:

```sh
python archivist.py invoke --intent-file /safe/export/local-build.intent.json
```

Confirm the exact scope and current capacity. After build success, verify the
actual staging set, register a separate destination and use its returned ID
when preparing the next copy. Use Operation details to save the ready local
copy intent, or the ordinary reviewed CLI commands. Do not predict compressed
artifact sizes or create a purported runnable tape phase before a verified
staging set exists. Retain staging and originals.

For mounted LTFS, follow [LTFS qualification](ltfs-qualification.md) and the
[finalization/remount lifecycle](../specs/20-ltfs-lifecycle.md); a file copy is
not evidence of physical unload and reload. For experimental Linux native tape,
follow [sequential transport](sequential-transport.md): separate measured disk
image space, explicitly identify the current drive/cartridge, prepare/verify
complete groups, review native write, synchronize and read back. Uncertain writes
are not automatically repeated; no erase, format or generic append is supplied.

## 4. Independently copy a sealed ordinary disk set

For a verified staged set, generate a complete non-authorizing checksum list.

```sh
python archivist.py --workspace /safe/control sealed-copy-manifest /safe/stage/new-set --output /safe/export/complete.sha256
```

This hashes every stored object including sidecars; it is not a new archive
or a payload decode. The list is usable with GNU `sha256sum --check --strict`.
It excludes working-state files such as BUILD.json, which are not part of the
sealed recovery closure. The recipe refuses exclusive-copy/LTFS inputs.

Manual GNU/Linux recipe: use an independently inspected ordinary writable
destination, an absent directory, and the trusted exported list (not an edited
or downloaded shell script). Verify the originals, then create the new target
with `mkdir` and copy each listed relative path with
`cp --parents --no-clobber -- "$relative_path" "$new_target"` from the root
of the sealed set. Quote names including spaces; take the path after the
first two-space delimiter in each checksum line. Do not use the original or
only archive as a writable target. Keep the source immutable during this
procedure; do not reuse an incomplete output or follow links. The operator is
responsible for OS-level storage separation in this manual path.

From the new copy's root:

```sh
sha256sum --check --strict /safe/export/complete.sha256
python RESTORE.py . --scratch /safe/existing-scratch
python RESTORE.py . --scratch /safe/existing-scratch --to /safe/new-recovery-folder
```

Use the original helper's own `--help` for legacy interfaces. Independently
compare recovered paths, bytes and required metadata. The manual copy is not a
registered or hardware-qualified replica until an appropriate additional
review/readback records that fact. An interruption leaves unqualified output;
do not label it verified, replace existing objects or reclaim staging.
