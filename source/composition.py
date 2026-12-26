"""Bounded, deterministic file populations shared by offline advice and sample review."""

from __future__ import annotations

import hashlib
import heapq
import json
import zipfile

from . import membership, resources, seven
from .compat import sql_bytes
from .inventory import classify
from .util import canonical, now, require

SAMPLE_PREFIX = 4096
TABLES = frozenset("csv tsv json jsonl xml sql log".split())
ARCHIVES = frozenset("zip 7z rar gz bz2 xz zst lz4 docx xlsx pptx".split())


def _group(category, suffix, size):
    # Fixed vocabulary bounds memory even with a distinct suffix on every file.
    family = category
    if category == "text" and suffix in TABLES:
        family = "structured"
    elif category == "compressed" and suffix in ARCHIVES:
        family = "archive"
    width = "small" if size < 65536 else "medium" if size < 1048576 else "large"
    return family + "/" + width


CACHE_MIN_FILES = 64


def population_key(size, category, extension, name):
    if category not in ("text", "compressed", "unknown"):
        category = "unknown"
    return _group(category, extension or classify(name)[0], size)


def include(groups, size, category, extension, name):
    return include_key(groups, size, population_key(size, category, extension, name))


def include_key(groups, size, key):
    group = groups.get(key)
    if group is None:
        group = groups[key] = dict(files=0, bytes=0, padding=0)
    group["files"] += 1
    group["bytes"] += size
    group["padding"] += (-size) % 512
    return key


def remember(store, plan_id, package_id, logical_id, groups):
    """Store one small advisory measurement per distinct large membership."""
    if sum(g["files"] for g in groups.values()) >= CACHE_MIN_FILES:
        store.db.execute(
            "INSERT OR IGNORE INTO measurements VALUES (?,?,?,?,?)",
            ("mix1-" + logical_id, plan_id, package_id, now(), canonical(groups).decode()),
        )


def lookup(store, package, progress):
    if package["kind"] != "data":
        return describe({})
    if package["file_count"] >= CACHE_MIN_FILES:
        row = store.one(
            "SELECT report FROM measurements WHERE id=?", ("mix1-" + package["logical_id"],)
        )
        if row:
            groups = json.loads(row["report"])
            require(
                sum(g["files"] for g in groups.values()) == package["file_count"]
                and sum(g["bytes"] for g in groups.values()) == package["logical_bytes"],
                "MEASUREMENT",
                "Recorded population differs from the package totals",
            )
            return describe(groups)
    return population(store, package["plan_id"], package["id"], progress)[0]


STORED = frozenset(("zip-store", "7z-copy"))


def stored_layout(store, package, namespace, codec, progress):
    """Price the actual seekable container and count its population in one walk."""
    require(codec in STORED, "CODEC", "Choose ZIP Store or 7z Copy")
    groups = {}
    files = logical = 0
    local = directory = 0
    streams = widths = names = 0
    with membership.ordered(store, package["plan_id"], package["id"]) as rows:
        for row in rows:
            if files % 256 == 0:
                progress.check()
            size = row["size"]
            name = namespace + "/" + store.observed_path(row)
            include(groups, size, row["class"], row["extension"], row["name"])
            files += 1
            logical += size
            if codec == "zip-store":
                # The seekable writer rewrites each header, so there is no
                # data descriptor. Python reserves local ZIP64 space early.
                width = len(name.encode("utf-8"))
                limit = zipfile.ZIP64_LIMIT
                wide = size >= limit or size * 1.05 > limit
                fields = (16 if size > limit else 0) + (8 if local > limit else 0)
                directory += 46 + width + (4 + fields if fields else 0)
                local += 30 + width + (20 if wide else 0) + size
            else:
                names += len(name.encode("utf-16-le")) + 2
                if size:
                    widths += len(seven.uint(size))
                    streams += 1
    require(
        files == package["file_count"] and logical == package["logical_bytes"],
        "MEASUREMENT",
        "Recorded membership differs from the package totals",
    )
    if codec == "zip-store":
        large = files > zipfile.ZIP_FILECOUNT_LIMIT or max(local, directory) > zipfile.ZIP64_LIMIT
        framing = local - logical + directory + 22 + (76 if large else 0)
    else:
        framing = seven.copy_framing(files, streams, names, widths)
    return describe(groups), {
        "forecast_encoded_bytes": logical + framing,
        "projected_data_bytes": logical,
        "assumed_framing_bytes": framing,
        "projected_framed_groups_bytes": 0,
        "recorded_layout": True,
    }


