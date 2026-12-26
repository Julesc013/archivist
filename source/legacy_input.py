"""File identities and seals for read-only legacy migrations."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from .intent_files import read_regular
from .util import (
    canonical,
    digest,
    hash_file,
    json_read,
    no_links,
    parse_json,
    regular_identity,
    require,
    root_identity,
)

_CHANGED = "Legacy input changed. Check the attached workspace and submit a new migration."


def _identity(folder, kind):
    directory = root_identity(no_links(folder))
    controls = {}
    for name in (kind + ".json", kind + ".sqlite", "SHA256SUMS.json"):
        try:
            st = (folder / name).lstat()
        except FileNotFoundError:
            # A non-compact plan can be a descriptor-only reference.
            controls[name] = None
        else:
            controls[name] = regular_identity(st, "LEGACY_CHANGED", _CHANGED)
    return digest([directory, controls])


@dataclass(frozen=True)
class Item:
    folder: Path
    kind: str
    identity: str

    def check(self):
        require(self.identity == _identity(self.folder, self.kind), "LEGACY_CHANGED", _CHANGED)

    def descriptor(self):
        self.check()
        raw = read_regular(self.folder / (self.kind + ".json"), 16 * 1024**2, code="LEGACY_HASH")
        return parse_json(raw.decode("utf-8-sig")), hashlib.sha256(raw).hexdigest()

    def verify(self, descriptor_hash, progress):
        seals = json_read(no_links(self.folder / "SHA256SUMS.json"))
        require(
            isinstance(seals, dict) and seals.get(self.kind + ".json") == descriptor_hash,
            "LEGACY_HASH",
            "Legacy descriptor failed its seal",
        )
        database = no_links(self.folder / (self.kind + ".sqlite"))
        progress.phase("Check legacy database", database.stat().st_size, "bytes")
        database_hash = hash_file(database, progress)
        require(
            seals.get(database.name) == database_hash,
            "LEGACY_HASH",
            "Legacy database failed its seal",
        )
        self.check()
        return {"descriptor_sha256": descriptor_hash, "database_sha256": database_hash}


def select(source, expected=None, progress=None):
    """Bind the inventory and plan set without opening databases on the queue thread."""
    root = no_links(Path(source))
    manifest = hashlib.sha256(canonical(root_identity(root)))

    def collect(paths, kind):
        entries = []
        for folder in paths:
            if progress is not None:
                progress.check()
            item = Item(folder, kind, _identity(folder, kind))
            manifest.update(canonical([kind, folder.name, item.identity]))
            entries.append(item)
        return entries

    inventories = collect(
        [root]
        if (root / "inventory.json").is_file()
        else sorted(p.parent for p in root.glob("*/inventory.json")),
        "inventory",
    )
    plans = collect(sorted(p.parent for p in (root / "plans").glob("*/plan.json")), "plan")
    selected = manifest.hexdigest()
    require(expected is None or selected == expected, "LEGACY_CHANGED", _CHANGED)
    require(inventories, "LEGACY_MISSING", "No completed legacy inventories were found")
    return selected, inventories, plans
