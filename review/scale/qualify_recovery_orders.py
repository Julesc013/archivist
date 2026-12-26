"""Repeat every three-medium attachment order using the checked-out core readers."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
SEARCH = (str(ROOT), str(ROOT / "tests"))


def qualify():
    sys.path[:0] = SEARCH
    from collection_turns import exercise
    from scripts.qualify_cross_host import source_record

    if not __debug__:
        raise RuntimeError("The recovery assertions must be enabled")
    before = source_record()
    if before["source_dirty"] or before["source_commit"] != os.getenv(
        "GITHUB_SHA", before["source_commit"]
    ):
        raise RuntimeError("Run on the exact clean qualification checkout")
    # The restarted coordinators run from their own disposable directories.
    # Independent RESTORE.py children use -I -S and cannot import the checkout.
    os.environ["PYTHONPATH"] = os.pathsep.join(SEARCH)
    os.environ["PYTHONUTF8"] = "1"
    turns = []
    for number in range(6):
        with TemporaryDirectory(prefix="orders-") as temp:
            root = Path(temp).resolve()
            turn = exercise(root, [], number, tar_codec="none")
            assert turn["commit"] == before["source_commit"]
            assert turn["version"] == before["product_version"]
            turns.append(turn)
        assert not root.exists()
    if before != source_record():
        raise RuntimeError("The tested source changed during recovery")
    return dict(
        before,
        format="ArchivistRecoveryOrders/1",
        state="PASS",
        cleanup_complete=True,
        orders=turns,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = qualify()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
