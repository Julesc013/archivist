"""Exercise an independently framed package catalogue before relying on its writer."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from test_core import Fixture
from archivist import recovery, recovery_commands
from archivist.util import hash_file, json_read


def framed(index):
    """The wire representation is also a single valid ordinary JSON object."""
    header = dict(index)
    header.pop("catalogue_layout")
    refs = header.pop("packages")
    return (
        b'{"catalogue_layout":"package-pages-v1",\n'
        + json.dumps(header).encode()[1:-1]
        + b',\n"packages":[\n'
        + b",\n".join(json.dumps(ref).encode() for ref in refs)
        + b"\n]}\n"
    )


def paged(index):
    return dict(
        index,
        format="AP20Archive/2",
        catalogue_layout="package-pages-v1",
        required_features=sorted(index.get("required_features", []) + ["package-pages-v1"]),
    )


class PagedReader(Fixture):
    def setUp(self):
        super().setUp()
        self.file("tiny", b"verified")
        self.root = Path(self.build()["path"])
        self.path = self.root / "ARCHIVE.json"
        self.index = paged(json_read(self.path))
        self.assertGreaterEqual(len(self.index["packages"]), 2)

    def replace_index(self, data):
        old = hash_file(self.path)
        self.path.write_bytes(data)
        seal = self.root / "SHA256SUMS"
        seal.write_bytes(seal.read_bytes().replace(old.encode(), hash_file(self.path).encode()))

    def test_isolated_reader_accepts_pages_and_existing_package_formats(self):
        data = framed(self.index)
        self.assertEqual(json.loads(data), self.index)
        self.replace_index(data)
        checked = recovery.validate_kit(self.root, self.index)
        self.assertEqual(checked["catalogue_sha256"], hashlib.sha256(data).hexdigest())
        refs = checked["index"]["packages"]
        self.assertIsInstance(refs, recovery.PackagePages)
        self.assertEqual(refs, self.index["packages"])
        self.assertEqual(refs[-1], self.index["packages"][-1])
        self.assertEqual(refs[:1], self.index["packages"][:1])
        output = self.base / "restore"
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "RESTORE.py",
                ".",
                "--scratch",
                str(self.standalone_scratch()),
                "--to",
                str(output),
                "--yes",
            ],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["state"], "RESTORED_VERIFIED")
        self.assertEqual(
            (output / self.index["sources"][0]["namespace"] / "tiny").read_bytes(), b"verified"
        )

    def test_rechecks_each_page_after_reopen_and_detects_cross_page_duplicates(self):
        raw = framed(self.index)
        self.replace_index(raw)
        with patch.object(recovery, "MAX_LINE", 160):
            refs = recovery.validate_kit(self.root)["index"]["packages"]
        self.assertGreater(len(refs.pages), 1)
        last = refs[-1]["package_id"].encode()
        self.path.write_bytes(
            raw[: raw.rindex(last)] + b"P900001" + raw[raw.rindex(last) + len(last) :]
        )
        self.assertEqual(refs[0], self.index["packages"][0])
        with self.assertRaisesRegex(recovery.RecoveryError, "page changed"):
            list(refs)
        self.index["packages"][-1] = self.index["packages"][0]
        self.replace_index(framed(self.index))
        with patch.object(recovery, "MAX_LINE", 160), self.assertRaisesRegex(
            recovery.RecoveryError, "Duplicate or unordered"
        ):
            recovery.validate_kit(self.root)

    def test_recovery_guidance_seeks_only_selected_catalogue_pages(self):
        self.replace_index(framed(self.index))
        with patch.object(recovery, "MAX_LINE", 160):
            index = recovery.validate_kit(self.root)["index"]
        refs = index["packages"]
        self.assertGreater(len(refs.pages), 1)
        requested = self.index["packages"][-1]["package_id"]
        with patch.object(refs, "_page", wraps=refs._page) as reads:
            result = recovery_commands.commands(index, packages=[requested])
            self.assertTrue(result["available"])
            self.assertIn(requested, result["restore_argv"])
            self.assertEqual(reads.call_count, 1)
        absent = recovery_commands.commands(index, packages=[requested, "P999999"])
        self.assertFalse(absent["available"])
        self.assertNotIn("restore_argv", absent)

    def test_selection_and_slices_read_each_needed_page_once(self):
        expected = self.index["packages"]
        self.replace_index(framed(self.index))
        with patch.object(recovery, "MAX_LINE", 160):
            checked = recovery.validate_kit(self.root)
        refs = checked["index"]["packages"]
        requested = expected[-1]["package_id"]
        with patch.object(recovery, "validate_kit", return_value=checked), patch.object(
            refs, "_page", wraps=refs._page
        ) as reads:
            selected = recovery.inspect(self.root, [requested])[2]
            self.assertEqual(selected, expected[-1:])
            self.assertEqual(reads.call_count, 1)
            self.assertEqual(reads.call_args.args[1], len(refs.pages) - 1)
            with self.assertRaisesRegex(recovery.RecoveryError, "Unknown requested"):
                recovery.inspect(self.root, [requested, "P999999"])
        refs = recovery.read_catalogue(self.path)[0]["packages"]
        with patch.object(refs, "_page", wraps=refs._page) as reads:
            self.assertEqual(refs[::-1], expected[::-1])
            self.assertEqual(reads.call_count, 1)
            self.assertEqual(refs[::2], expected[::2])

    def test_refuse_missing_capability_feature_and_inconsistent_framing(self):
        data = framed(self.index)
        for name, bad in (
            ("layout", json.dumps(self.index).encode()),
            ("reader", framed(dict(self.index, helper_capabilities=[]))),
            ("required", framed(dict(self.index, required_features=[]))),
            ("end", data[:-1]),
            ("trailing", data + b"\n"),
            ("duplicate", data.replace(b'"packages":[', b'"scope":"PARTIAL_PLAN",\n"packages":[')),
            ("wrong path", data.replace(b"/P000001/receipt.json", b"/P000002/receipt.json")),
        ):
            with self.subTest(name=name), self.assertRaises(recovery.RecoveryError):
                self.replace_index(bad)
                recovery.validate_kit(self.root)

    def test_page_scan_cancellation_closes_input_and_leaves_no_scratch(self):
        self.replace_index(framed(self.index))

        def stop(phase, *_):
            if phase == "Check catalogue pages":
                raise InterruptedError("cancel")

        with self.assertRaisesRegex(InterruptedError, "cancel"):
            recovery.validate_kit(self.root, progress=stop)
        self.path.rename(self.root / "moved")

    def test_checksum_lookup_order_and_completeness(self):
        seal = self.root / "SHA256SUMS"
        original = seal.read_bytes().splitlines(keepends=True)
        controls = [line for line in original if not line.endswith(b"/receipt.json\n")]
        receipts = [line for line in original if line not in controls]
        self.assertGreaterEqual(len(receipts), 2)
        # A valid inline archive continues to accept arbitrary checksum order.
        seal.write_bytes(b"".join(controls + receipts[::-1]))
        recovery.validate_kit(self.root)
        seal.write_bytes(b"".join(original))
        self.replace_index(framed(self.index))
        verified = recovery.validate_kit(self.root)["files"]
        for ref in self.index["packages"]:
            self.assertEqual(verified[ref["receipt"]], ref["receipt_sha256"])
        self.assertEqual(dict(verified.items()), dict(verified))
        self.assertNotIn("other/P000001/receipt.json", verified)
        valid = seal.read_bytes()
        for bad in (receipts[::-1], receipts[:-1], [receipts[0]] * len(receipts)):
            with self.subTest(bad=bad), self.assertRaises(recovery.RecoveryError):
                seal.write_bytes(valid.replace(b"".join(receipts), b"".join(bad)))
                recovery.validate_kit(self.root)

    def test_compare_preserves_json_types_and_checks_only_verified_pages(self):
        self.index["packages"][0]["future"] = 1
        self.replace_index(framed(self.index))
        self.index["packages"][0]["future"] = True
        with self.assertRaisesRegex(recovery.RecoveryError, "Supplied catalogue differs"):
            recovery.validate_kit(self.root, self.index)

    def test_independent_header_and_row_budgets(self):
        value = dict(
            self.index, packages=[dict(r, filler="z" * 2200) for r in self.index["packages"]]
        )
        data = framed(value)
        self.path.write_bytes(data)
        budget = max(len(line) for line in data.splitlines(keepends=True))
        self.assertGreater(len(data), budget)
        with patch.object(recovery, "MAX_JSON", budget):
            self.assertEqual(recovery.read_catalogue(self.path)[0], value)
        with patch.object(recovery, "MAX_JSON", budget - 1), self.assertRaisesRegex(
            recovery.RecoveryError, "Oversized|Invalid paged catalogue header"
        ):
            recovery.read_catalogue(self.path)
        self.path.write_bytes(framed(dict(self.index, filler="z" * budget)))
        with patch.object(recovery, "MAX_JSON", budget), self.assertRaisesRegex(
            recovery.RecoveryError, "Invalid paged catalogue header"
        ):
            recovery.read_catalogue(self.path)