def population(store, plan_id, package_id, progress=None, *, slots=0):
    groups = {}
    candidates = {}
    with membership.composition(store, plan_id, package_id) as rows:
        for index, (node, size, category, extension, name) in enumerate(rows):
            if progress and index % 1024 == 0:
                progress.check()
            key = include(groups, size, category, extension, name)
            if not slots or not size:
                continue
            # Uniform bottom-k per band. Do not depend on query order, random()
            # or the host's hash seed. Only materialise chosen node records later.
            priority = int.from_bytes(
                hashlib.blake2b(node.to_bytes(8, "big"), digest_size=8).digest(), "big"
            )
            uniform, largest = candidates.setdefault(key, ([], []))
            _retain(uniform, (-priority, node, size), slots)
            _retain(largest, (size, node), slots)
    return describe(groups), candidates


def _retain(heap, item, slots):
    if len(heap) < slots:
        heapq.heappush(heap, item)
    elif item > heap[0]:
        heapq.heapreplace(heap, item)


def describe(groups):
    counts = {"text": 0, "compressed": 0, "unknown": 0}
    for key, group in groups.items():
        family = key.split("/")[0]
        category = {"structured": "text", "archive": "compressed"}.get(family, family)
        counts[category] += group["bytes"]
    total = sum(counts.values())
    dominant = max(counts, key=counts.get)
    bucket = "empty" if not total else dominant if counts[dominant] * 5 >= total * 4 else "mixed"
    return {
        "class": bucket,
        "class_bytes": counts,
        "groups": dict(sorted(groups.items())),
        "classification": "Filename-extension classes by logical bytes. Dominance requires 80%. Size bands start at 0, 64 KiB and 1 MiB.",
    }


