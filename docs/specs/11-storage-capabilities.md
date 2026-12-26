# 11 — Storage observations and safe workflow handoffs

Implemented in 2.2. Existing preservation and archive-format identifiers are
unchanged. These requirements qualify individual operations, not every medium
that an operating system happens to mount.

**STOR-01.** Read-only inspection MUST inspect the explicitly named directory or
its nearest existing ancestor. Report the observed path and scope, root identity,
actual driver/mount/volume evidence, read-only state, free/total bytes and known
file/name limits. Unknown facts MUST stay unknown. Do not infer filesystem from
path spelling or infer HDD/SSD/tape hardware from filesystem type. Do not create
a workspace, write probes or discover/query unrelated devices.

**STOR-02.** Native filesystem facts are shared with the standalone reader.
Linux binds the driver and mount identity to an opened directory's mount ID,
including Btrfs's subvolume device mapping. Recovery, snapshot planning and
LTFS detachment stream the same mount table without an aggregate size ceiling.
Keep one complete kernel row within 64 KiB to bound parsing memory. Empty,
truncated and malformed tables cannot establish absence. Separate fields on
ASCII spaces so Unicode whitespace remains part of the mounted path.
Windows volume APIs query the explicit path. macOS uses a guarded public statfs
ABI with a native-header oracle. Capability absence is reported, not invented.
A bare `fuseblk` name does not identify NTFS or its implementation.

**STOR-03.** Known individual-file limits constrain staging estimates, measured
copy objects and expanded restore members. Manual limits may tighten a known
constraint, never relax it. FAT-family detection uses an at-most 2^32−1-byte
ceiling; unknown limits do not mean unlimited storage. Software or hardware
compression forecasts MUST NOT authorize a predicted fit. No implicit member
splitting or codec change is permitted.

**STOR-04.** Build approval binds the existing staging ancestor and observed
filesystem identity. A legitimate new build may create intermediate directories;
its owned marker preserves the original approved anchor for subsequent checked
continuation. Recheck actual output identity before publication. All recorded
source roots remain protected even if offline or absent from this plan; only
selected source observations require current availability.

**STOR-05.** After approval and before expensive disk output, exercise a small
owned directory: exclusive file creation and refusal, content readback, flush,
exclusive directory publication and refusal of an existing empty destination.
Clean up only owned, identity-checked objects. Unexpected objects or changed
identity block cleanup and retain evidence. Preserve the original failure when
cleanup, interruption records or the operation journal also fail. Success
establishes observed API behavior, not crash/power-loss or hardware durability.

**STOR-06.** Read-only preflight MUST NOT run the write exercise. Mounted LTFS
MUST retain its separate explicitly negotiated commit protocol; ordinary disk
staging/restore and an incorrect disk destination MUST reject detected LTFS.
The application does not automatically format/mount media or bypass a missing
native operation with an unsafe replacing rename.

**STOR-07 (2.4).** Application initialization MUST inspect the workspace role
before creating initialization/writer locks. Store opening MUST repeat the known
role checks before creating directories or opening SQLite. Destination registration
MUST inspect its role before creating an ownership marker; disk-kind registration
on detected LTFS MUST refuse with the explicit adapter requirement. Read-only
source and archive-source roles remain permitted. Unknown native facts remain
unknown rather than becoming a blanket filesystem-brand refusal. These guards
do not replace identity checks, write exercises or physical qualification.

**STOR-08 (2.4).** A previously registered empty disk-kind destination on an
observed LTFS mount MAY receive an explicit reviewed recording-kind correction.
The original single-link marker MUST be the directory's only entry, and the
catalogue MUST contain no replica, artifact or staging references to that medium.
Bind current registration, marker, mount and proposed identity into the approval;
repeat identity/emptiness checks before committing the atomic catalogue and
attachment transition. Marker and archive bytes MUST remain unchanged. Populated,
referenced, changed or foreign media refuse; concurrent arrivals are retained.

