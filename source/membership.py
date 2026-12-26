"""Logical plan reads use the caller's transaction and immutable owner projection."""

from __future__ import annotations

from contextlib import contextmanager, suppress
from itertools import groupby, islice
import sqlite3

from . import quantities
from .owner_schema import MAX_SPAN, PAGE_SIZE, check_spans, encode, unpack
from .util import require


class Draft:
    """Assign a draft inside one transaction. Cache only the active package."""

    def __init__(self, store, plan_id):
        self.db = store.db
        self.plan_id = plan_id
        self._last = self._keys = None
        self._tail = None

    def keys(self, package_id):
        if self._keys is not None and self._last == package_id:
            return self._keys
        row = self.db.execute(
            "SELECT plan_key,id FROM owner_keys WHERE plan_id=? AND package_id=?",
            (self.plan_id, package_id),
        ).fetchone()
        if row is None:
            self.db.execute(
                "INSERT INTO plan_keys(plan_id) VALUES (?) ON CONFLICT(plan_id) DO NOTHING",
                (self.plan_id,),
            )
            plan = self.db.execute(
                "SELECT id FROM plan_keys WHERE plan_id=?", (self.plan_id,)
            ).fetchone()[0]
            package = self.db.execute(
                "INSERT INTO owner_keys(plan_key,plan_id,package_id) VALUES (?,?,?)",
                (plan, self.plan_id, package_id),
            ).lastrowid
            row = plan, package
        self._last, self._keys = package_id, tuple(row)
        return self._keys

    def add(self, package_id, node):
        plan, package = self.keys(package_id)
        if self._tail:
            owner, first, length = self._tail
            if owner == package and first + length == node and length < MAX_SPAN:
                updated = self.db.execute(
                    "UPDATE members SET span=span+1 WHERE plan_key=? AND node_id=? AND package_key=? AND span=?",
                    (plan, first, package, length),
                )
                require(updated.rowcount == 1, "MEMBERSHIP", "Draft tail changed")
                self._tail = (package, first, length + 1)
                return
        self.db.execute(
            "INSERT INTO members(plan_key,node_id,package_key) VALUES (?,?,?)",
            (plan, node, package),
        )
        self._tail = (package, node, 1)

    def assign(self, package_id, query, params, progress, *, counted=None):
        """Pack a proven set of unique IDs from the frozen graph, never a path prefix."""
        plan, package = self.keys(package_id)
        insert = "INSERT INTO members(plan_key,node_id,package_key,span) VALUES (?,?,?,?)"
        if counted is None:
            counted = self.db.execute(
                "SELECT count(*),min(id),max(id) FROM (" + query + ")", params
            ).fetchone()
        count, low, high = counted
        if not count:
            return 0
        if high - low + 1 == count:
            # Each query yields distinct primary keys. Equal cardinality proves
            # this interval contains no excluded entry or unrelated sibling.
            for start in range(low, high + 1, MAX_SPAN):
                progress.check()
                self.db.execute(insert, (plan, start, package, min(MAX_SPAN, high - start + 1)))
            return count
        # Imports, interleaved children and exclusions can defeat the dense
        # shortcut. Sort one bounded batch only. No full-subtree SQLite sort.
        done = 0
        with _cursor(self.db.execute(query, params)) as rows:
            while True:
                progress.check()
                batch = rows.fetchmany(MAX_SPAN)
                if not batch:
                    break
                ids = sorted(row[0] for row in batch)
                self.db.executemany(insert, ((plan, a, package, b - a + 1) for a, b in _runs(ids)))
                done += len(ids)
        require(done == count, "MEMBERSHIP", "Frozen assignment changed during planning")
        return done


def _runs(ids):
    first = last = ids[0]
    for node in ids[1:]:
        if node != last + 1 or node - first >= MAX_SPAN:
            yield first, last
            first = node
        last = node
    yield first, last


