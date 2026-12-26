# LTFS lifecycle and retention evidence

Version 1; implemented for the explicit experimental Linux mounted adapter.

**LIFE-01.** `COPY_READBACK` and ordinary replica verification establish a mounted
logical readback. They MUST NOT imply index finalization, remount, physical reload
or controller/power-loss qualification. Operator notes MUST NOT supply missing
native observations.

**LIFE-02.** Reviewed `replica_finalize` MUST bind the registered medium marker,
sealed replica receipt/catalogue, actual LTFS volume UUID and mount instance.
It MUST read the complete selected archive and declared parity, then use the
supported LTFS index-sync protocol. The current adapter writes
`user.ltfs.sync` on the pinned native Linux mount root and observes a non-regressing
index generation. A read-only mount refuses. It does not unmount or eject.

The LTFS protocol is distinct from ordinary file flushing: see IBM's
[sync operation documentation](https://www.ibm.com/docs/en/storage-archive-sde/2.4.8?topic=tips-sync-operation)
and the upstream [virtual attribute implementation](https://github.com/LinearTapeFileSystem/ltfs/blob/master/src/libltfs/xattr.c).
The upstream Linux interface requires the `user.` namespace prefix. An adapter
that cannot observe the required attributes MUST refuse this evidence level.

**LIFE-03.** Finalization, observed detachment and post-remount readback MUST be
separate immutable operation events. Their current eligibility pointers MUST
commit atomically with successful operation completion. A sync that succeeded
without its completion receipt remains uncertain. A new finalization invalidates
older detachment/readback eligibility. Imported history MUST NOT import these
execution-authority pointers.
Lifecycle completion records retain a canonical SHA-256 of the complete readback
result and its scalar totals. Post-remount records retain exact selection count
and digest, with at most 100 displayed package IDs and an explicit omission flag.
These bounded receipts do not replace the sealed manifest or weaken full readback.

**LIFE-04.** A new boot, or a changed mount ID with a new filesystem instance,
can corroborate remount. A namespace change alone cannot. When a kernel reuses
the filesystem device number or mount ID, `replica_detached` MUST first observe that both
the old mount ID and every attachment of its filesystem device are absent in
the original namespace. This operation only records observations; it does not
perform an unmount. A later observed attachment in that namespace can reuse
both identifiers: their proven intervening absence is the transition evidence.
Queueing an observation pins the finalization operation and its receipt digest.
A later finalization requires a new request. A pause or cancellation during the
mount check must preserve the preceding lifecycle pointers.
Without that event, unchanged identifiers stay at `MOUNTED_READBACK`.

**LIFE-05.** `replica_verify --kind after_remount` MAY reach
`POST_REMOUNT_READBACK` only after the finalized UUID/index and mount-transition
evidence agree and every declared object is read back. The index generation
MUST NOT regress. Physical reload and hardware qualification remain separate.

**LIFE-06.** Staging retirement/reclamation using an LTFS copy MUST require its
current `POST_REMOUNT_READBACK` event as well as fresh complete readback and the
operator's minimum-copy policy. Read-only remounted copies are permitted as
evidence without rebinding them for writes. Distinct LTFS copies count by observed
volume UUID, never by a newly assigned FUSE device number. The same cartridge
mounted twice is not two retained copies. Retention repeats the current
receipt/catalogue/mount/index checks before publication/deletion boundaries.

## Operator sequence

1. Copy and review the immediate readback result.
2. Run `finalize-replica REPLICA_ID` and approve the displayed volume/index action.
3. Unmount through the supported LTFS/vendor procedure.
4. Run `replica-detached REPLICA_ID` while that filesystem is absent.
5. Remount the cartridge, preferably read-only for this check.
6. Run `verify-replica REPLICA_ID --kind after_remount`, supplying `--path` if
   its location changed, and review the observed evidence level.
7. Apply the separately reviewed staging-retention operation only when its
   selected copies satisfy the policy.

The native FUSE file-backend gate exercises this sequence. It cannot establish
physical cartridge, drive, HBA, enclosure or power-loss behavior.
