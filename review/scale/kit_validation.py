"""Time control and receipt checks, without fabricating payload verification.

Use PYTHONPATH to choose a trusted checkout. The only input files are produced
in an owned temporary directory. The synthetic receipts exercise catalogue
identity, features and checksums. They contain no payload or member manifest.
"""

import argparse
import hashlib
import json
from pathlib import Path
import tempfile
import time

from archivist import __commit__, recovery


def exercise(root, count):
    seals = []

    def add(name, data):
        checksum = hashlib.sha256(data).hexdigest()
        (root / name).write_bytes(data)
        seals.append(checksum + "  " + name + "\n")
        return checksum

    add("README.txt", b"Generated validation fixture. No payloads.\n")
    add("RESTORE.py", Path(recovery.__file__).read_bytes())
    refs = []
    for i in range(count):
        ident = f"P{i + 1:06d}"
        receipt = ident + ".json"
        checksum = add(receipt, recovery.canonical(dict(format="AP20Package/1", package_id=ident)))
        refs.append(dict(package_id=ident, receipt=receipt, receipt_sha256=checksum))
    index = dict(
        format="AP20Archive/1", packages=refs, planned_packages=count, scope="COMPLETE_PLAN"
    )
    add("ARCHIVE.json", recovery.canonical(index))
    (root / "SHA256SUMS").write_bytes("".join(seals).encode())
    start = time.perf_counter()
    checked = recovery.validate_kit(root)
    elapsed = time.perf_counter() - start
    assert checked["index"] == index and len(checked["files"]) == count + 3
    return dict(
        commit=__commit__,
        receipts=count,
        seconds=round(elapsed, 4),
        catalogue_bytes=(root / "ARCHIVE.json").stat().st_size,
        payload_verified=False,
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("count", type=int, nargs="+")
    for count in parser.parse_args().count:
        with tempfile.TemporaryDirectory() as base:
            print(json.dumps(exercise(Path(base), count)), flush=True)