def _shares(weights, limits, budget, minimum=1):
    """Proportional integer apportionment with saturation and redistribution."""
    shares = dict.fromkeys(weights, 0)
    remaining = min(budget, sum(limits.values()))
    # Reserve coverage before rounding. A huge first group could otherwise
    # consume all but one slot and silently starve the following groups.
    for key in weights:
        if remaining and limits[key]:
            shares[key] = min(remaining, limits[key], minimum)
            remaining -= shares[key]
    while remaining:
        active = [key for key in weights if shares[key] < limits[key]]
        total = sum(weights[key] for key in active)
        available = remaining
        for key in active:
            amount = min(
                remaining, limits[key] - shares[key], max(1, available * weights[key] // total)
            )
            remaining -= amount
            shares[key] += amount
    return shares


def _spread_regions(size, count):
    """Spread large partial reads over 42 windows, preserving the exact budget."""
    gap = size - count
    # Equal spacing can hit the same part of every record. Grow the
    # strata linearly from about 2/3 to 4/3 of the mean length. Applying
    # the same fractions to gaps and reads keeps local coverage balanced.
    parts = 41 if count >= gap else 40

    def point(i, total):
        return total * i * (2 * parts + i) // (3 * parts * parts)

    regions = []
    if count >= gap:
        # At least half covered. Centre a gap in each stratum and retain
        # both ends. Cumulative integer boundaries preserve the exact sum.
        pos = 0
        for i in range(parts):
            split = (point(i, count) + point(i + 1, count)) // 2
            end = split + point(i, gap)
            regions.append((pos, end - pos))
            pos = split + point(i + 1, gap)
        return regions + [(pos, size - pos)]

    # Lower coverage. Centre a read in each stratum between edge probes.
    edge = 4096
    inside = count - 2 * edge
    for i in range(parts):
        start = point(i, inside)
        skip = (point(i, gap) + point(i + 1, gap)) // 2
        regions.append((edge + start + skip, point(i + 1, inside) - start))
    return [(0, edge), *regions, (size - edge, edge)]


def _regions(size, count):
    # Joining a few bytes removed from the middle can disrupt a repeating
    # stream. Only drop a suffix when both the absolute and relative gaps
    # are tiny. A larger omission must still probe the end of the file.
    gap = size - count
    if count < 3 or (gap <= 64 and 100 * gap <= size):
        return [(0, count)]
    if count >= 7 * 32768 and stream_coverage(count, size):
        # Spread the omission across six gaps. Three regions can miss half
        # a concentrated block. Keep at least a 32 KiB run per sample so
        # short repeated records still have useful compression history.
        regions = []
        for i in range(7):
            start = count * i // 7
            length = count * (i + 1) // 7 - start
            regions.append((start + gap * i // 6, length))
        return regions
    if count >= 24576 and not stream_coverage(count, size):
        if count >= 16 * 1024**2 and 4 * count >= size:
            return _spread_regions(size, count)
        # Long blank headers/trailers and a repeated midpoint can hide the
        # entire payload. Cap the two probes and spread the rest over quarters.
        regions = [(0, 4096)]
        target = count - 8192
        for i in range(4):
            start = target * i // 4
            length = target * (i + 1) // 4 - start
            gap = (size - count) * (2 * i + 1) // 8
            regions.append((4096 + start + gap, length))
        return regions + [(size - 4096, 4096)]
    edge = count // 3
    middle = count - 2 * edge
    return [(0, edge), ((size - middle) // 2, middle), (size - edge, edge)]


LARGEST = " (largest)"


def _choose(groups, candidates, counts):
    """Include files larger than their share of one slot, then draw from the rest."""
    chosen = {}
    for key, count in counts.items():
        uniform, largest = candidates[key]
        group = groups[key]
        remaining = group["bytes"]
        certain = {}
        if group["files"] > count:
            for size, node in sorted(largest, reverse=True):
                slots = count - len(certain)
                # Always keep one slot for the rest when a split is possible.
                if slots == 1 or size * slots <= remaining:
                    break
                certain[node] = size
                remaining -= size
        if count == 1:
            size, node = max(largest)
            if size * 2 > remaining:
                chosen[key] = {node: size}
                continue
        if certain:
            # Keep this separate even if we can read a whole large file. Its
            # ratio should only apply to the bytes it actually represents.
            totals = dict(
                files=len(certain),
                bytes=sum(certain.values()),
                padding=sum((-n) % 512 for n in certain.values()),
            )
            groups[key + LARGEST] = totals
            chosen[key + LARGEST] = certain
            groups[key] = {k: group[k] - v for k, v in totals.items()}
        rest = {}
        for _, node, size in sorted(uniform, reverse=True):
            if node not in certain:
                rest[node] = size
            if len(rest) + len(certain) == count:
                break
        chosen[key] = rest
    return chosen


def same_population(sampled, basis):
    """Reconcile the optional sample subdivisions with the frozen offline totals."""
    if sampled == basis:
        return True
    if not isinstance(sampled, dict) or not isinstance(sampled.get("groups"), dict):
        return False
    groups = dict(sampled["groups"])
    for key in list(groups):
        if not key.endswith(LARGEST):
            continue
        base = key[: -len(LARGEST)]
        if base not in basis["groups"]:
            return False
        large = groups.pop(key)
        rest = groups.get(base)
        fields = {"files", "bytes", "padding"}
        for part in (large, rest):
            if (
                not isinstance(part, dict)
                or part.keys() != fields
                or any(type(v) is not int or v < 0 for v in part.values())
                or not part["files"]
                or not part["bytes"]
            ):
                return False
        groups[base] = {k: rest[k] + large[k] for k in fields}
    return dict(sampled, groups=groups) == basis


def record_sample(group, files, width):
    """Limit framed trials to a short run of small, same-sized records."""
    return (
        4 <= files
        and files < group["files"]
        and 4096 < width <= 24576
        and width * group["files"] == group["bytes"]
        and files * width <= 512 * 1024
    )


def select_files(store, plan_id, package_id, maximum, slots, progress, *, linked):
    """Cover each nonempty band, then favour bands holding more of the data."""
    basis, candidates = population(store, plan_id, package_id, progress, slots=slots)
    weights = {k: v["bytes"] for k, v in basis["groups"].items() if v["bytes"]}
    if not weights:
        return basis, {}
    slots = max(len(weights), slots)
    if linked and len(weights) == 1:
        # In a single uniform population, prefer whole records to splicing
        # unrelated edges together. Never sacrifice coverage of another band.
        key = next(iter(weights))
        group = basis["groups"][key]
        width = max(candidates[key][1])[0]
        count = min(slots, maximum // width)
        if not stream_coverage(maximum, group["bytes"]) and record_sample(group, count, width):
            slots = count
    counts = _shares(weights, {k: len(candidates[k][0]) for k in weights}, slots)
    return basis, _choose(basis["groups"], candidates, counts)


def sample_windows(store, basis, chosen, maximum, progress):
    """Share the byte budget among selected files after accounting for their names."""
    weights = {k: basis["groups"][k]["bytes"] for k in chosen}
    budgets = _shares(
        weights,
        {k: sum(files.values()) for k, files in chosen.items()},
        maximum,
        min(SAMPLE_PREFIX, maximum // (2 * len(weights))),
    )
    windows = []
    for key, files in chosen.items():
        for node, count in _shares(files, files, budgets[key]).items():
            if count:
                if progress:
                    progress.check()
                row = store.one("SELECT * FROM observed_nodes WHERE id=?", (node,))
                windows.append((dict(row, band=key), _regions(files[node], count)))
    return windows


LINKED = frozenset(("xz", "zstd", "gzip", "bzip2"))
GROWTH_CODECS = LINKED | {"7z-lzma2", "zip-deflate"}


def repeat_lengths(size, codec, level):
    """Keep the total diagnostic input within one MiB per recipe."""
    if codec == "bzip2":
        require(type(level) is int and 1 <= level <= 9, "MEASUREMENT", "Invalid block setting")
        block = min(size, 100000 * level)
        tail = size % block
        return [block, tail] if tail and block + tail <= 1048576 else [block]
    # Deflate reaches a steady rate only after its history window fills.
    return [262144, 524288] if size > 524288 else [size]


def _repeat_cost(size, codec, level, costs):
    lengths = repeat_lengths(size, codec, level)
    require(
        isinstance(costs, list)
        and len(costs) == len(lengths)
        and all(type(c) is int and 0 < c <= 2 * n + 1024 for c, n in zip(costs, lengths)),
        "MEASUREMENT",
        "Invalid repeated pattern costs",
    )
    if codec == "bzip2":
        blocks, tail = divmod(size, lengths[0])
        return blocks * costs[0] + (costs[-1] if tail else 0)
    if len(costs) == 1:
        return costs[0]
    growth = max(0, costs[1] - costs[0])
    return costs[1] + ((size - lengths[1]) * growth + lengths[0] - 1) // lengths[0]


def member_saving(group, trial, codec, level):
    """Charge startup once, then project the increase from a shorter PAX stream."""
    if "prefix_bytes" not in trial:
        return 0
    prefix, total = trial["prefix_bytes"], trial["framed_bytes"]
    files, seen = trial["files"], trial["input_bytes"]
    require(
        codec in LINKED
        and type(files) is int
        and files > 0
        and seen % files == 0
        and record_sample(group, files, seen // files)
        and type(prefix) is int
        and type(total) is int
        and 0 < prefix <= 1048576
        and 0 < total <= 1048576,
        "MEASUREMENT",
        "Invalid shared member evidence",
    )
    first = files // 2
    common = (files * prefix - first * total) // (files - first)
    if common <= 0 or total <= prefix:
        return 0
    growth = (group["files"] - files) * (total - prefix)
    model = total + (growth + files - first - 1) // (files - first)
    if codec == "bzip2":
        require(type(level) is int and 1 <= level <= 9, "MEASUREMENT", "Invalid block setting")
        block = 100000 * level
        if seen >= block:
            return 0
        model += ((group["bytes"] - 1) // block) * common
    return max(0, (group["files"] * total + files - 1) // files - model)


def growth_saving(group, trial, codec, level=None):
    """Test for common startup data across two independently encoded halves."""
    halves = trial.get("half_payload_bytes")
    costs = trial.get("repeat_costs")
    if halves is None and costs is None:
        return 0
    seen, total = trial["input_bytes"], trial["encoded_payload_bytes"]
    size = group["bytes"]
    require(
        codec in GROWTH_CODECS
        and group["files"] == trial["files"] == 1
        and 32768 <= seen <= 1048576
        and seen < size,
        "MEASUREMENT",
        "Invalid compression growth evidence",
    )
    linear = (size * total + seen - 1) // seen
    if costs is not None:
        require(
            halves is None
            and codec in ("gzip", "zip-deflate", "bzip2")
            and type(trial.get("period_bytes")) is int
            and 0 < trial["period_bytes"] <= seen // 2,
            "MEASUREMENT",
            "Invalid periodic sample evidence",
        )
        return max(0, linear - _repeat_cost(size, codec, level, costs))
    require(
        isinstance(halves, list)
        and len(halves) == 2
        and all(type(n) is int and 0 < n <= 2 * seen for n in halves),
        "MEASUREMENT",
        "Invalid compression growth evidence",
    )
    # If C(n) = fixed + rate*n, the independent halves pay fixed twice.
    # No adjustment for dissimilar halves or weak/no evidence of a fixed cost.
    common = sum(halves) - total
    if 3 * common < total or 4 * min(halves) < 3 * max(halves):
        return 0
    # Deflate can gain artificial matches when removing the gaps brings
    # distant data within its window. Require stronger evidence of reuse.
    # The inferred common cost must be at least twice the growth term.
    if codec in ("gzip", "zip-deflate") and 3 * common < 2 * total:
        return 0
    restarts = 0
    if codec == "bzip2":
        require(type(level) is int and 1 <= level <= 9, "MEASUREMENT", "Invalid block setting")
        # Charge startup per nominal block. Run-length encoding
        # can change the actual boundaries. Never extrapolate across a sample
        # that already spans this nominal size.
        block = 100000 * level
        if seen >= block:
            return 0
        restarts = (size - 1) // block
    growth = max(0, total - common)
    model = total + ((size - seen) * growth + seen - 1) // seen
    return max(0, linear - model - restarts * min(total, common))


def stream_coverage(seen, size):
    """Require at least nine observed bytes for each byte to extrapolate."""
    return 9 * size <= 10 * seen <= 10 * size


def stream_projection(length, seen, logical, *, container=False):
    """Price only the unread remainder at the observed ordered stream rate."""
    missing = logical - seen
    method = "complete_container" if container else "complete_tar"
    if missing:
        require(
            not container and seen > 0 and stream_coverage(seen, logical),
            "MEASUREMENT",
            "Insufficient ordered stream coverage",
        )
        method = "sampled_tar"
    extra = min(missing, (missing * length + seen // 2) // seen) if missing else 0
    return {
        "projection_method": method,
        "forecast_encoded_bytes": length + extra,
        "no_further_savings_bytes": length + missing,
        "linear_forecast_bytes": length + extra,
        "shared_history_adjustment_bytes": 0,
        "projected_framed_groups_bytes": length + extra,
        "projected_data_bytes": 0,
        "assumed_framing_bytes": 0,
    }


def project(basis, codec, dialect, trials=None, *, level=None):
    """Estimate the payload object only. No manifests, replicas, parity or capacity credit."""
    payload = framing = framed = exposure = startup = 0
    zipped = codec.startswith("zip-")
    seven = codec.startswith("7z-")
    for key, group in basis["groups"].items():
        size, files = group["bytes"], group["files"]
        trial = (trials or {}).get(key)
        if trial:
            # Sensitivity case: keep the observed ratio only on bytes actually
            # read and assume no further savings. Framing remains uncertain.
            seen = trial["input_bytes"]
            exposure += (size - seen) * max(0, seen - trial["encoded_payload_bytes"]) // seen
        if trial and "framed_bytes" in trial:
            saving = member_saving(group, trial, codec, level)
            startup += saving
            framed += (files * trial["framed_bytes"] + trial["files"] - 1) // trial[
                "files"
            ] - saving
            continue
        if not size or codec in ("none", "zip-store", "7z-copy"):
            payload += size
        elif trial:
            # Extrapolate each stratum by its population, not the fraction of
            # the review budget it won. Count ZIP headers separately.
            encoded = trial["encoded_payload_bytes"]
            sampled = trial["input_bytes"]
            saving = growth_saving(group, trial, codec, level)
            startup += saving
            payload += (size * encoded + sampled - 1) // sampled - saving
        else:
            # Explicit cold-start assumptions, not learned coefficients.
            # Do not invent differences between levels in the absence of data.
            family, width = key.split("/")
            percent = {"text": 50, "structured": 35}.get(family, 100)
            if width == "small" and percent < 100:
                percent += 10
            payload += (size * percent + 99) // 100
        if seven:
            name = trial["mean_path_bytes"] if trial else 128
            framing += files * (name + 18)
        elif zipped:
            # Local + central fixed headers and two copies of the path.
            name = trial["mean_path_bytes"] if trial else 64
            framing += files * (76 + 2 * name)
        elif codec == "none":
            framing += files * (1536 if dialect == "pax" else 512) + group["padding"]
        else:
            # Wrapper-dependent repetition, long paths and PAX records vary.
            framing += files * (64 if dialect == "pax" else 48)
    if seven:
        framing += 80
    elif zipped:
        framing += 22
    elif codec == "none":
        framing += 1024
        framing += (-(payload + framing)) % 10240
    elif payload or not framed:
        framing += 96
    return {
        "forecast_encoded_bytes": payload + framing + framed,
        **(
            {
                "no_further_savings_bytes": payload + framing + framed + startup + exposure,
                "linear_forecast_bytes": payload + framing + framed + startup,
                "shared_history_adjustment_bytes": startup,
            }
            if trials
            else {}
        ),
        "projected_framed_groups_bytes": framed,
        "projected_data_bytes": payload,
        "assumed_framing_bytes": framing,
    }


def similar(current, past):
    """At least half the logical bytes must overlap in the same type and size bands."""
    a = current["groups"]
    b = past.get("groups", {})
    first = sum(g["bytes"] for g in a.values())
    second = sum(g["bytes"] for g in b.values())
    return bool(
        first
        and second
        and 2
        * sum(min(a[key]["bytes"] * second, b[key]["bytes"] * first) for key in a.keys() & b.keys())
        >= first * second
    )


def sample_key(logical_id, namespace, dialect):
    from .util import digest

    # The logical digest includes the observation and every recorded path and
    # node fingerprint. Encoding-only revisions intentionally share this key.
    return "sample-" + digest([logical_id, namespace, dialect]) + "-"


def ranked_key(prefix, results, size, count, stamp):
    """Use the existing primary key to rank coverage and filter exact recipes."""
    # Preserve old IDs. Their zero padding gives minimum widths only.
    # Internal codec names and integer levels participate in recipe tokens.
    rank = (
        "W"
        if results[0].get("projection_method") in ("complete_tar", "complete_container")
        else "P"
    )
    recipes = "|".join(f"{row['codec']}.{row['level']}" for row in results)
    return f"{prefix}{rank}{size:08d}-{count:03d}-{stamp}|{recipes}|"


def saved_measurement(store, ident, *, optional=False):
    """Price one saved body before SQLite transfers it to Python."""
    row = store.one(
        f"SELECT id, CASE WHEN {sql_bytes('report')}<=? THEN report END AS report "
        "FROM measurements WHERE id=?",
        (resources.window().queue, ident),
    )
    if row is None and optional:
        return None
    require(row is not None, "MEASUREMENT", "Saved measurement is no longer available")
    require(
        row["report"] is not None,
        "MEASUREMENT_MEMORY",
        "Not enough memory to read a saved measurement. Free memory and retry.",
    )
    return row


def matching_samples(store, prefix, codec, level, progress=None):
    # Rank matching index keys before fetching a single report. Read the
    # byte and member counts numerically, including existing wider IDs.
    # SQLite positions start at one. The first byte-count digit follows W/P.
    def read(ident):
        if progress is not None:
            progress.check()
        return saved_measurement(store, ident)

    row = store.one(
        """SELECT id FROM measurements WHERE id GLOB ?1
            ORDER BY substr(id,?2,1) DESC,
                     CAST(substr(id,?3) AS INTEGER) DESC,
                     CAST(substr(id,?3+instr(substr(id,?3),'-')) AS INTEGER) DESC,
                     id DESC LIMIT 1""",
        (f"{prefix}[WP]*|{codec}.{level}|*", len(prefix) + 1, len(prefix) + 2),
    )
    if row:
        yield read(row["id"])
    # An ISO-date key has no recipe or coverage fields. Stream just those
    # older IDs until the caller has a complete match or the range ends.
    for (ident,) in store.db.execute(
        "SELECT id FROM measurements WHERE id GLOB ? ORDER BY id DESC",
        (prefix + "[0-9]*",),
    ):
        yield read(ident)
