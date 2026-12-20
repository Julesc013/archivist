"""Synthetic coverage arithmetic and fragmented ownership. No filenames or device I/O."""

from __future__ import annotations

from contextlib import closing
import sqlite3
import struct
import zlib

from fixture import emit
from layout import check


def prove(runs, size):
    """An exact partition of one dense eligible ordinal space. Exclusions must precede numbering."""
    cursor = 0
    for start, stop, owner in runs:
        if not (cursor == start < stop <= size and owner in (1, 2)):
            raise ValueError("overlap, missing ordinal, unknown owner or invalid interval")
        cursor = stop
    if cursor != size:
        raise ValueError("truncated")


def move(runs, ordinal, target):
    for start, stop, owner in runs:
        if start <= ordinal < stop and owner != target:
            if start < ordinal:
                yield start, ordinal, owner
            yield ordinal, ordinal + 1, target
            if ordinal + 1 < stop:
                yield ordinal + 1, stop, owner
        else:
            yield start, stop, owner


def sparse_checks(db, size):
    db.execute("DELETE FROM spans")
    db.execute("INSERT INTO spans VALUES(?,?,?)", (0, size, 1))
    for position in sorted({0, size // 2, size - 1}):
        before = tuple(db.execute("SELECT * FROM spans ORDER BY start"))
        after = tuple(move(before, position, 2))
        prove(after, size)
        check(sum(b - a for a, b, o in after if o == 2) == 1, "more than one change")
        check(
            any(a == position and b == position + 1 and o == 2 for a, b, o in after), "wrong move"
        )
        for broken in [after + (after[-1],), after[:-1], ((0, size, 3),), ((1, size, 1),)]:
            try:
                prove(broken, size)
            except ValueError:
                continue
            raise AssertionError("coverage accepted malformed input")
        db.execute("SAVEPOINT edit")
        db.execute("DELETE FROM spans")
        db.executemany("INSERT INTO spans VALUES(?,?,?)", after)
        prove(db.execute("SELECT * FROM spans ORDER BY start"), size)
        db.execute("ROLLBACK TO edit")
        db.execute("RELEASE edit")
        check(tuple(db.execute("SELECT * FROM spans")) == before, "rollback changed the base")
    emit(
        phase="interval",
        ordinals=size,
        materialised_entries=0,
        positions=len({0, size // 2, size - 1}),
        malformed_refusals=4 * len({0, size // 2, size - 1}),
        base_unchanged=True,
    )


def fragmented(block, size=1000000):
    # Illustrate representation costs only. No reverse lookup, counts, DB indexes or page overhead.
    run = struct.Struct("<QQB")
    dense = bytes(1 + i // block % 2 for i in range(size))
    spans = bytearray()
    for first in range(0, size, block):
        spans.extend(run.pack(first, min(first + block, size), dense[first]))
    prove(run.iter_unpack(spans), size)
    check(
        b"".join(bytes([owner]) * (stop - start) for start, stop, owner in run.iter_unpack(spans))
        == dense,
        "round trip",
    )
    emit(
        phase="fragmentation",
        ordinals=size,
        run_length=block,
        span_bytes=len(spans),
        one_byte_per_owner=len(dense),
        deflate_1_spans=len(zlib.compress(spans, 1)),
        deflate_1_vector=len(zlib.compress(dense, 1)),
    )


if __name__ == "__main__":
    with closing(sqlite3.connect(":memory:")) as database:
        database.execute("CREATE TABLE spans(start INTEGER PRIMARY KEY,stop INTEGER,owner INTEGER)")
        for power in range(16):
            sparse_checks(database, 10**power)
    for length in [1000000, 1000, 100, 10, 1]:
        fragmented(length)
