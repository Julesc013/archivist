"""Protected-source volume policy; native observations are explicitly modeled.

All writes use owned temporary regular files. These models test enforcement and
failure ordering, not physical disks or native topology qualification.
"""

import os
import sys
from pathlib import Path
import tempfile
import threading
import unittest
import struct
import uuid
from unittest import mock

from archivist import resources, source_media, source_media_native, workspace_access, write_access
from archivist.util import Problem, canonical, root_identity


class SourceMediaPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="archivist-source-media-")
        self.root = Path(self.temporary.name).resolve()
        self.control = self.root / "control-disk" / "workspace"
        self.control.parent.mkdir()
        self.source_disk = self.root / "source-disk"
        self.source_disk.mkdir()
        self.source = self.source_disk / "original"
        self.source.mkdir()
        self.original = self.source / "original.bin"
        self.original.write_bytes(b"archive original must remain unchanged")
        self.output = self.root / "output-disk"
        self.output.mkdir()
        self.native = mock.patch.object(source_media_native, "observe", side_effect=self.observe)
        self.native.start()

    def tearDown(self):
        self.native.stop()
        workspace_access.revoke(self.control)
        self.temporary.cleanup()

    def observe(self, path, *, device=False):
        path = Path(path)
        current = path
        while not current.exists():
            current = current.parent
        domain = (
            "source"
            if path == self.source_disk or self.source_disk in path.parents
            else "control"
            if self.control.parent == path or self.control.parent in path.parents
            else "output"
        )
        return {
            "platform": "model-host",
            "volume": domain,
            "backing": ["model-disk:" + domain],
            "pool": None,
            "driver": "model-native",
            "kind": "tape" if device else "filesystem",
            "node": root_identity(current),
        }

    def approve_control(self, roots=None):
        review = workspace_access.review(self.control, protected_sources=roots)
        workspace_access.approve(self.control, review["approval"], protected_sources=roots)
        with workspace_access.scope(self.control):
            self.control.mkdir()
        workspace_access.rebind_created(self.control)
        return workspace_access.authority(self.control)

    def targets(self, path, role="destination", **options):
        return write_access.review_targets(
            [{"path": str(path), "role": role, **options}],
            source_media_policy=source_media.binding(self.control),
        )

    def assert_code(self, code, action, *, msg=None):
        with self.assertRaises(Problem, msg=msg) as caught:
            action()
        self.assertEqual(caught.exception.code, code, msg=msg)
        self.assertEqual(self.original.read_bytes(), b"archive original must remain unchanged")

    def test_workspace_review_declares_media_without_creating_control_files(self):
        review = workspace_access.review(self.control, protected_sources=[str(self.source)])
        self.assertFalse(self.control.exists())
        self.assertEqual(review["source_protection"]["assignments"][0]["root"], str(self.source))
        self.assertFalse(review["source_protection"]["os_read_only_changed"])
        self.assertEqual(list(self.source.iterdir()), [self.original])

    def test_same_source_volume_control_refuses_before_creation(self):
        self.assert_code(
            "SOURCE_MEDIA_PROTECTED",
            lambda: workspace_access.review(
                self.source_disk / "workspace", protected_sources=[str(self.source)]
            ),
        )
        self.assertFalse((self.source_disk / "workspace").exists())

    def test_initial_approval_persists_policy_and_permanent_marker(self):
        control = self.approve_control([str(self.source)])
        policy = source_media.read(self.control)
        self.assertEqual(policy["revision"], 1)
        self.assertEqual(policy, control["source_media_policy"]["policy"])
        self.assertEqual(
            (self.control / source_media.MARKER).read_bytes(), source_media.MARKER_BYTES
        )
        self.assertFalse(control["source_media_policy"]["pending_initial"])
        with workspace_access.scope(self.control):
            (self.control / "control-evidence").write_bytes(b"approved")

    def test_empty_legacy_designation_is_explicit_and_does_not_create_sidecars(self):
        self.approve_control()
        self.assertEqual(source_media.read(self.control), source_media.empty())
        self.assertEqual(list(self.control.iterdir()), [])

    def test_every_write_role_refuses_a_sibling_on_the_source_volume(self):
        self.approve_control([str(self.source)])
        for role in write_access.WRITE_ROLES:
            with self.subTest(role=role):
                self.assert_code(
                    "SOURCE_MEDIA_PROTECTED",
                    lambda: self.targets(self.source_disk / (role + "-output"), role),
                    msg="[oracle:protected-source-volume]",
                )
        self.assert_code(
            "WRITE_ACCESS_REQUIRED",
            lambda: self.targets(self.source_disk / "future", "future-write-role"),
        )
        self.assertEqual(list(self.source_disk.iterdir()), [self.source])

    def test_distinct_volume_on_shared_backing_or_pool_refuses(self):
        self.approve_control([str(self.source)])
        original = self.observe
        for shared in ("backing", "pool"):

            def observe(path, *, device=False):
                value = original(path, device=device)
                if shared == "backing" and Path(path) == self.output:
                    value["backing"] = ["model-disk:source"]
                if shared == "pool":
                    value["pool"] = "shared-pool"
                return value

            if shared == "pool":
                policy = source_media.read(self.control)
                policy["assignments"][0]["identity"]["pool"] = "shared-pool"
                with mock.patch.object(source_media_native, "observe", side_effect=observe):
                    self.assert_code(
                        "SOURCE_MEDIA_PROTECTED",
                        lambda: source_media.require_targets(
                            [{"path": str(self.output), "role": "restore"}], policy
                        ),
                    )
            else:
                with mock.patch.object(source_media_native, "observe", side_effect=observe):
                    self.assert_code("SOURCE_MEDIA_PROTECTED", lambda: self.targets(self.output))

    def test_distinct_observed_media_can_write_only_approved_target(self):
        control = self.approve_control([str(self.source)])
        access = self.targets(self.output)
        with write_access.authorized_scope(access, access["approval"], control=control):
            (self.output / "copy").write_bytes(b"allowed on separate observed media")
            self.assert_code(
                "WRITE_ACCESS_REQUIRED",
                lambda: (self.source_disk / "outside-source-subtree").write_bytes(b"forbidden"),
            )
        self.assertEqual(self.original.read_bytes(), b"archive original must remain unchanged")

    def test_missing_or_changed_source_refuses_without_downgrade(self):
        self.approve_control([str(self.source)])
        original = self.observe

        def changed(path, *, device=False):
            result = original(path, device=device)
            if Path(path) == self.source:
                result["volume"] = "replacement"
            return result

        with mock.patch.object(source_media_native, "observe", side_effect=changed):
            self.assert_code("SOURCE_MEDIA_CHANGED", lambda: self.targets(self.output))
        moved = self.source_disk / "temporarily-detached"
        self.source.rename(moved)
        try:
            with self.assertRaises(Problem):
                self.targets(self.output)
            self.assertEqual(
                source_media.read(self.control)["assignments"][0]["root"], str(self.source)
            )
        finally:
            moved.rename(self.source)

    def test_disconnected_protected_source_blocks_sealed_stage_copy(self):
        from approval_helpers import approved_call
        from archivist.application import Application

        roots = [str(self.source)]
        review = Application.review_workspace(self.control, protected_sources=roots)
        app = Application(
            self.control, workspace_approval=review["approval"], protected_sources=roots
        )
        scan = approved_call(app, "scan", {"root": str(self.source), "backend": "filesystem"})
        plan = approved_call(
            app, "plan", {"snapshots": [scan["snapshot_id"]], "policy": {"codec": "none"}}
        )
        stage = approved_call(
            app, "build", {"plan_id": plan["id"], "output": str(self.output / "stage")}
        )
        self.assertEqual(stage["state"], "COMPLETE")
        target = self.output / "replica"
        target.mkdir()
        dest = approved_call(
            app, "destination", {"path": str(target), "kind": "disk", "label": "Replica"}
        )
        args = {"bundle": stage["path"], "destination": dest["id"]}
        before = app.call("preflight_copy", args)
        saved = {p.name: p.read_bytes() for p in target.iterdir() if p.is_file()}
        offline = self.source_disk / "offline"
        self.source.rename(offline)
        try:
            with self.assertRaises(Problem) as refused:
                app.call("preflight_copy", args)
            self.assertEqual(refused.exception.code, "SOURCE_MEDIA_UNKNOWN")
            with self.assertRaises(Problem) as stale:
                app.call("copy", {**args, "approval": before["approval"]})
            self.assertEqual(stale.exception.code, "SOURCE_MEDIA_UNKNOWN")
            self.assertFalse(self.source.exists())
            self.assertFalse(Path(before["target"]).exists())
            self.assertEqual({p.name: p.read_bytes() for p in target.iterdir()}, saved)
            self.assertEqual(source_media.read(self.control)["assignments"][0]["root"], roots[0])
        finally:
            offline.rename(self.source)
        self.assertEqual(approved_call(app, "copy", args)["state"], "COPY_READBACK")
        self.assertEqual(self.original.read_bytes(), b"archive original must remain unchanged")

    def test_deleting_policy_after_designation_refuses_next_startup(self):
        self.approve_control([str(self.source)])
        (self.control / source_media.FILENAME).unlink()
        self.assert_code("SOURCE_MEDIA_POLICY", lambda: workspace_access.review(self.control))
        self.assertTrue((self.control / source_media.MARKER).exists())

    def test_marker_before_policy_failure_never_restores_empty_default(self):
        self.approve_control()
        review = source_media.review_update(self.control, [str(self.source)], 0)
        with workspace_access.scope(self.control), mock.patch.object(
            source_media, "atomic_json", side_effect=OSError("injected policy publication failure")
        ):
            with self.assertRaisesRegex(OSError, "injected policy publication failure"):
                source_media.update(self.control, [str(self.source)], 0, review["approval"])
        self.assertTrue((self.control / source_media.MARKER).exists())
        self.assert_code("SOURCE_MEDIA_POLICY", lambda: source_media.read(self.control))

    def test_explicit_change_invalidates_old_review_and_cannot_reuse_old_revision(self):
        self.approve_control([str(self.source)])
        old = self.targets(self.output)
        review = source_media.review_update(self.control, [], 1)
        with workspace_access.scope(self.control):
            source_media.update(self.control, [], 1, review["approval"])
        self.assertEqual(source_media.read(self.control)["revision"], 2)
        self.assert_code(
            "SOURCE_MEDIA_CHANGED",
            lambda: write_access.authorized_scope(old, old["approval"]).__enter__(),
        )
        self.assert_code(
            "SOURCE_MEDIA_STALE", lambda: source_media.review_update(self.control, [], 1)
        )
        with workspace_access.scope(self.control):
            (self.control / "current").write_bytes(b"yes")
        self.assertTrue((self.control / source_media.MARKER).exists())

    def test_opening_flags_never_replace_existing_designation(self):
        self.approve_control([str(self.source)])
        self.assert_code(
            "SOURCE_MEDIA_STALE",
            lambda: workspace_access.review(self.control, protected_sources=[]),
        )
        self.assertEqual(source_media.read(self.control)["revision"], 1)

    def test_concurrent_policy_replacement_blocks_active_and_nested_writes(self):
        control = self.approve_control([str(self.source)])
        access = self.targets(self.output)

        def replace():
            path = self.control / source_media.FILENAME
            temporary = path.with_suffix(".replacement")
            temporary.write_bytes(path.read_bytes())
            os.replace(temporary, path)

        with write_access.authorized_scope(access, access["approval"], control=control):
            actor = threading.Thread(target=replace)
            actor.start()
            actor.join()
            self.assert_code(
                "SOURCE_MEDIA_CHANGED", lambda: (self.output / "no").write_bytes(b"no")
            )
            empty = write_access.review_targets([])
            with write_access.authorized_scope(empty, empty["approval"], control=control):
                self.assert_code(
                    "SOURCE_MEDIA_CHANGED", lambda: (self.control / "also-no").write_bytes(b"no")
                )
        self.assertFalse((self.output / "no").exists())

    def test_full_workspace_transfer_refuses_instead_of_dropping_policy(self):
        self.approve_control([str(self.source)])
        self.assert_code(
            "SOURCE_MEDIA_TRANSFER", lambda: source_media.require_transfer_supported(self.control)
        )

    def test_last_backing_conflict_wins_even_if_volume_and_pool_names_are_reused(self):
        policy = source_media.empty()
        assignments = policy["assignments"]
        for i in range(640):
            identity = dict(
                self.observe(self.source),
                volume=f"source-{i}",
                pool="output",
                backing=[f"disk-{i}"],
            )
            assignments.append({"root": str(self.source / str(i)), "identity": identity})
        target = {"path": str(self.output), "role": "stage"}
        # A pool called "output" is distinct from a volume called "output".
        source_media.require_targets([target], policy, recheck_sources=False)
        assignments[-1]["identity"]["backing"].append("model-disk:output")
        with self.assertRaises(Problem) as refused:
            source_media.require_targets([target], policy, recheck_sources=False)
        self.assertEqual(refused.exception.code, "SOURCE_MEDIA_PROTECTED")
        self.assertEqual(refused.exception.detail["source"], assignments[-1]["root"])
        assignments[2]["identity"]["volume"] = "output"
        with self.assertRaises(Problem) as refused:
            source_media.require_targets([target], policy, recheck_sources=False)
        self.assertEqual(refused.exception.detail["source"], assignments[2]["root"])

    def test_large_policy_reopens_only_with_room_for_every_assignment(self):
        self.approve_control([str(self.source)])
        policy = source_media.read(self.control)
        identity = policy["assignments"][0]["identity"]
        policy["assignments"] = [
            {"root": str(self.source / ("é" * 80 + str(i))), "identity": identity}
            for i in range(640)
        ]
        raw = canonical(policy) + b"\n"
        self.assertGreater(len(raw), 256 * 1024)
        path = self.control / source_media.FILENAME
        path.write_bytes(raw)
        with mock.patch.object(resources, "window") as window:
            window.return_value.queue = len(raw)
            self.assertEqual(source_media.read(self.control), policy)
            window.return_value.queue -= 1
            with mock.patch.object(source_media.json, "loads", side_effect=AssertionError):
                self.assert_code("SOURCE_MEDIA_MEMORY", lambda: source_media.read(self.control))
                self.assert_code("SOURCE_MEDIA_MEMORY", lambda: source_media.validate(policy))
            self.assertEqual(path.read_bytes(), raw)
            self.assertTrue((self.control / source_media.MARKER).exists())
            window.return_value.queue += 1
            self.assertEqual(source_media.read(self.control), policy)
            self.assert_code(
                "SOURCE_MEDIA_PROTECTED",
                lambda: source_media.require_targets(
                    [{"path": str(self.source), "role": "staging"}],
                    policy,
                    recheck_sources=False,
                ),
            )

    def test_short_policy_budget_refuses_before_the_first_marker(self):
        self.control.mkdir()
        policy = source_media.empty()
        with mock.patch.object(resources, "window") as window:
            window.return_value.queue = len(canonical(policy))
            self.assert_code(
                "SOURCE_MEDIA_MEMORY",
                lambda: source_media._persist_control(self.control, policy),
            )
        self.assertEqual(list(self.control.iterdir()), [])

    def test_large_allowance_does_not_allocate_the_allowance_on_read(self):
        self.approve_control([str(self.source)])
        with mock.patch.object(resources, "window") as window:
            window.return_value.queue = 4 * 1024**5
            observed = source_media.read(self.control)
        self.assertEqual(observed["assignments"][0]["root"], str(self.source))

    def test_bounded_and_unambiguous_policy_parser(self):
        self.approve_control([str(self.source)])
        path = self.control / source_media.FILENAME
        saved = path.read_bytes()
        for malicious in (
            b'{"revision":1,"revision":2}',
            b"x" * (256 * 1024 + 1),
            b"[]",
            b"{bad",
        ):
            with self.subTest(size=len(malicious)):
                path.write_bytes(malicious)
                self.assert_code("SOURCE_MEDIA_POLICY", lambda: source_media.read(self.control))
        path.write_bytes(saved)

    def test_source_policy_cannot_be_published_from_external_grant(self):
        control = self.approve_control([str(self.source)])
        access = self.targets(self.output)
        with write_access.authorized_scope(access, access["approval"], control=control):
            self.assert_code(
                "WRITE_ACCESS_REQUIRED",
                lambda: write_access.source_policy_publication(self.control).__enter__(),
            )

    def test_nested_grant_cannot_discard_a_parent_protected_volume(self):
        control = self.approve_control([str(self.source)])
        unbound = write_access.review_targets(
            [{"path": str(self.source_disk / "unrelated-folder"), "role": "restore"}]
        )
        with write_access.authorized_scope(control, control["approval"]):
            self.assert_code(
                "SOURCE_MEDIA_PROTECTED",
                lambda: write_access.authorized_scope(unbound, unbound["approval"]).__enter__(),
                msg="[oracle:nested-source-policy]",
            )
        self.assertFalse((self.source_disk / "unrelated-folder").exists())

    def test_narrowed_scope_cannot_publish_policy_while_parent_has_media_authority(self):
        control = self.approve_control([str(self.source)])
        access = self.targets(self.output)
        with write_access.authorized_scope(access, access["approval"], control=control):
            with write_access.authorized_scope(control, control["approval"]):
                self.assert_code(
                    "WRITE_ACCESS_REQUIRED",
                    lambda: write_access.source_policy_publication(self.control).__enter__(),
                )
                self.assert_code(
                    "WRITE_ACCESS_REQUIRED",
                    lambda: write_access.refresh_source_policy_watch(self.control),
                )

    def test_policy_publication_preserves_primary_failure_when_watch_cleanup_fails(self):
        self.approve_control()
        review = source_media.review_update(self.control, [str(self.source)], 0)
        with workspace_access.scope(self.control):
            with mock.patch.object(
                source_media, "atomic_json", side_effect=OSError("primary write fault")
            ):
                with mock.patch.object(
                    write_access,
                    "refresh_source_policy_watch",
                    side_effect=RuntimeError("secondary watch fault"),
                ):
                    with self.assertRaisesRegex(OSError, "primary write fault") as caught:
                        source_media.update(self.control, [str(self.source)], 0, review["approval"])
        self.assertEqual(caught.exception.source_policy_watch_error, "secondary watch fault")


