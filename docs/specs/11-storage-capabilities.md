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
Linux mountinfo parsing is bounded and binds the actual driver/mount identity
to an opened directory's mount ID, including Btrfs's subvolume device mapping;
Windows volume APIs query the explicit path; macOS uses a guarded public statfs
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
