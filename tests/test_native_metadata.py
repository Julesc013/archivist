"""Native-stream format regressions; synthetic fixtures do not qualify native APIs."""

import copy
import gzip
import hashlib
import unittest

from test_core import Fixture
import test_recovery_v2
from archivist import recovery
from archivist.util import atomic_json, canonical, hash_file, json_read


class NativeMetadataFormatTests(Fixture):
    bundle = test_recovery_v2.RecoveryV2Tests.bundle
    tar_bytes = test_recovery_v2.RecoveryV2Tests.tar_bytes
    reseal = test_recovery_v2.RecoveryV2Tests.reseal

    def native_bundle(self, profile=recovery.WINDOWS_PROFILE, bodies=None, name="fixture"):
        root = self.bundle(name)
        bodies = [("details", b"metadata"), ("empty", b"")] if bodies is None else bodies
        if profile == recovery.APPLE_PROFILE:
            bodies = [("com.apple.ResourceFork", b"resources")] if bodies else []
        value = {
            "profile": profile,
            "basis": "build-observed",
            "attributes": {"com.apple.FinderInfo": "AAE="}
            if profile == recovery.APPLE_PROFILE
            else {},
            "excluded": ["com.apple.quarantine"] if profile == recovery.APPLE_PROFILE else [],
            "streams": [],
        }
        data = bytearray()
        for stream_name, body in sorted(bodies):
            value["streams"].append(
                {
                    "kind": "resource-fork"
                    if profile == recovery.APPLE_PROFILE
                    else "alternate-data",
                    "name": stream_name,
                    "offset": len(data),
                    "size": len(body),
                    "sha256": hashlib.sha256(body).hexdigest(),
                }
            )
            data.extend(body)
        row = next(recovery.manifest_rows(root / "members.jsonl.gz"))
        row["native_metadata"] = value
        (root / "native-streams.bin").write_bytes(data)
        receipt = json_read(root / "receipt.json")
        receipt.update(
            format="AP20Package/2",
            preservation=profile,
            required_features=[profile, recovery.NATIVE_FEATURE],
            native_streams={
                "path": "native-streams.bin",
                "bytes": len(data),
                "sha256": hash_file(root / "native-streams.bin"),
                "role": "native-streams",
            },
        )
        self.write_row(root, row, receipt)
        index = json_read(root / "ARCHIVE.json")
        index.update(
            format="AP20Archive/2",
            preservation=profile,
            required_features=[profile, recovery.NATIVE_FEATURE],
            helper_capabilities=[recovery.NATIVE_FEATURE],
        )
        atomic_json(root / "ARCHIVE.json", index)
        self.reseal(root)
        return root

    def write_row(self, root, row, receipt=None):
        with gzip.open(root / "members.jsonl.gz", "wb") as stream:
            stream.write(canonical(row) + b"\n")
        receipt = receipt or json_read(root / "receipt.json")
        receipt["manifest_sha256"] = hash_file(root / "members.jsonl.gz")
        receipt["manifest_bytes"] = (root / "members.jsonl.gz").stat().st_size
        atomic_json(root / "receipt.json", receipt)
        self.reseal(root)

    def test_native_profiles_verify_without_native_host_or_installed_adapter(self):
        for profile in recovery.NATIVE_PROFILES:
            with self.subTest(profile=profile):
                root = self.native_bundle(profile, name=profile)
                result = recovery.run(root)
                native = result["results"][0]["native_metadata"]
                self.assertEqual(native["state"], "VERIFIED")
                self.assertGreater(native["streams"], 0)
                objects = recovery.package_objects(json_read(root / "receipt.json"))
                self.assertEqual(objects[2]["role"], "native-streams")
                self.assertEqual(objects[2]["path"], "native-streams.bin")

    def test_zero_length_native_object_and_no_streams_verify(self):
        root = self.native_bundle(bodies=[])
        self.assertEqual(recovery.run(root)["results"][0]["native_metadata"]["streams"], 0)

    def test_large_stream_uses_multiple_bounded_reads_and_cancellation(self):
        root = self.native_bundle(bodies=[("large", b"Z" * (3 * recovery.CHUNK + 123))])
        seen = []

        def progress(phase, done, total, path):
            if phase == "Read native streams":
                seen.append(done)
                if done >= recovery.CHUNK:
                    raise RuntimeError("cancel native read")

        with self.assertRaisesRegex(RuntimeError, "cancel native read"):
            recovery.run(root, progress=progress)
        self.assertEqual(seen[:2], [0, recovery.CHUNK])
        self.assertEqual(
            recovery.run(root)["results"][0]["native_metadata"]["stream_bytes"],
            3 * recovery.CHUNK + 123,
        )

    def test_unknown_profile_and_omitted_required_feature_refused(self):
        for change in ("profile", "feature", "helper"):
            root = self.native_bundle(name=change)
            index = json_read(root / "ARCHIVE.json")
            if change == "profile":
                index["preservation"] = "future-native-v99"
            elif change == "feature":
                index["required_features"].remove(recovery.NATIVE_FEATURE)
            else:
                index["helper_capabilities"] = []
            atomic_json(root / "ARCHIVE.json", index)
            self.reseal(root)
            with self.subTest(change=change), self.assertRaises(recovery.RecoveryError):
                recovery.run(root)

    def test_native_object_must_be_named_in_same_package_and_have_exact_fields(self):
        for mutation in (
            {"path": "other.bin"},
            {"path": "../native-streams.bin"},
            {"role": "artifact"},
            {"unknown": 1},
        ):
            root = self.native_bundle(name="object-" + str(len(list(self.base.iterdir()))))
            receipt = json_read(root / "receipt.json")
            receipt["native_streams"].update(mutation)
            atomic_json(root / "receipt.json", receipt)
            self.reseal(root)
            with self.subTest(mutation=mutation), self.assertRaises(recovery.RecoveryError):
                recovery.run(root)

    def test_missing_native_object_is_not_optional_parity_loss(self):
        root = self.native_bundle()
        (root / "native-streams.bin").unlink()
        with self.assertRaises(recovery.RecoveryError):
            recovery.run(root)

    def test_native_object_digest_and_length_are_verified(self):
        for body in (b"changed!", b"short", b"metadataextra"):
            root = self.native_bundle(name="bytes-" + str(len(body)))
            (root / "native-streams.bin").write_bytes(body)
            with self.subTest(body=body), self.assertRaises(recovery.RecoveryError):
                recovery.run(root)

    def test_stream_digest_is_checked_even_when_object_is_correctly_sealed(self):
        root = self.native_bundle()
        row = next(recovery.manifest_rows(root / "members.jsonl.gz"))
        row["native_metadata"]["streams"][0]["sha256"] = "0" * 64
        self.write_row(root, row)
        with self.assertRaisesRegex(recovery.RecoveryError, "Native stream checksum mismatch"):
            recovery.run(root)

    def test_gap_overlap_and_unreferenced_tail_refused(self):
        for offset in (-1, 0, 9):
            root = self.native_bundle(name="offset-" + str(offset))
            row = next(recovery.manifest_rows(root / "members.jsonl.gz"))
            row["native_metadata"]["streams"][1]["offset"] = offset
            self.write_row(root, row)
            with self.subTest(offset=offset), self.assertRaises(recovery.RecoveryError):
                recovery.run(root)
        root = self.native_bundle(name="tail")
        row = next(recovery.manifest_rows(root / "members.jsonl.gz"))
        row["native_metadata"]["streams"] = []
        self.write_row(root, row)
        with self.assertRaisesRegex(recovery.RecoveryError, "coverage differs"):
            recovery.run(root)

    def test_native_names_cannot_be_paths_or_exact_duplicates(self):
        for name in ("../escape", "a\\b", "name:$DATA", "\0", "", "a" * 256):
            root = self.native_bundle(name="name-" + str(len(list(self.base.iterdir()))))
            row = next(recovery.manifest_rows(root / "members.jsonl.gz"))
            row["native_metadata"]["streams"][0]["name"] = name
            self.write_row(root, row)
            with self.subTest(name=name), self.assertRaises(recovery.RecoveryError):
                recovery.run(root)
        root = self.native_bundle(name="aliases")
        row = next(recovery.manifest_rows(root / "members.jsonl.gz"))
        row["native_metadata"]["streams"][1]["name"] = "details"
        self.write_row(root, row)
        with self.assertRaisesRegex(recovery.RecoveryError, "Duplicate native stream name"):
            recovery.run(root)

    def test_native_attributes_exclude_compression_security_and_unbounded_values(self):
        root = self.native_bundle(recovery.APPLE_PROFILE)
        original = next(recovery.manifest_rows(root / "members.jsonl.gz"))
        mutations = [
            {"com.apple.decmpfs": "AA=="},
            {"com.apple.system.Security": "AA=="},
            {"com.apple.FinderInfo": "a" * (4 * recovery.MAX_XATTR_BYTES)},
            {"com.apple.FinderInfo": "aA==\n"},
        ]
        for attributes in mutations:
            row = copy.deepcopy(original)
            row["native_metadata"]["attributes"] = attributes
            self.write_row(root, row)
            with self.subTest(attributes=list(attributes)), self.assertRaises(
                recovery.RecoveryError
            ):
                recovery.run(root)

    def test_legacy_profile_cannot_hide_native_metadata_or_object(self):
        root = self.bundle()
        row = next(recovery.manifest_rows(root / "members.jsonl.gz"))
        row["native_metadata"] = {}
        self.write_row(root, row)
        with self.assertRaisesRegex(recovery.RecoveryError, "Undeclared native metadata"):
            recovery.run(root)
        receipt = json_read(root / "receipt.json")
        receipt["native_streams"] = {}
        with self.assertRaisesRegex(recovery.RecoveryError, "Undeclared native stream object"):
            recovery.package_objects(receipt)

    def test_explicit_native_reference_limits(self):
        root = self.native_bundle()
        row = next(recovery.manifest_rows(root / "members.jsonl.gz"))
        descriptor = row["native_metadata"]["streams"][0]
        row["native_metadata"]["streams"] = [descriptor] * 65
        self.write_row(root, row)
        with self.assertRaisesRegex(recovery.RecoveryError, "Invalid native stream inventory"):
            recovery.run(root)


if __name__ == "__main__":
    unittest.main()
