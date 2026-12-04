"""Producer/closure models plus explicitly scoped native-host API fixtures."""

from __future__ import annotations

import base64
import contextlib
import copy
import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from test_core import Fixture
from approval_helpers import external_change
from archivist import artifacts, capacity, planning, preservation, recovery
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem, hash_file, json_read


class NativeCaptureModel:
    """In-memory native provider model; it makes no native-filesystem claim."""

    def __init__(self, root, profile, streams=None):
        self.root = root.resolve()
        self.profile = profile
        self.streams = streams or {}
        self.attributes = {}
        self.excluded = []
        self.after_read = None
        self.reads = 0

    def snapshot(self, path, descriptor, profile):
        assert profile == self.profile
        self_path = Path(path).resolve().relative_to(self.root).as_posix()
        streams = self.streams.get(self_path, {})
        return {
            "profile": profile,
            "basis": "build-observed",
            "attributes": copy.deepcopy(self.attributes.get(self_path, {})),
            "excluded": list(self.excluded),
            "streams": [
                {
                    "kind": "resource-fork"
                    if profile == recovery.APPLE_PROFILE
                    else "alternate-data",
                    "name": name,
                    "size": len(data),
                }
                for name, data in sorted(streams.items())
            ],
        }

    @contextlib.contextmanager
    def source(self, path, descriptor, profile, owner):
        data = self.streams[Path(path).resolve().relative_to(self.root).as_posix()][
            descriptor["name"]
        ]
        model = self

        class ObservedStream(io.BytesIO):
            def read(self, amount=-1):
                model.reads += 1
                result = super().read(amount)
                if model.after_read:
                    model.after_read()
                return result

        with ObservedStream(data) as stream:
            yield stream

    def __enter__(self):
        self.stack = contextlib.ExitStack()
        self.stack.enter_context(mock.patch.object(recovery, "require_native_host"))
        self.stack.enter_context(mock.patch.object(recovery, "native_snapshot", self.snapshot))
        self.stack.enter_context(mock.patch.object(recovery, "native_source_stream", self.source))
        return self

    def __exit__(self, *args):
        return self.stack.__exit__(*args)


