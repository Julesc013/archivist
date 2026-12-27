"""Incremental capacity accounting for independent copy sets on a shared medium."""

from __future__ import annotations

from collections import Counter

from . import ltfs_publication, replica_kit, volumes
from .util import digest, require


def _registered_ids(media):
    seen = set()
    require(isinstance(media, list) and media, "MEDIA", "Choose at least one medium")
    for item in media:
        require(isinstance(item, dict), "MEDIA", "Expected a medium description")
        if "destination_id" not in item:
            require(isinstance(item.get("id"), str) and item["id"], "MEDIA", "Enter a medium label")
            continue
        ident = item["destination_id"]
        require(
            len(item) == 1 and isinstance(ident, str) and ident and ident not in seen,
            "MEDIA",
            "Choose each registered destination once, without manual capacity overrides",
        )
        seen.add(ident)
        yield ident


def bind_attachments(store, media, expected=None):
    binding = volumes.attachment_digest(store, _registered_ids(media), "DEST_CHANGED")
    require(
        expected is None or binding == expected,
        "DEST_CHANGED",
        "A selected destination was reattached. Select the current disks and recalculate fit.",
    )
    return binding


def collection_bins(store, media, progress, expected):
    """Resolve only explicitly selected bindings, without allocating or writing a target."""
    from . import destinations, storage_capabilities, workspace_budget

    binding = bind_attachments(store, media, expected)
    claims = workspace_budget.staging_claims(store, progress) if binding else {}
    resolved, domains, attachments = [], set(), {}
    for item in media:
        progress.check()
        if "destination_id" not in item:
            resolved.append(item)
            continue
        ident = item["destination_id"]
        disk, root = destinations.check_destination(store, ident)
        report = storage_capabilities.require_role(
            root, "destination", ltfs=disk["kind"] == "ltfs", inspect_pool=True
        )
        domain = storage_capabilities.capacity_domain(report)
        require(
            domain not in domains,
            "SHARED_CAPACITY",
            "These destinations share free space. Choose one per filesystem or pool, "
            "or plan separate explicit byte budgets.",
        )
        domains.add(domain)
        space = workspace_budget.copy_space(report, disk["reserve"], claims)
        free = space["observed_free_bytes"] + disk["reserve"]
        if disk["capacity"] is not None:
            used = destinations.tree_size(root / destinations.DATA, progress=progress)
            free = min(free, disk["capacity"] - used)
        require(
            free > disk["reserve"],
            "DEST_SPACE",
            "This destination has no usable space after its reserve",
            destination=ident,
        )
        attachments[ident] = disk["attachment_id"]
        resolved.append(
            dict(
                id=disk["label"] + " · " + ident,
                destination_id=ident,
                attachment_id=disk["attachment_id"],
                **space,
                kind=disk["kind"],
                capacity=free,
                reserve=disk["reserve"],
                max_file=storage_capabilities.effective_file_limit(disk["max_file"], report),
            )
        )
    require(
        not attachments or digest(attachments) == binding,
        "DEST_CHANGED",
        "The selected destinations changed during measurement. Recalculate fit.",
    )
    return media_bins(resolved, connected=True)


def recheck_attachments(store, media, progress):
    from .destinations import check_destination

    for item in media:
        if "destination_id" not in item:
            continue
        progress.check()
        current, _ = check_destination(store, item["destination_id"])
        require(
            current["attachment_id"] == item["attachment_id"],
            "DEST_CHANGED",
            "Reconnect the selected media and recalculate fit",
        )


def media_bins(media, *, connected=False):
    """Validate each destination once and start with no committed charges."""
    require(
        isinstance(media, (list, tuple))
        and media
        and all(
            isinstance(m, dict)
            and isinstance(m.get("id"), str)
            and m["id"].strip()
            and (connected or "destination_id" not in m)
            for m in media
        )
        and len({m["id"] for m in media}) == len(media),
        "MEDIA",
        "Choose distinct destination labels",
    )
    bins = []
    for m in media:
        kind = m.get("kind", "disk")
        require(kind in ("disk", "ltfs"), "MEDIA_KIND", "Media kind must be disk or ltfs")
        cap = m.get("capacity")
        reserve = m.get("reserve", 0)
        occupied = m.get("occupied", 0)
        maxfile = m.get("max_file")
        if maxfile is None:
            maxfile = cap
        require(
            all(type(v) is int and v >= 0 for v in (cap, reserve, occupied, maxfile))
            and cap > 0
            and reserve + occupied <= cap,
            "CAPACITY",
            "Invalid destination capacity/reserve/occupancy",
        )
        bins.append(
            {
                **m,
                "kind": kind,
                "max_file": maxfile,
                "usable": cap - reserve - occupied,
                "used": 0,
                "package_bytes": 0,
                "recovery_kit_bytes": 0,
                "set_allowance_bytes": 0,
                "protocol_metadata_bytes": 0,
                "packages": [],
            }
        )
    return bins


def _allocation_size(package):
    if "allocation_bytes" in package:
        value = package["allocation_bytes"]
    elif "actual_bytes" in package:
        value = package["actual_bytes"]
    else:
        value = package["estimated_bytes"]
    require(type(value) is int and value >= 0, "CAPACITY", "Invalid package byte count")
    return value


