"""Reader-first checks for explicit ordinary TAR payload header profiles."""

import io
import tarfile
import unittest

from archivist import recovery


class HeaderProfiles(unittest.TestCase):
    def test_independent_reader_rejects_substitution_and_extensions(self):
        for dialect, writer, name in (
            ("gnu", tarfile.GNU_FORMAT, "g/" + "q" * 150),
            ("ustar", tarfile.USTAR_FORMAT, "u" * 85 + "/" + "z" * 40),
            ("pax", tarfile.PAX_FORMAT, "p" * 180),
        ):
            info = tarfile.TarInfo(name)
            info.mtime = 100
            header = info.tobuf(format=writer, encoding="utf-8") + bytes(1024)
            for kind, reader in (
                ("ustar", recovery.UstarPayloadInfo),
                ("gnu", recovery.GnuPayloadInfo),
            ):

                def parse():
                    with tarfile.open(fileobj=io.BytesIO(header), mode="r|", tarinfo=reader) as tar:
                        self.assertEqual(tar.next().name, name)

                if kind != dialect:
                    with self.assertRaises(recovery.RecoveryError):
                        parse()
                else:
                    parse()

    def test_legacy_seconds_are_never_used_to_relax_pax_equality(self):
        entry = tarfile.TarInfo("f")
        entry.mtime = -1
        row = {"name": "f", "kind": "file", "mtime_ns": -1, "mode": entry.mode}
        recovery.validate_member_metadata(entry, row, tar_format="gnu")
        with self.assertRaises(recovery.RecoveryError):
            recovery.validate_member_metadata(entry, row)
        entry.mtime = 0
        with self.assertRaises(recovery.RecoveryError):
            recovery.validate_member_metadata(entry, row, tar_format="gnu")

    def test_legacy_feature_must_be_declared_and_understood(self):
        feature = recovery.TAR_HEADER_FEATURE
        base = dict(
            format="AP20Archive/2",
            tar_format="gnu",
            required_features=[feature],
            helper_capabilities=[feature],
        )
        recovery.format_features(base, "Archive")
        for patch in (
            {"required_features": []},
            {"helper_capabilities": []},
            {"tar_format": "v7"},
            {"preservation": recovery.XATTR_PROFILE},
        ):
            with self.assertRaises(recovery.RecoveryError):
                recovery.format_features({**base, **patch}, "Archive")