class SourceMediaNativeModels(unittest.TestCase):
    def test_darwin_apfs_stores_bind_observed_whole_disk_plist_identities(self):
        facts = {"source": "/dev/disk3s1", "driver": "apfs"}
        pool = {"physical_stores": ["disk0s2", "disk1s2"]}
        observations = {
            "/dev/disk3s1": {"DeviceIdentifier": "disk3s1", "WholeDisk": False},
            "/dev/disk0s2": {
                "DeviceIdentifier": "disk0s2",
                "WholeDisk": False,
                "ParentWholeDisk": "disk0",
            },
            "/dev/disk1s2": {
                "DeviceIdentifier": "disk1s2",
                "WholeDisk": False,
                "ParentWholeDisk": "disk1",
            },
            "/dev/disk0": {
                "DeviceIdentifier": "disk0",
                "WholeDisk": True,
                "VirtualOrPhysical": "Physical",
            },
            "/dev/disk1": {
                "DeviceIdentifier": "disk1",
                "WholeDisk": True,
                "VirtualOrPhysical": "Physical",
            },
        }
        with mock.patch.object(
            source_media_native, "_darwin_info", side_effect=observations.__getitem__
        ) as queried:
            self.assertEqual(
                source_media_native._darwin_backing(facts, pool),
                ["darwin-disk:disk0", "darwin-disk:disk1"],
            )
        self.assertEqual(
            queried.call_args_list,
            [
                mock.call(path)
                for path in (
                    "/dev/disk3s1",
                    "/dev/disk0s2",
                    "/dev/disk0",
                    "/dev/disk1s2",
                    "/dev/disk1",
                )
            ],
        )

    def test_darwin_whole_device_does_not_invent_another_parent(self):
        info = {"DeviceIdentifier": "disk8", "WholeDisk": True, "VirtualOrPhysical": "Physical"}
        with mock.patch.object(source_media_native, "_darwin_info", return_value=info) as queried:
            self.assertEqual(
                source_media_native._darwin_backing({"source": "/dev/disk8", "driver": "hfs"}, {}),
                ["darwin-disk:disk8"],
            )
        queried.assert_called_once_with("/dev/disk8")

    def test_darwin_missing_virtual_and_changed_backing_never_establish_separation(self):
        facts = {"source": "/dev/disk3s1", "driver": "apfs"}
        pool = {"physical_stores": ["disk0s2"]}
        for target, field, value, code in (
            ("disk3s1", "DeviceIdentifier", "disk4s1", "SOURCE_MEDIA_CHANGED"),
            ("disk0s2", "DeviceIdentifier", "disk1s2", "SOURCE_MEDIA_CHANGED"),
            ("disk0s2", "WholeDisk", None, "SOURCE_MEDIA_UNKNOWN"),
            ("disk0", "DeviceIdentifier", "disk1", "SOURCE_MEDIA_CHANGED"),
            ("disk0", "WholeDisk", None, "SOURCE_MEDIA_UNKNOWN"),
            ("disk0", "WholeDisk", False, "SOURCE_MEDIA_CHANGED"),
            ("disk0", "VirtualOrPhysical", "Virtual", "SOURCE_MEDIA_UNKNOWN"),
            ("disk0", "VirtualOrPhysical", "Unknown", "SOURCE_MEDIA_UNKNOWN"),
            ("disk0", "VirtualOrPhysical", None, "SOURCE_MEDIA_UNKNOWN"),
        ):
            observations = {
                "/dev/disk3s1": {"DeviceIdentifier": "disk3s1", "WholeDisk": False},
                "/dev/disk0s2": {
                    "DeviceIdentifier": "disk0s2",
                    "WholeDisk": False,
                    "ParentWholeDisk": "disk0",
                },
                "/dev/disk0": {
                    "DeviceIdentifier": "disk0",
                    "WholeDisk": True,
                    "VirtualOrPhysical": "Physical",
                },
            }
            observations["/dev/" + target][field] = value
            with self.subTest(target=target, field=field, value=value), mock.patch.object(
                source_media_native, "_darwin_info", side_effect=observations.__getitem__
            ):
                with self.assertRaises(Problem) as caught:
                    source_media_native._darwin_backing(facts, pool)
                self.assertEqual(caught.exception.code, code)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux sysfs path/link model")
    def test_linux_partition_and_mapper_resolve_common_disk_without_hba_keys(self):
        with tempfile.TemporaryDirectory(prefix="archivist-sysfs-model-") as temporary:
            root = Path(temporary)
            disk = root / "devices" / "same-hba" / "disk-a"
            disk.mkdir(parents=True)
            (disk / "device").mkdir()
            (disk / "dev").write_text("8:0\n")
            first, second = disk / "part1", disk / "part2"
            mapping = root / "dev" / "block"
            mapping.mkdir(parents=True)
            (mapping / "8:0").symlink_to(disk, target_is_directory=True)
            for number, path in (("8:1", first), ("8:2", second)):
                path.mkdir()
                (path / "partition").write_text("1\n")
                (path / "dev").write_text(number + "\n")
                (mapping / number).symlink_to(path, target_is_directory=True)
            self.assertEqual(
                source_media_native._linux_backing("8:1", sys_root=root), ["linux-block:8:0"]
            )
            self.assertEqual(
                source_media_native._linux_backing("8:2", sys_root=root), ["linux-block:8:0"]
            )
            other = root / "devices" / "same-hba" / "disk-b"
            other.mkdir()
            (other / "device").mkdir()
            (other / "dev").write_text("8:16\n")
            (mapping / "8:16").symlink_to(other, target_is_directory=True)
            self.assertEqual(
                source_media_native._linux_backing("8:16", sys_root=root), ["linux-block:8:16"]
            )
            (disk / "device" / "wwid").write_text("naa.same-scsi-lun\n")
            (other / "device" / "wwid").write_text("naa.same-scsi-lun\n")
            self.assertTrue(
                set(source_media_native._linux_backing("8:1", sys_root=root))
                & set(source_media_native._linux_backing("8:16", sys_root=root))
            )

    @unittest.skipUnless(os.name == "posix", "The Btrfs ioctl model uses POSIX fcntl")
    def test_btrfs_reads_exact_membership_and_refuses_missing_or_changed_devices(self):
        import fcntl

        with tempfile.TemporaryDirectory(prefix="archivist-btrfs-model-") as temporary:
            root = Path(temporary)
            identifier = uuid.UUID("01234567-89ab-cdef-0123-456789abcdef")
            devices = root / "fs" / "btrfs" / str(identifier) / "devices"
            devices.mkdir(parents=True)
            for name, number in (("disk-a", "8:1"), ("disk-b", "8:2")):
                member = devices / name
                member.mkdir()
                (member / "dev").write_text(number + "\n")
            flags = []
            real_open = os.open

            def opened(path, flag, *args, **kwargs):
                flags.append(flag)
                return real_open(path, flag, *args, **kwargs)

            def inspected(descriptor, request, target, mutate):
                self.assertEqual(request, source_media_native.BTRFS_IOC_FS_INFO)
                self.assertEqual(len(target), 1024)
                self.assertTrue(mutate)
                struct.pack_into("=QQ", target, 0, 2, 2)
                target[16:32] = identifier.bytes

            with mock.patch.object(fcntl, "ioctl", side_effect=inspected), mock.patch.object(
                source_media_native.snapshot_ioctl, "capabilities", return_value={"available": True}
            ):
                with mock.patch.object(
                    source_media_native,
                    "_linux_backing",
                    side_effect=lambda number, **_: ["block:" + number],
                ):
                    with mock.patch.object(source_media_native.os, "open", side_effect=opened):
                        volume, backing = source_media_native._btrfs_backing(root, sys_root=root)
                    self.assertEqual(volume, "btrfs:" + str(identifier))
                    self.assertEqual(backing, ["block:8:1", "block:8:2"])
                    self.assertTrue(all(flag & os.O_ACCMODE == os.O_RDONLY for flag in flags))
                    (devices / "disk-b" / "dev").unlink()
                    (devices / "disk-b").rmdir()
                    with self.assertRaises(Problem) as caught:
                        source_media_native._btrfs_backing(root, sys_root=root)
                    self.assertEqual(caught.exception.code, "SOURCE_MEDIA_UNKNOWN")

    def test_unknown_native_backing_never_becomes_an_independent_domain(self):
        for invalid in (None, "", "unknown", "../8:0", "8:0\nother"):
            with self.subTest(value=invalid), self.assertRaises(Problem):
                source_media_native._linux_backing(invalid)

    def test_windows_virtual_and_unknown_backing_never_becomes_independent(self):
        def descriptor(bus):
            data = bytearray(80)
            struct.pack_into("=II", data, 0, 40, len(data))
            struct.pack_into("=I", data, 12, 36)
            struct.pack_into("=I", data, 24, 45)
            struct.pack_into("=I", data, 28, bus)
            data[36:43] = b"VENDOR\0"
            data[45:52] = b"SERIAL\0"
            return bytes(data)

        parsed = source_media_native._windows_disk_descriptor(descriptor(10))
        self.assertEqual(parsed, {"bus": 10, "vendor": "VENDOR", "serial": "SERIAL"})
        for bus in (0, 14, 15, 16, 21, 127, 999):
            with self.subTest(bus=bus), self.assertRaises(Problem) as caught:
                source_media_native._windows_disk_descriptor(descriptor(bus))
            self.assertEqual(caught.exception.code, "SOURCE_MEDIA_UNKNOWN")
        for data in (b"", descriptor(10)[:39], descriptor(10)[:60], b"x" * 65537):
            with self.subTest(length=len(data)), self.assertRaises(Problem):
                source_media_native._windows_disk_descriptor(data)


