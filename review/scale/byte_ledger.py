"""Price all eight choices on generated trees. Emit aggregate counts only.

Use a disposable parent as for series.py. Requires SQLite DBSTAT support.
Record layout: https://www.sqlite.org/fileformat.html#record_format
"""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

from fixture import ROOT
from series import check_saved


def widths(value):
    """Return data bytes and serial-type bytes for the current nodes schema."""
    if value is None or value in (0, 1):
        return 0, 1
    if isinstance(value, int):
        for size in (1, 2, 3, 4, 6, 8):
            limit = 1 << (size * 8 - 1)
            if -limit <= value < limit:
                return size, 1
    if isinstance(value, (str, bytes)):
        size = len(value.encode("utf-8")) if isinstance(value, str) else len(value)
        serial = 12 + 2 * size + int(isinstance(value, str))
        return size, (serial.bit_length() + 6) // 7
    raise ValueError("Unsupported fixture field type")


def account(path):
    """The generated worker has closed and checkpointed this isolated store."""
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        trees = {}
        for name, total, payload, unused in db.execute(
            "SELECT name,sum(pgsize),sum(payload),sum(unused) FROM dbstat GROUP BY name"
        ):
            trees[name] = [total, payload, unused, total - payload - unused]
        columns = [row[1] for row in db.execute("PRAGMA table_info(nodes)")]
        if columns[0] != "id" or db.execute("PRAGMA encoding").fetchone()[0] != "UTF-8":
            raise ValueError("Unexpected schema or text encoding")
        by_kind = {}
        for row in db.execute("SELECT * FROM nodes"):
            kind = row[columns.index("kind")]
            data, header = by_kind.setdefault(kind, ([0] * len(row), [0] * len(row)))
            # INTEGER PRIMARY KEY is carried by the leaf key. Its record slot is NULL.
            for i, value in enumerate(row):
                size, serial = widths(value if i else None)
                data[i] += size
                header[i] += serial
        counts = dict(db.execute("SELECT kind,count(*) FROM nodes GROUP BY kind"))
        # Each header here fits in one length byte. Cross-check the complete payload.
        payload = sum(sum(a) + sum(b) + counts[k] for k, (a, b) in by_kind.items())
        if payload != trees["nodes"][1]:
            raise ValueError("Node payload disagrees with DBSTAT")
        page_size = db.execute("PRAGMA page_size").fetchone()[0]
        free = db.execute("PRAGMA freelist_count").fetchone()[0] * page_size
        if sum(cost[0] for cost in trees.values()) + free != path.stat().st_size:
            raise ValueError("Unaccounted database pages")
        focus = (
            "nodes",
            "node_name",
            "node_scan",
            "node_children",
            "node_root",
            "members",
            "package_members",
        )
        detail = {key: trees.pop(key) for key in focus}
        for name in list(trees):
            if any(key in name for key in ("plan_keys", "owner_keys", "observation_keys")):
                detail[name] = trees.pop(name)
        detail["other"] = [sum(group) for group in zip(*trees.values())]
        return dict(
            columns=columns,
            page_size=page_size,
            counts=counts,
            fields=by_kind,
            trees=detail,
            free=free,
            database=path.stat().st_size,
        )


def measure(work, rows):
    env, scan, plan = (rows[k] for k in ("environment", "scan", "plan"))
    check_saved(work, env["count"], env["fanout"], env["shape"], env["hashed"])
    result = account(work / "control/workspace.sqlite")
    return dict(
        scan=scan["footprint"],
        plan=plan["footprint"],
        type_seconds=rows["types"]["wall"],
        scan_seconds=scan["wall"],
        plan_seconds=plan["wall"],
        **result,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path)
    args = parser.parse_args()
    results = {}
    for mask in range(8):
        choices = [("--hash", 4), ("--cache-fingerprints", 2), ("--cache-extensions", 1)]
        flags = [name for name, bit in choices if mask & bit]
        with tempfile.TemporaryDirectory(dir=args.scratch.resolve()) as temporary:
            work = Path(temporary) / "trial"
            output = subprocess.check_output(
                [
                    sys.executable,
                    str(ROOT / "review/scale/fixture.py"),
                    str(work),
                    "--count",
                    "10000",
                    "--shape",
                    "spread",
                    *flags,
                ],
                text=True,
                timeout=300,
            )
            rows = {r["phase"]: r for r in map(json.loads, output.splitlines())}
            results[str(mask)] = measure(work, rows)
    env = rows["environment"]
    print(
        json.dumps(
            dict(
                environment={
                    key: env[key]
                    for key in (
                        "baseline",
                        "python",
                        "sqlite",
                        "filesystem",
                        "count",
                        "shape",
                        "fanout",
                        "folder_bytes",
                    )
                },
                cases=results,
            )
        )
    )


if __name__ == "__main__":
    main()