**STOR-09 (2.4).** Capacity accounting MUST distinguish a mounted volume from
its shared allocation pool. On native macOS, bounded `diskutil` observations of
the explicitly selected APFS volume and its containing container identify the
pool and constrain available space by observed quota. The volume query MUST use
the device or mountpoint already resolved by native `statfs`, not an arbitrary
descendant directory that `diskutil info` cannot resolve. Native device identities
must agree. A mounted snapshot MAY associate with its containing volume only
through an observed unambiguous volume UUID, never a guessed device-name suffix.
Native ZFS mount source,
optional pool GUID and effective dataset `available` observations identify and
constrain shared capacity. Reservations MUST NOT be added as extra free space.
Unknown APFS/ZFS pool identity MUST refuse aggregate-capacity and independent-
replica accounting with `STORAGE_POOL_UNKNOWN`; an unknown family key must never
become independent of a simultaneously observed sibling pool. Read-only inspection
and ordinary single-path build/copy remain available under their current checks.
ZFS accounting uses the native mounted pool name consistently even when optional
GUID enrichment succeeds for only some datasets; that enrichment cannot split
one pool's budget into separate domains. Distinct observed pools remain separate.
Pool observations are allocation evidence, not proof of independent hardware.
Approval binds an observed pool identity, never volatile free-byte readings.
Ordinary workspace role checks MUST NOT launch these optional pool queries.
Parser models do not qualify a native filesystem; native fixture evidence is a
separate release gate.

**STOR-10 (2.4).** Darwin case sensitivity MUST come from the valid native
volume-capability bit, not the APFS/HFS family name. Native compiler-header and
owned filename-lookup tests check the ABI and observed behavior. A statvfs name
limit without an established encoding unit MUST remain explicitly unknown for
encoding comparisons; it MUST NOT reject a valid Unicode name by assuming a
byte count. The underlying APIs are documented in Apple's
[getattrlist manual](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man2/getattrlist.2.html)
and [public XNU header](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/sys/attr.h).

**FLOW-01.** A Continue build handoff validates recorded build ID, immutable
plan/fingerprint, marker and available sealed catalogue before returning the
stored path/profile/parity options. It does not claim payload verification or
require unrelated source disks online. Execution requires a new review and full
readback of reused packages. Source/package selection is explicit; pagination
must not drop selected packages or silently broaden the intended operation.

**FLOW-02.** A measured allocation-to-copy handoff carries the exact complete
package selection, source bundle and expected plan. The copy adapter rejects a
different plan even if the replacement archive is otherwise valid. Incomplete
or estimated allocations are review information, not executable measured copies.
Current destination identity, space, reserve, actual objects and file limits
remain authoritative at execution.

**FLOW-03.** Media profiles are nominal native capacities with source attribution.
LTO-7 uses 6,000,000,000,000 bytes before chosen reserve and physical filesystem
costs; no 2.5:1 hardware-compression gain is assumed. Profiles neither identify
hardware nor authorize writes. Explicit bounded content-header hints complement
actual compression samples; they never decode arbitrary nested files, validate
entire formats, mutate plans or claim guaranteed compression ratios.

**FLOW-04.** A moved or remounted staging set MAY be explicitly reconnected.
The read-only review MUST bind the known workspace build, immutable plan, owned
marker, current sealed catalogue/receipts and proposed root/parent identity.
Source roots and the workspace remain protected. A valid but stale partial copy
MUST NOT be mistaken for a later recorded build. Unknown or unsealed contents,
pending unrelated publication and contradictory identity MUST block adoption.
Review MUST disclose that full payload readback is still required.
If an interrupted record lacks a generation digest, review MUST disclose that
readback validates the selected set without establishing that it is the latest
historical partial copy. It MUST NOT promote incomplete coverage to COMPLETE.

Approved reconnect MUST read back every available package and required parity,
then revalidate identity before changing ownership records. The marker and
catalogue-path transition MUST have a durable, validated recovery journal;
ordinary build MUST refuse a pending reconnect. Retained candidate files MUST
be owned regular single-link objects whose identity and bytes are checked before
reuse. A failed/terminated transition remains retryable only from recognized
states, preserves the primary failure and never rewrites the sealed helper or
committed archive bytes. A reconnect invalidates earlier build approvals.
A pending journal remains bound to its observed root/mount identity. A second
changed-identity remount MUST refuse rather than silently rebase that journal;
retained sealed archive bytes remain independently readable.