class NativeCaptureTests(Fixture):
    def test_native_capture_is_streamed_sealed_and_in_shared_closure(self):
        file = self.file("data.bin", b"ordinary" * 1000)
        (self.source / "folder").mkdir()
        profile = recovery.WINDOWS_PROFILE
        bodies = {
            "data.bin": {"details": b"S" * (2 * recovery.CHUNK + 7), "empty": b""},
            "folder": {"directory": b"folder-stream"},
        }
        with NativeCaptureModel(self.source, profile, bodies) as model:
            plan = self.plan(codec="gzip")
            with Store(self.workspace) as store:
                review = artifacts.preflight_build(
                    store, plan["id"], self.base / "build", Progress(), preservation=profile
                )
            self.assertEqual(model.reads, 0, "Preflight must not read native payloads")
            self.assertEqual(
                review["extended_metadata_review"]["native_stream_bytes"], 2 * recovery.CHUNK + 20
            )
            built = self.build(plan, preservation=profile)
        root = Path(built["path"])
        result = recovery.run(root)
        self.assertEqual(sum(row["native_metadata"]["streams"] for row in result["results"]), 3)
        self.assertGreaterEqual(model.reads, 4)
        index = json_read(root / "ARCHIVE.json")
        for reference in index["packages"]:
            receipt = json_read(root / reference["receipt"])
            native = next(
                item
                for item in recovery.package_objects(receipt)
                if item["role"] == "native-streams"
            )
            self.assertEqual(hash_file(root / native["path"]), native["sha256"])
            self.assertEqual(set(receipt["required_features"]), {profile, recovery.NATIVE_FEATURE})
        self.assertEqual(file.read_bytes(), b"ordinary" * 1000)

    def test_apple_selected_metadata_and_resource_body_remain_separate(self):
        self.file("data.bin")
        with NativeCaptureModel(
            self.source,
            recovery.APPLE_PROFILE,
            {"data.bin": {"com.apple.ResourceFork": b"resource" * 70000}},
        ) as model:
            model.attributes["data.bin"] = {
                "com.apple.FinderInfo": base64.b64encode(b"F" * 32).decode()
            }
            model.excluded = ["com.apple.quarantine"]
            built = self.build(preservation=recovery.APPLE_PROFILE)
        root = Path(built["path"])
        results = recovery.run(root)["results"]
        self.assertEqual(sum(item["native_metadata"]["stream_bytes"] for item in results), 560000)
        self.assertEqual(sum(item["native_metadata"]["attributes"] for item in results), 1)
        self.assertEqual(
            sum(item["native_metadata"]["excluded_other_attributes"] for item in results), 2
        )

    def test_native_stream_capacity_measured_and_prebuild_observations_are_not_zero(self):
        self.file("x", b"x")
        with NativeCaptureModel(
            self.source, recovery.WINDOWS_PROFILE, {"x": {"large": b"M" * 1000000}}
        ):
            plan = self.plan()
            with Store(self.workspace) as store:
                packages, measurement = planning.allocation_packages(
                    store, plan["id"], preservation=recovery.WINDOWS_PROFILE
                )
                self.assertEqual(
                    measurement["native_metadata_review"]["native_stream_bytes"], 1000000
                )
                self.assertEqual(
                    sum(item["footprint"]["native_stream_bytes"] for item in packages), 1000000
                )
            built = self.build(plan, preservation=recovery.WINDOWS_PROFILE)
        with Store(self.workspace) as store:
            packages, measurement = planning.allocation_packages(store, plan["id"], built["path"])
            self.assertEqual(measurement["basis"], "measured")
            self.assertEqual(
                sum(item["footprint"]["native_stream_bytes"] for item in packages), 1000000
            )
            root = Path(built["path"])
            index = json_read(root / "ARCHIVE.json")
            total = sum(
                (root / item["path"]).stat().st_size
                for ref in index["packages"]
                for item in recovery.package_objects(json_read(root / ref["receipt"]), ref)
            )
            self.assertEqual(sum(item["allocation_bytes"] for item in packages), total)
            self.assertEqual(max(item["largest_file_bytes"] for item in packages), 1000000)

    def test_native_length_change_invalidates_build_approval(self):
        self.file("x")
        with NativeCaptureModel(
            self.source, recovery.WINDOWS_PROFILE, {"x": {"details": b"old"}}
        ) as model:
            plan = self.plan()
            args = {
                "plan_id": plan["id"],
                "output": str(self.base / "out"),
                "preservation": recovery.WINDOWS_PROFILE,
            }
            before = self.app.call("preflight_build", args)
            model.streams["x"]["details"] = b"now longer"
            with self.assertRaises(Problem) as caught:
                self.app.call("build", {**args, "approval": before["approval"]})
            self.assertEqual(caught.exception.code, "APPROVAL")
            self.assertFalse((self.base / "out").exists())

    def test_native_metadata_change_during_copy_refuses_package_commit(self):
        file = self.file("x")
        with NativeCaptureModel(
            self.source, recovery.WINDOWS_PROFILE, {"x": {"details": b"payload"}}
        ) as model:
            # A real native write updates owner metadata. Model that boundary,
            # not the unsupported claim that an unchanged hostile stream is frozen.
            model.after_read = lambda: external_change(lambda: os.utime(file, ns=(1, 1)))
            with self.assertRaises(Problem) as caught:
                self.build(preservation=recovery.WINDOWS_PROFILE)
            self.assertEqual(caught.exception.code, "SOURCE_NATIVE_CHANGED")
        self.assertFalse((self.base / "build" / "ARCHIVE.json").exists())

    def test_native_short_write_and_source_short_read_are_explicit_failures(self):
        file = self.file("x")
        with NativeCaptureModel(
            self.source, recovery.WINDOWS_PROFILE, {"x": {"details": b"bytes"}}
        ) as model:
            with recovery.native_owner(file) as fd:
                before = preservation.native_begin(file, fd, recovery.WINDOWS_PROFILE)
                sink = mock.Mock()
                sink.tell.return_value = 0
                sink.write.return_value = 1
                with self.assertRaises(Problem) as caught:
                    preservation.native_finish(
                        file, fd, recovery.WINDOWS_PROFILE, before, sink, Progress()
                    )
                self.assertEqual(caught.exception.code, "NATIVE_SHORT_WRITE")
                model.streams["x"]["details"] = b"b"
                with self.assertRaises(Problem) as caught:
                    preservation.native_finish(
                        file, fd, recovery.WINDOWS_PROFILE, before, io.BytesIO(), Progress()
                    )
                self.assertEqual(caught.exception.code, "SOURCE_NATIVE_SHORT")

    def test_native_capture_cancel_retains_no_committed_incomplete_package(self):
        self.file("x")
        progress = Progress()
        with NativeCaptureModel(
            self.source, recovery.WINDOWS_PROFILE, {"x": {"details": b"A" * (2 * recovery.CHUNK)}}
        ) as model:
            plan = self.plan()
            with Store(self.workspace) as store:
                review = artifacts.preflight_build(
                    store,
                    plan["id"],
                    self.base / "out",
                    progress,
                    preservation=recovery.WINDOWS_PROFILE,
                )
                model.after_read = progress.cancelled.set
                with self.assertRaises(Problem) as caught:
                    artifacts.build(
                        store,
                        plan["id"],
                        self.base / "out",
                        progress,
                        review["approval"],
                        preservation=recovery.WINDOWS_PROFILE,
                    )
            self.assertEqual(caught.exception.code, "CANCELLED")
        self.assertFalse((self.base / "out" / "ARCHIVE.json").exists())

    def test_apple_native_capability_uses_libc_not_linux_only_python_xattrs(self):
        from types import SimpleNamespace
        import ctypes

        native = SimpleNamespace(flistxattr=object(), fgetxattr=object(), fsetxattr=object())
        with mock.patch.object(recovery.sys, "platform", "darwin"), mock.patch.object(
            recovery, "os", SimpleNamespace(name="posix")
        ), mock.patch.object(ctypes, "CDLL", return_value=native):
            recovery.require_native_host(recovery.APPLE_PROFILE, writing=True)

    def test_native_host_requirement_is_not_an_implicit_fallback(self):
        profile = recovery.WINDOWS_PROFILE if sys.platform != "win32" else recovery.APPLE_PROFILE
        with self.assertRaises(recovery.RecoveryError):
            preservation.check_profile(profile)
        self.assertEqual(preservation.check_profile(profile, require_capture=False), profile)

    def test_capacity_adds_stream_blob_without_mislabeling_parity(self):
        result = capacity.package_footprint(
            100, 20, 30, sidecar_bytes=5, largest_sidecar_bytes=5, native_stream_bytes=1000
        )
        self.assertEqual(result["package_bytes"], 1155)
        self.assertEqual(result["sidecar_bytes"], 5)
        self.assertEqual(result["native_stream_bytes"], 1000)