class NativeSourceMediaObservation(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux sysfs topology")
    def test_virtual_ltfs_mount_without_block_backing_cannot_prove_separation(self):
        with tempfile.TemporaryDirectory(prefix="archivist-ltfs-model-") as temporary:
            root = Path(temporary).resolve()
            facts = {"driver": "fuse.ltfs", "network": False, "volume_id": "0:912"}
            backing = source_media_native._linux_backing

            def empty_sysfs(number):
                return backing(number, sys_root=root / "empty-sys")

            with mock.patch.object(
                source_media_native.recovery, "filesystem_facts", return_value=facts
            ), mock.patch.object(
                source_media_native.native_storage, "allocation_pool", return_value={}
            ), mock.patch.object(
                source_media_native, "_linux_backing", side_effect=empty_sysfs
            ) as probe:
                with self.assertRaises(Problem) as caught:
                    source_media_native.observe(root)
            probe.assert_called_once_with("0:912")
            self.assertEqual(caught.exception.code, "SOURCE_MEDIA_UNKNOWN")
            self.assertEqual(list(root.iterdir()), [])

    def test_native_observer_tool_failure_is_explicit_unknown_separation(self):
        with tempfile.TemporaryDirectory(prefix="archivist-native-media-") as temporary:
            root = Path(temporary).resolve()
            with mock.patch.object(
                source_media_native.native_storage,
                "allocation_pool",
                side_effect=Problem("TOOL_TIMEOUT", "injected native observation timeout"),
            ):
                with self.assertRaises(Problem) as caught:
                    source_media_native.observe(root)
            self.assertEqual(caught.exception.code, "SOURCE_MEDIA_UNKNOWN")
            self.assertEqual(caught.exception.detail["reason"]["code"], "TOOL_TIMEOUT")

    def test_native_same_volume_workspace_never_acquires_authority(self):
        with tempfile.TemporaryDirectory(prefix="archivist-native-media-") as temporary:
            root = Path(temporary).resolve()
            source = root / "source"
            source.mkdir()
            control = root / "must-not-exist"
            with self.assertRaises(Problem) as caught:
                workspace_access.review(control, protected_sources=[str(source)])
            self.assertIn(caught.exception.code, ("SOURCE_MEDIA_PROTECTED", "SOURCE_MEDIA_UNKNOWN"))
            self.assertFalse(control.exists())
            self.assertEqual(list(source.iterdir()), [])

    def test_native_backing_identity_of_owned_siblings_is_equal_when_observable(self):
        with tempfile.TemporaryDirectory(prefix="archivist-native-media-") as temporary:
            root = Path(temporary).resolve()
            first, second = root / "first", root / "second"
            first.mkdir()
            second.mkdir()
            try:
                left, right = (
                    source_media_native.observe(first),
                    source_media_native.observe(second),
                )
            except Problem as exc:
                if exc.code == "SOURCE_MEDIA_UNKNOWN":
                    self.skipTest("Required native backing is unavailable: " + str(exc))
                raise
            self.assertEqual(left["volume"], right["volume"])
            self.assertEqual(left["backing"], right["backing"])
            self.assertEqual(left["pool"], right["pool"])
            self.assertTrue(left["backing"])


if __name__ == "__main__":
    unittest.main()