def _pack_page(db, plan, rows):
    """Replace interleaved runs only when a bitmap beats their indexed row cost."""
    by_owner = {}
    for first, owner, span in rows:
        if (first - 1) // PAGE_SIZE == (first + span - 2) // PAGE_SIZE:
            by_owner.setdefault(owner, []).append((first, span))
    for owner, runs in by_owner.items():
        if len(runs) < 8:
            continue
        first = runs[0][0]
        span = sum(runs[-1]) - first
        count = sum(length for _, length in runs)
        # Bound the cost of reading one package. Sparse pages with many
        # different owners would repeatedly scan unrelated observations.
        if count * 8 < span or (len(runs) - 1) * 12 <= (span + 7) // 8 + 8:
            continue
        bits = 0
        for start, length in runs:
            bits |= ((1 << length) - 1) << (start - first)
        require(bin(bits).count("1") == count, "MEMBERSHIP", "Overlapping draft ownership")
        mask = encode(plan, owner, first, span, bits)
        removed = db.execute(
            """DELETE FROM members WHERE plan_key=? AND package_key=?
                    AND node_id>? AND node_id<=? AND mask IS NULL""",
            (plan, owner, first, first + span - 1),
        )
        require(removed.rowcount == len(runs) - 1, "MEMBERSHIP", "Draft assignments changed")
        changed = db.execute(
            """UPDATE members SET mask=?,span=? WHERE plan_key=?
                    AND node_id=? AND package_key=? AND mask IS NULL""",
            (mask, span, plan, first, owner),
        )
        require(changed.rowcount == 1, "MEMBERSHIP", "Draft owner disappeared")