class NativeCaptureHostTests(Fixture):
    """Run actual APIs only on their named host; a skip is not qualification."""

    @staticmethod
    def apple_xattr(path, name, value=None):
        arguments = ["/usr/bin/xattr", "-px" if value is None else "-wx", name]
        if value is not None:
            arguments.append(value.hex())
        arguments.append(str(path))
        result = subprocess.run(arguments, check=True, capture_output=True, text=True, timeout=30)
        return bytes.fromhex(result.stdout) if value is None else None

    def restore_native_and_standalone(self, root, check_output):
        output = self.base / "native-restored"
        args = {"bundle": str(root), "output": str(output), "native_metadata": "native"}
        review = self.app.call("preflight_restore", args)
        result = self.app.call("restore", {**args, "approval": review["approval"]})
        self.assertTrue(result["native_metadata_applied"])
        check_output(output)
        output = self.base / "native-collection"
        args = {"bundles": [str(root)], "output": str(output), "native_metadata": "native"}
        review = self.app.call("preflight_collection_restore", args)
        result = self.app.call("collection_restore", {**args, "approval": review["approval"]})
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        check_output(output)
        self.source.rename(self.base / "offline-source")
        self.workspace.rename(self.base / "offline-workspace")
        output = self.base / "native-standalone"
        process = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                str(root / "RESTORE.py"),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                str(root),
                "--to",
                str(output),
                "--native-metadata",
                "native",
                "--permissions",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertTrue(json.loads(process.stdout)["native_metadata_applied"])
        check_output(output)

    @unittest.skipUnless(sys.platform == "darwin", "Requires actual macOS resource-fork APIs")
    def test_actual_apple_resource_fork_and_selected_attributes_are_captured(self):
        file = self.file("document", b"ordinary data")
        resource = b"resource block\0" * 90000
        with open(str(file) + "/..namedfork/rsrc", "wb") as stream:
            stream.write(resource)
        finder = b"TEXTttxt" + b"\0" * 24
        self.apple_xattr(file, "com.apple.FinderInfo", finder)
        self.apple_xattr(file.parent, "user.directory-test", b"directory metadata")
        built = self.build(preservation=recovery.APPLE_PROFILE)
        root = Path(built["path"])
        result = recovery.run(root)
        self.assertEqual(
            sum(row["native_metadata"]["stream_bytes"] for row in result["results"]), len(resource)
        )
        self.assertGreaterEqual(
            sum(row["native_metadata"]["attributes"] for row in result["results"]), 2
        )
        namespace = json_read(root / "ARCHIVE.json")["sources"][0]["namespace"]

        def check_output(output):
            file = output / namespace / "document"
            self.assertEqual(file.read_bytes(), b"ordinary data")
            with open(str(file) + "/..namedfork/rsrc", "rb") as stream:
                self.assertEqual(stream.read(), resource)
            self.assertEqual(self.apple_xattr(file, "com.apple.FinderInfo"), finder)
            self.assertEqual(
                self.apple_xattr(output / namespace, "user.directory-test"), b"directory metadata"
            )

        self.restore_native_and_standalone(root, check_output)

    @unittest.skipUnless(sys.platform == "win32", "Requires actual Windows ADS APIs")
    def test_actual_windows_file_and_directory_ads_are_captured(self):
        file = self.file("document", b"ordinary data")
        directory = self.source / "folder"
        directory.mkdir()
        values = [
            (file, "details", b"stream data\0" * 90000),
            (file, "empty", b""),
            (file, "$DATA", b"literal name"),
            (file, "line\nname", b"control character in ADS name"),
            (directory, "directory", b"directory stream"),
        ]
        for owner, name, data in values:
            Path(str(owner) + ":" + name + ":$DATA").write_bytes(data)
        built = self.build(preservation=recovery.WINDOWS_PROFILE)
        root = Path(built["path"])
        result = recovery.run(root)
        self.assertEqual(
            sum(row["native_metadata"]["streams"] for row in result["results"]), len(values)
        )
        self.assertEqual(
            sum(row["native_metadata"]["stream_bytes"] for row in result["results"]),
            sum(len(value[2]) for value in values),
        )
        namespace = json_read(root / "ARCHIVE.json")["sources"][0]["namespace"]

        def check_output(output):
            self.assertEqual((output / namespace / "document").read_bytes(), b"ordinary data")
            for owner, name, data in values:
                target = output / namespace / owner.relative_to(self.source)
                self.assertEqual(Path(str(target) + ":" + name + ":$DATA").read_bytes(), data)

        self.restore_native_and_standalone(root, check_output)


if __name__ == "__main__":
    unittest.main()
