# 02 — Preservation profiles

Profile identifier: **logical-files-v1**.

**PRES-01.** Preserve included ordinary file bytes, source-namespaced relative
paths, empty directories, recorded modification times and ordinary permission
bits where the destination platform supports them. Restore applies modes only
with explicit `--permissions`; platform limitations remain visible.

Ordinary restore independently reopens and hashes its written files after all
payload writer handles close, before publishing the final directory. A temporary
disk-backed table binds each name to the written file identity, length and digest;
replacement, truncation, mutation or readback cancellation retains the partial.
File metadata follows byte readback through the retained handle, and restrictive
directory modes are applied last. `destination_readback` reports the separate
`DESTINATION_READBACK_VERIFIED` evidence; verification without restoration reports
`NOT_REQUESTED`. This is immediate logical output verification, not a claim about
controller power-loss behavior or future media degradation.

In 2.2, recovery observes actual post-application timestamps and requested
ordinary modes for files and directories. A successful file-byte restore may
report quantization/limited-mode differences in `metadata_application`, with
bounded examples, exact omitted counts and `metadata_loss: true`. This is
separate from `xattrs_discarded`. Requested chmod/utime failures still refuse
publication; required xattrs still require exact values unless explicitly
discarded. Nanosecond example values use decimal strings for exact browser display.

**PRES-02.** Treat links/reparse points, special files, unreadable entries,
unsupported attributes and nonportable/colliding names according to the scanner's
explicit issue/exclusion ledger. Never silently dereference a link, rename a
collision or replace one file with a normalized equivalent. Restore preflight
rejects unsafe traversal, absolute paths, file-as-parent conflicts and case/
Unicode collisions. Windows additionally rejects invalid and reserved names. Verified macOS system
alias normalization is a root-path compatibility rule, not permission to follow
links within a source or restore tree.

Restore review consumes observed component limits in bytes or UTF-16 code units;
an unknown encoding unit remains explicitly unchecked. Linux NTFS/HFS and generic
FUSE observations retain an unverified unit instead of treating native Unicode or
charset limits as UTF-8 byte counts. FAT-family targets use
their forbidden-name rules on every host. Observed POSIX total-path limits include
the terminating NUL; final output and planned private restore paths are checked.
Unknown Windows long-path capability is not replaced by an invented universal
260-character limit. Approved execution creates each
planned directory once before reading payloads and binds its native identity in
a disk-backed uniqueness table. This refuses native aliases beyond the portable
NFC/casefold rule without guessing the driver's Unicode comparison algorithm.
Collection continuation also refuses distinct member names resolving to one
file identity, even when their recorded bytes match. Before publication, checked
directory identities must remain unchanged. A published collection never
recreates a missing directory during read-only reconciliation.

**PRES-03.** This profile does not preserve ACLs, xattrs, NTFS ADS, EFS, link
relationships, sparse allocation, ownership semantics or complete filesystem
images. These are limits of the baseline profile, not all optional profiles.
The selected Apple resource-fork and Windows ADS profiles are specified in
[spec 18](18-native-metadata-streams.md); their native/portable/discard policies
remain explicit. Further metadata requires separately qualified profiles. A
successful scan does not establish properties its acquisition backend cannot observe.

**PRES-04.** A live scan/build is not a point-in-time snapshot. Build checks the
recorded source identity, size and modification time and hashes bytes actually
archived; recorded scan hashes strengthen change detection when present.
These checks do not establish cross-file application consistency or defeat every
same-size/mtime-restored change when no prior content hash exists.

**PRES-05.** A payload package is independently decodable. In the current format,
directory metadata may reside in separate directory-only packages. A complete
metadata-preserving recovery selection consists of chosen payload packages plus
the relevant source's directory-metadata packages. A complete archive set
contains both. Explicit package selection selects exactly the listed IDs;
manifest search proposes available metadata dependencies as additional selected
IDs and reports missing/unknown dependencies. Media allocation includes and
charges the complete metadata dependency closure on every assigned medium.
Physical metadata copies do not duplicate logical plan membership.

**PRES-06.** Whole-package recovery can extract additional files beyond a search
match. The interface MUST say so. Search verifies catalogue/manifest evidence,
not the encoded payloads, and MUST return `payload_verified: false`.

**PRES-07.** Content hashes verify consistency with supplied evidence, not
authenticity against coordinated replacement of catalogue, helper, receipts and
seals. Independently retain digests or introduce a separately specified signature
scheme when authenticity is required. No encryption is supplied by this profile.


## Optional user-attribute profile

Profile identifier: **posix-user-xattrs-v1**. It is a build option, not a silent
change to an existing plan or `logical-files-v1`.

**PRES-08.** Preserve at most 64 `user.*` attributes and 64 KiB of decoded values
per included file/directory. Names and canonical base64 manifest values are
validated. PAX `SCHILY.xattr.*` values contain the original bytes, not base64.
Unrepresentable names, excess limits or unreadable attributes fail the extended
build. Non-`user.*` names are an explicit excluded-attribute ledger.

**PRES-09.** Capture attributes from the same opened source used for the relevant
member, compare before/after observations, and label their basis `build-observed`.
This is per-member change detection, not a historical scan-time attribute image
or application-consistent snapshot. Ownership, ACLs, `security.*`, `trusted.*`,
ADS, EFS and allocation/link topology remain excluded.

**PRES-10.** Restoring the profile requires the destination's attribute APIs and
support. Apply and compare exact decoded `user.*` values; failures preserve the
partial output and do not publish the requested directory. Explicit
`--discard-xattrs` permits a bytes-only recovery with `metadata_loss: true`.
It MUST NOT be an implicit fallback. Ordinary mode bits still require the
separate `--permissions` option. The independent GNU TAR oracle exercises raw
binary PAX attribute interoperability on a capable native host.

## Optional recovery sidecars

**PRES-11.** PAR2 sidecars protect each encoded TAR payload and gzip member
manifest. The receipt binds each sidecar's path, role, length and SHA-256. Requested
redundancy is an integer percentage from 1 through 100; zero disables creation.
Actual PAR2 block rounding and index bytes count toward capacity. Creation and
tool verification complete before the package is published.

**PRES-12.** Valid intact payloads remain ordinarily decodable without PAR2.
Missing/corrupt sidecars are separately reported as degraded parity; a successful
payload restore MUST NOT call those sidecars verified. Copying a set that declares
sidecars requires their intact measured contents. The application does not
automatically repair or rewrite sealed archives. Repair instructions operate on
an explicitly chosen disposable copy, then run the ordinary independent reader
against the original receipt hashes before any recovered result is trusted.