class PackageCosts:
    """Read-only footprints shared across candidate media for one source set."""

    def __init__(
        self,
        by_id,
        set_allowance_bytes,
        recovery_kit_bytes=0,
        set_largest_file_bytes=0,
        paged_kit=None,
    ):
        require(
            type(set_allowance_bytes) is int and set_allowance_bytes >= 0,
            "CAPACITY",
            "Invalid archive-set allowance",
        )
        require(
            all(
                type(value) is int and value >= 0
                for value in (recovery_kit_bytes, set_largest_file_bytes)
            ),
            "CAPACITY",
            "Invalid recovery-kit byte counts",
        )
        sizes = {ident: _allocation_size(package) for ident, package in by_id.items()}
        object_counts = {
            ident: package.get("stored_object_count", 3) for ident, package in by_id.items()
        }
        require(
            all(type(count) is int and count > 0 for count in object_counts.values()),
            "CAPACITY",
            "Invalid stored-object count",
        )
        largest_files = {
            ident: package.get("largest_file_bytes", sizes[ident])
            for ident, package in by_id.items()
        }
        require(
            all(type(size) is int and size >= 0 for size in largest_files.values()),
            "CAPACITY",
            "Invalid maximum object size",
        )
        self.sizes = sizes
        self.object_counts = object_counts
        self.largest_files = largest_files
        self.allowance = set_allowance_bytes
        self.kit_bytes = recovery_kit_bytes
        self.kit_largest = set_largest_file_bytes
        self.paged = paged_kit
        self.packages = by_id


class CopySet:
    """Track one independent kit and its selected packages on one medium."""

    def __init__(self, costs):
        self.costs = costs
        self.selected = set()
        self.objects = 0
        self.rows = replica_kit.Rows()
        self.kit_bytes = self.protocol = self.used = 0

    def _kit(self, kind, additions):
        prices = self.costs
        rows = self.rows
        if prices.paged:
            frames = prices.paged["frames"].get(kind)
            if frames is None:
                return None
            for ident in additions:
                if rows is None or "kit_row" not in prices.packages[ident]:
                    # Unbuilt packages retain the conservative whole-set estimate.
                    rows = None
                    break
                rows = rows.add(prices.packages[ident]["kit_row"])
            if rows is not None:
                complete = rows.count == prices.paged["planned_packages"]
                cost = rows.footprint(frames["COMPLETE_PLAN" if complete else "PARTIAL_PLAN"])
                return rows, cost["recovery_kit_bytes"], cost["largest_file_bytes"]
        return rows, prices.kit_bytes, prices.kit_largest

    def try_add(self, medium, group):
        """Price only new members. Reject the entire group before changing any state."""
        additions = group - self.selected
        if not additions:
            return True
        prices = self.costs
        kind = medium["kind"]
        kit = self._kit(kind, additions)
        if kit is None:
            return False
        rows, kit_bytes, largest = kit
        payload = sum(prices.sizes[i] for i in additions)
        largest = max(largest, max(prices.largest_files[i] for i in additions))
        objects, protocol = self.objects, 0
        if kind == "ltfs":
            objects += sum(prices.object_counts[i] for i in additions)
            # Each independent set publishes its own seven control objects.
            if objects + 7 > ltfs_publication.MAX_OBJECTS:
                return False
            protocol = ltfs_publication.metadata_budget(objects + 7)
            largest = max(largest, ltfs_publication.MAX_METADATA)
        allowance = 0 if self.selected else prices.allowance
        kit_delta = kit_bytes - self.kit_bytes
        protocol_delta = protocol - self.protocol
        required = payload + allowance + kit_delta + protocol_delta
        if largest > medium["max_file"] or medium["used"] + required > medium["usable"]:
            return False

        self.selected.update(additions)
        self.rows, self.objects = rows, objects
        self.kit_bytes, self.protocol = kit_bytes, protocol
        self.used += required
        medium["package_bytes"] += payload
        medium["set_allowance_bytes"] += allowance
        medium["recovery_kit_bytes"] += kit_delta
        medium["protocol_metadata_bytes"] += protocol_delta
        medium["used"] += required
        return True


def summarize(bins, placements, metadata_ids):
    """Distinguish unique logical members from metadata repeated in physical sets."""
    counts = Counter()
    for copies in placements:
        for copy in copies:
            counts.update(copy.selected & metadata_ids)
    seen = set()
    for medium, copies in zip(bins, placements):
        selected = set()
        directory_bytes = additional = 0
        for copy in copies:
            selected.update(copy.selected)
            for ident in copy.selected & metadata_ids:
                size = copy.costs.sizes[ident]
                directory_bytes += size
                if ident in seen:
                    additional += size
                seen.add(ident)
        directory_ids = selected & metadata_ids
        medium["packages"] = sorted(selected)
        medium["payload_package_ids"] = sorted(selected - metadata_ids)
        medium["directory_metadata_package_ids"] = sorted(directory_ids)
        medium["directory_metadata_bytes"] = directory_bytes
        medium["replicated_metadata_package_ids"] = sorted(
            i for i in directory_ids if counts[i] > 1
        )
        medium["additional_metadata_copy_bytes"] = additional
    return counts
