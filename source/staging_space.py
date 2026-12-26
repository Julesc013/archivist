"""Estimate peak control-file space for a retained build and its rollback kit."""

from __future__ import annotations

from html import escape
from pathlib import Path

from . import catalogue_format, kit_publication, recovery
from .compat import sql_bytes
from .util import canonical, no_links


# Fixed structures in a generation, including the reader's instructions,
# catalogue framing, checksums, profile declarations and transaction records.
# Variable paths, sources, dependency edges and the reader are priced separately.
FRAME = 16 * 1024
JOURNAL = 64 * 1024
ROW = 1024  # IDs, hashes, sizes and framing in JSON, HTML and SHA256SUMS


def _path_bytes(path):
    return len(canonical(path)) + len(escape(path).encode("utf-8")) + len(path.encode("utf-8"))


def row_bytes(package, namespace="", outer_depth=None):
    """The shared outer directory appears once in each of three controls."""
    anchor = package["anchor"]
    if outer_depth is not None:
        anchor = "/".join(anchor.split("/", outer_depth)[:outer_depth])
    return ROW + _path_bytes("/".join((namespace, anchor, package["id"])))


def existing_bytes(root):
    """Charge retained controls, including earlier optional fields and reader bytes."""
    if not root.exists():
        return 0
    return sum(
        no_links(root / name).stat().st_size
        for name in kit_publication.FILES
        if (root / name).is_file()
    )


class Controls:
    """Size plan-wide declarations once and charge each medium for local rows."""

    def __init__(self, store=None, plan_id=None, *, outer_depth=None):
        self.outer_depth = outer_depth
        self.namespaces = {}
        self.needs_groups = False
        self.frame = Path(recovery.__file__).stat().st_size + FRAME
        if store is None:
            return
        for source in store.db.execute(
            "SELECT ps.snapshot_id,ps.namespace,s.label,s.root,s.id,"
            f"{sql_bytes('sn.provenance')} AS provenance_bytes "
            "FROM plan_sources ps JOIN snapshots sn ON sn.id=ps.snapshot_id "
            "JOIN sources s ON s.id=sn.source_id WHERE ps.plan_id=?",
            (plan_id,),
        ):
            self.namespaces[source["snapshot_id"]] = source["namespace"]
            self.frame += (
                ROW
                + source["provenance_bytes"]
                + len(canonical(source["root"]))
                + _path_bytes(source["namespace"])
                + _path_bytes(source["label"])
            )
        # The dependency map describes the full plan even on partial media.
        # Count its repeated directory IDs without expanding the cross product.
        packages = catalogue_format.PlanPackages(store, plan_id)
        payloads, metadata = {}, {}
        expanded = 0
        for package in packages:
            source = package["snapshot_id"]
            length = len(package["id"])
            if package["kind"] == "data":
                payloads[source] = payloads.get(source, 0) + 1
                expanded += length + 4
            else:
                metadata[source] = metadata.get(source, 0) + length + 3
        directory_bytes = sum(metadata.values())
        expanded += sum(
            count * max(2, metadata.get(source, 0) + 1) for source, count in payloads.items()
        )
        # These are just the variable parts of the two declarations. If even
        # they overflow the header, count runs in numeric ID order instead.
        self.needs_groups = expanded + directory_bytes > recovery.MAX_JSON
        self.frame += directory_bytes
        if self.needs_groups:
            previous = {}
            for package in packages.numeric():
                if package["kind"] != "data":
                    continue
                source = package["snapshot_id"]
                ordinal = int(package["id"][1:])
                if ordinal != previous.get(source, -1) + 1:
                    # Two decimal signed-64-bit ordinals, brackets and separators.
                    self.frame += 2 * len(str(recovery.MAX_PACKAGES)) + 4
                previous[source] = ordinal
        else:
            self.frame += expanded

    def row(self, package):
        namespace = self.namespaces[package["snapshot_id"]] if self.namespaces else ""
        return row_bytes(package, namespace, self.outer_depth)

    def reserve(self, rows, *, retained=0, lineage=0):
        # The last public generation, its rollback copy, the staged candidate
        # and one replacement draft can coexist. Existing public bytes already
        # occupy disk. Include their size when extending unusual older sets.
        return JOURNAL + 4 * (max(self.frame, retained) + rows + lineage) - retained