def compact_draft(store, plan_id, progress):
    """Only rewrite ranges owned by the open draft. Never traverse inherited packages."""
    db = store.db
    row = db.execute(
        """SELECT k.id,p.state FROM plan_keys k JOIN plans p ON p.id=k.plan_id
                      WHERE k.plan_id=?""",
        (plan_id,),
    ).fetchone()
    if not row:
        return
    plan, state = row
    require(state == "DRAFT" and db.in_transaction, "MEMBERSHIP", "Only a draft can be packed")
    after = 0
    while True:
        progress.check()
        # Bounded keyset reads close before the first write. If the batch
        # ends mid-page, leave that entire page for the following query.
        rows = db.execute(
            """SELECT node_id,package_key,span FROM members
                    WHERE plan_key=? AND node_id>? AND span<=? AND mask IS NULL
                    ORDER BY node_id LIMIT ?""",
            (plan, after, PAGE_SIZE, PAGE_SIZE),
        ).fetchall()
        if len(rows) < 8:
            return
        if len(rows) == PAGE_SIZE:
            boundary = (rows[-1][0] - 1) // PAGE_SIZE * PAGE_SIZE
            if rows[0][0] <= boundary:
                rows = [row for row in rows if row[0] <= boundary]
        for _, page in groupby(rows, lambda r: (r[0] - 1) // PAGE_SIZE):
            _pack_page(db, plan, page)
        after = rows[-1][0]


def validate_draft(store, plan_id, progress=None, *, inherited=False):
    row = store.db.execute("SELECT id FROM plan_keys WHERE plan_id=?", (plan_id,)).fetchone()
    if row:
        check_spans(store.db, row[0], progress=progress)
    if inherited:
        # A recipe-only revision has no runs of its own. Check the exact
        # referenced owners, including checksum-only damage which leaves the
        # decoded membership fingerprint unchanged. Keep edits copy-on-write.
        with _stream(
            store,
            """
            SELECT m.plan_key,m.package_key,m.node_id,m.span,m.mask
            FROM shared_packages r
            CROSS JOIN owner_keys k ON k.plan_id=r.owner_id AND k.package_id=r.package_id
            CROSS JOIN members m INDEXED BY package_members
                ON m.plan_key=k.plan_key AND m.package_key=k.id
            WHERE r.plan_id=? AND m.mask IS NOT NULL""",
            (plan_id,),
        ) as masks:
            for page in masks:
                if progress is not None:
                    progress.check()
                unpack(*page)


def _bits(bits):
    while bits:
        lowest = bits & -bits
        yield lowest.bit_length() - 1
        bits ^= lowest


def detach(store, plan_id, package_id, owner_id, progress=None):
    """Reopen only the edited group as ordinary disjoint runs in its private draft."""
    plan, package = Draft(store, plan_id).keys(package_id)
    db = store.db
    old = db.execute(
        "SELECT plan_key,id FROM owner_keys WHERE plan_id=? AND package_id=?",
        (owner_id, package_id),
    ).fetchone()
    require(old is not None, "MEMBERSHIP", "Missing physical owner")
    insert = "INSERT INTO members(plan_key,node_id,package_key,span) "
    db.execute(
        insert
        + """SELECT ?,node_id,?,span FROM members
        WHERE plan_key=? AND package_key=? AND mask IS NULL""",
        (plan, package, *old),
    )
    with _cursor(
        db.execute(
            """SELECT node_id,span,mask FROM members
        WHERE plan_key=? AND package_key=? AND mask IS NOT NULL""",
            tuple(old),
        )
    ) as rows:
        for first, span, mask in rows:
            if progress:
                progress.check()
            bits = unpack(*old, first, span, mask)
            nodes = [first + i for i in _bits(bits)]
            db.executemany(
                insert + "VALUES (?,?,?,?)",
                ((plan, a, package, b - a + 1) for a, b in _runs(nodes)),
            )
    return db.execute(
        "SELECT coalesce(sum(span),0) FROM members WHERE plan_key=? AND package_key=?",
        (plan, package),
    ).fetchone()[0]


def _subtree_files(keep=False):
    skip_directory = "AND NOT keep_in_place(d.id)" if keep else ""
    skip_file = "AND NOT keep_in_place(n.id)" if keep else ""
    return f"""WITH RECURSIVE tree(id) AS (
                SELECT ? UNION ALL SELECT d.id FROM tree t JOIN nodes d
                ON d.parent=t.id WHERE d.eligible=1 AND d.kind='directory' {skip_directory}
            ) SELECT n.id FROM tree t CROSS JOIN nodes n ON n.parent=t.id
              WHERE n.kind='file' AND n.eligible=1 {skip_file}"""


SUBTREE_FILES = _subtree_files()


def folder_batches(store, node_id, progress, *, keep=None):
    """Prune retained subtrees at their frozen roots, without a SQL variable per exception."""
    db = store.db
    if keep:
        db.create_function("keep_in_place", 1, keep.__contains__)
    try:
        with _cursor(db.execute(_subtree_files(bool(keep)), (node_id,))) as rows:
            while True:
                progress.check()
                batch = rows.fetchmany(MAX_SPAN)
                if not batch:
                    return
                yield sorted(row[0] for row in batch)
    finally:
        if keep:
            db.create_function("keep_in_place", 1, None)


def intersecting(store, plan_id, ids):
    """Find owners per run before editing. Bound the working set to this batch."""
    owners = set()
    for low, high in _runs(ids):
        owners.update(
            row[0]
            for row in store.db.execute(
                """SELECT package_id FROM plan_ranges WHERE plan_id=?
               AND node_id BETWEEN ? AND ? AND node_id+(span-1)>=?
               AND (mask IS NULL OR owner_intersects(mask,?-node_id,?-node_id))""",
                (plan_id, max(1, low - MAX_SPAN + 1), high, low, low, high),
            )
        )
    return sorted(owners)


def move(store, plan_id, target, ids, progress):
    """Replace only intersected runs inside an uncommitted detached revision."""
    db = store.db
    plan, package = Draft(store, plan_id).keys(target)
    for start, stop in _runs(sorted(ids)):
        while start <= stop:
            progress.check()
            row = db.execute(
                """SELECT node_id,span,package_key FROM members
                WHERE plan_key=? AND node_id<=? ORDER BY node_id DESC LIMIT 1""",
                (plan, start),
            ).fetchone()
            require(
                row and start - row[0] < row[1], "MEMBERSHIP", "Move crosses an unassigned entry"
            )
            low, length, previous = row
            high = low + length - 1
            last = min(stop, high)
            if previous != package:
                db.execute("DELETE FROM members WHERE plan_key=? AND node_id=?", (plan, low))
                parts = (
                    (low, previous, start - low),
                    (start, package, last - start + 1),
                    (last + 1, previous, high - last),
                )
                db.executemany(
                    "INSERT INTO members(plan_key,node_id,package_key,span) VALUES (?,?,?,?)",
                    ((plan, a, key, n) for a, key, n in parts if n),
                )
            start = last + 1


def coalesce(store, plan_id, target, progress):
    """Merge adjacent runs of one detached owner, never its immutable parent."""
    db = store.db
    plan, owner = Draft(store, plan_id).keys(target)

    def flush(first, end, pieces):
        if pieces < 2:
            return
        deleted = db.execute(
            "DELETE FROM members WHERE plan_key=? AND package_key=? AND node_id>? AND node_id<?",
            (plan, owner, first, end),
        )
        require(deleted.rowcount == pieces - 1, "MEMBERSHIP", "Edited ranges changed")
        changed = db.execute(
            "UPDATE members SET span=? WHERE plan_key=? AND package_key=? AND node_id=?",
            (end - first, plan, owner, first),
        )
        require(changed.rowcount == 1, "MEMBERSHIP", "Edited range disappeared")

    # Finish the read cursor before rewriting its input. The active run can
    # straddle batches, but needs only two endpoints and an integer count.
    after = first = end = pieces = 0
    while True:
        progress.check()
        batch = db.execute(
            "SELECT node_id,span FROM members WHERE plan_key=? AND package_key=? AND node_id>? ORDER BY node_id LIMIT 512",
            (plan, owner, after),
        ).fetchall()
        if not batch:
            flush(first, end, pieces)
            return
        for node, span in batch:
            if node != end or node + span - first > MAX_SPAN:
                flush(first, end, pieces)
                first, pieces = node, 0
            end = node + span
            pieces += 1
        after = batch[-1][0]


def split(store, plan_id, source, target, boundary):
    """Split an unpacked private draft at the first node of its second group."""
    draft = Draft(store, plan_id)
    plan, old = draft.keys(source)
    _, new = draft.keys(target)
    row = store.db.execute(
        """SELECT node_id,span,mask FROM members WHERE plan_key=? AND package_key=?
        AND node_id<=? ORDER BY node_id DESC LIMIT 1""",
        (plan, old, boundary),
    ).fetchone()
    require(
        row and row[2] is None and boundary < row[0] + row[1], "MEMBERSHIP", "Split point changed"
    )
    start, span, _ = row
    if start != boundary:
        store.db.execute(
            "UPDATE members SET span=? WHERE plan_key=? AND node_id=?",
            (boundary - start, plan, start),
        )
        store.db.execute(
            "INSERT INTO members(plan_key,node_id,package_key,span) VALUES (?,?,?,?)",
            (plan, boundary, new, start + span - boundary),
        )
    store.db.execute(
        "UPDATE members SET package_key=? WHERE plan_key=? AND package_key=? AND node_id>=?",
        (new, plan, old, boundary),
    )


def transfer(store, plan_id, source, target):
    """Move all members between two existing physical groups in the same draft."""
    rows = store.db.execute(
        "SELECT plan_key,id,package_id FROM owner_keys WHERE plan_id=? AND package_id IN (?,?)",
        (plan_id, source, target),
    )
    keys = {pid: (plan, key) for plan, key, pid in rows}
    require(len(keys) == 2, "MEMBERSHIP", "Missing draft ownership")
    store.db.execute(
        "UPDATE members SET package_key=? WHERE plan_key=? AND package_key=?",
        (keys[target][1], *keys[source]),
    )


# Keep ranges on the outside of the rowid walk. Expanding plan_members
# and joining observations again can scan an entire snapshot per fragment.
_JOIN = """ FROM plan_ranges m CROSS JOIN observed_nodes n
        ON n.id BETWEEN m.node_id AND m.node_id+(m.span-1)
        AND (m.mask IS NULL OR owner_has(m.mask,n.id-m.node_id)) """
_SCOPE = "WHERE m.plan_id=? AND m.package_id=? "
_PACKAGE = _JOIN + _SCOPE
_ORDER = "ORDER BY m.node_id,n.id"


@contextmanager
def _cursor(cursor):
    try:
        yield cursor
    except BaseException:
        # Preserve the original cancellation, I/O or consumer error.
        with suppress(sqlite3.Error):
            cursor.close()
        raise
    else:
        cursor.close()


def _stream(store, sql, args):
    return _cursor(store.db.execute(sql, args))


_SPANS = (
    "SELECT node_id,span,mask FROM plan_ranges WHERE plan_id=? AND package_id=? ORDER BY node_id"
)


def _positions(spans):
    previous = 0
    for first, span, mask in spans:
        require(
            1 <= span <= MAX_SPAN and previous < first <= 2**63 - span,
            "MEMBERSHIP",
            "Invalid ownership order",
        )
        if mask is None:
            yield from range(first, first + span)
        else:
            bits = int.from_bytes(mask[:-8], "little")
            require(bits & 1 and bits.bit_length() == span, "MEMBERSHIP", "Invalid ownership mask")
            for offset in _bits(bits):
                yield first + offset
        previous = first + span - 1


@contextmanager
def replay_ids(store, plan_id, package_id):
    """Only the sealed, private replay checks each ID against cached eligible files."""
    require(
        store.root is None and store.replay_frames is not None and store.replay_frames.ready,
        "RAM_REPLAY",
        "Expected a checked file cache",
    )
    with _stream(store, _SPANS, (plan_id, package_id)) as spans, _cursor(_positions(spans)) as ids:
        yield ids


def _batched_rows(store, spans, fields):
    """Seek each owned ID once, avoiding one Python predicate per other owner's file."""
    ids = _positions(spans)
    while True:
        batch = list(islice(ids, PAGE_SIZE))
        if not batch:
            return
        parameters = ",".join("?" for _ in batch)
        with _stream(
            store,
            f"SELECT {fields} FROM observed_nodes n WHERE n.id IN ({parameters}) ORDER BY n.id",
            batch,
        ) as rows:
            for node in batch:
                row = next(rows, None)
                require(
                    row is not None and row["id"] == node,
                    "MEMBERSHIP",
                    "Missing or duplicate member",
                )
                yield row


def _walk(store, plan_id, package_id, fields):
    args = (plan_id, package_id)
    # A bounded prefix selects a query strategy only. Both paths can read any
    # mixture of ranges and pages. Never scan all singleton runs to choose.
    query = _SPANS
    probe = store.one(
        "SELECT span,mask FROM (" + query + " LIMIT 16) WHERE mask IS NOT NULL LIMIT 1", args
    )
    # Denser pages can profit from the SQLite range walk. Switch to
    # explicit ID batches when at most one in three positions is assigned.
    if probe and 3 * bin(int.from_bytes(probe["mask"][:-8], "little")).count("1") <= probe["span"]:
        return _packed(store, query, args, fields)
    return _stream(store, "SELECT " + fields + _PACKAGE + _ORDER, args)


@contextmanager
def _packed(store, query, args, fields):
    with _stream(store, query, args) as spans, _cursor(_batched_rows(store, spans, fields)) as rows:
        yield rows


def ordered(store, plan_id, package_id):
    """Open one ordered stream, including directories, without touching source files."""
    return _walk(store, plan_id, package_id, "n.*")


def container_rows(store, plan_id, package_id):
    """Only path and size facts are needed to split an unpublished container."""
    return _walk(store, plan_id, package_id, "n.id,n.parent,n.name,n.kind,n.size")


def identities(store, plan_id, package_id):
    return _walk(store, plan_id, package_id, "n.id,n.kind")


def member(store, plan_id, node_id):
    return store.one(
        """SELECT n.*,m.package_id FROM plan_ranges m JOIN observed_nodes n ON n.id=?
        WHERE m.plan_id=? AND m.node_id BETWEEN ? AND ? AND m.node_id+(m.span-1)>=?
        AND (m.mask IS NULL OR owner_has(m.mask,n.id-m.node_id))""",
        (node_id, plan_id, max(1, node_id - MAX_SPAN + 1), node_id, node_id),
    )


def page(store, plan_id, package_id, limit, offset, *, total=None):
    """Skip whole ownership spans from the nearer edge before decoding any node."""
    total = count(store, plan_id, package_id) if total is None else total
    if offset >= total or not limit:
        return []
    wanted = min(limit, total - offset)
    reverse = total - offset - wanted < offset
    left = total - offset - wanted if reverse else offset
    order = "DESC" if reverse else "ASC"
    ids = []
    with _stream(
        store,
        "SELECT node_id,span,mask FROM plan_ranges WHERE plan_id=? AND package_id=? ORDER BY node_id "
        + order,
        (plan_id, package_id),
    ) as spans:
        for first, span, mask in spans:
            if mask is not None:
                bits = int.from_bytes(mask[:-8], "little")
                n = bin(bits).count("1")
            else:
                n = span
            if left >= n:
                left -= n
                continue
            # Enumerate positions only inside pages that intersect the request.
            positions = list(_bits(bits)) if mask is not None else range(span)
            if reverse:
                positions = positions[::-1]
            ids.extend(first + i for i in positions[left : left + wanted - len(ids)])
            left = 0
            if len(ids) == wanted:
                break
    require(len(ids) == wanted, "MEMBERSHIP", "Ownership is shorter than the recorded package")
    if reverse:
        ids.reverse()
    # Fetch only the requested records. Avoid a rowid walk through the other
    # owners' files between bits and respect SQLite's legacy variable limit.
    result = []
    for i in range(0, len(ids), 512):
        batch = ids[i : i + 512]
        markers = ",".join("?" for _ in batch)
        rows = store.rows(
            "SELECT id,parent,name,kind,size,total_files,total_bytes,mtime_ns,mode,class,extension,sha256 "
            + f"FROM observed_nodes WHERE id IN ({markers}) ORDER BY id",
            batch,
        )
        require(
            [r["id"] for r in rows] == batch, "MEMBERSHIP", "Missing or duplicate member in page"
        )
        for row in rows:
            row["total_bytes"] = quantities.decode(row["total_bytes"])
        result.extend(rows)
    return result


def count(store, plan_id, package_id):
    """Frozen counts are reconciled with the complete member stream at finalisation."""
    row = store.db.execute(
        "SELECT file_count+dir_count FROM packages WHERE plan_id=? AND id=?",
        (plan_id, package_id),
    ).fetchone()
    return row[0] if row else 0


def composition(store, plan_id, package_id):
    """Project only what the offline forecast and bounded sampler use."""
    return _stream(
        store,
        "SELECT n.id,n.size,n.class,n.extension,n.name" + _PACKAGE + "AND n.kind='file'",
        (plan_id, package_id),
    )


def file_count(store, plan_id):
    return store.db.execute(
        "SELECT COUNT(*)" + _JOIN + "WHERE m.plan_id=? AND n.kind='file'", (plan_id,)
    ).fetchone()[0]


def recorded_hashes(store, plan_id):
    """Stream evidence in traversal order. The duplicate report sorts its own results."""
    return _stream(
        store,
        "SELECT n.id,n.size,n.sha256,m.package_id,ps.namespace"
        + _JOIN
        + "CROSS JOIN plan_sources ps ON ps.plan_id=m.plan_id AND ps.snapshot_id=n.snapshot_id "
        "WHERE m.plan_id=? AND n.kind='file' AND n.sha256 IS NOT NULL",
        (plan_id,),
    )
