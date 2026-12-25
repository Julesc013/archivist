"""Read-only, count-based scenarios for direct acquisition and ordinary PAX work.

The reference observations and coefficient choices live in
docs/validation/3.0-beta.1-compact-runtime.md. No result grants write authority.
"""

from __future__ import annotations

import json

from . import owner_schema, settings, workspace_budget
from .util import MAX_AGGREGATE, require

FORMAT = "ArchivistResourceForecast/1"
MEGABYTE = 1_000_000
OWNERSHIP_ROW_ALLOWANCE = 28
MAX = (1 << 63) - 1
COUNT_KEYS = (
    "files",
    "directories",
    "logical_bytes",
    "name_bytes",
    "directory_name_bytes",
    "extension_bytes",
)
NUMBERS = (*COUNT_KEYS, "rate", "archive_bytes")
SELECTORS = ("snapshot_id", "plan_id", "build_id")
KEYS = (*NUMBERS, *SELECTORS, *settings.INDEX_OPTIONS, "ordinary")
NOTES = (
    "Screening estimates from warm Linux fixtures. Values can fall outside these scenarios.",
    "Disk shows additional logical data per step. Shared space, journals, logs, scratch, provider data, compression and actual allocation can change the result.",
    "RAM is a reference process high-water range, excluding the browser. Deep or wide trees, unusually long paths and concurrent work need separate checks.",
    "Times exclude tape positioning, network latency, retries and extra metadata providers.",
)


def _number(value, key, minimum=0, maximum=MAX):
    require(
        type(value) is int and minimum <= value <= maximum,
        "FORECAST_INPUT",
        f"Invalid {key.replace('_', ' ')}",
        minimum=minimum,
        maximum=maximum,
    )
    return value


def _mean(counts, key, fallback):
    # The implicit root has an empty component and would bias small trees.
    count = (
        max(0, counts["directories"] - 1) if key == "directory_name_bytes" else counts.get("files")
    )
    if count and key in counts:
        return (counts[key] + count - 1) // count
    return fallback


def _workload(store, values, notes, totals):
    refs = [key for key in SELECTORS if key in values]
    require(
        len(refs) + int("files" in values) == 1,
        "FORECAST_INPUT",
        "Provide one file count, scan, plan or complete build",
    )
    if not refs:
        n = _number(values["files"], "files")
        if values.get("ordinary"):
            if "directories" not in values:
                notes.append("Assumed no explicit directory entries in this archive.")
            values.setdefault("directories", 0)
            return "ordinary"
        if "directories" not in values:
            notes.append("Folder count assumed at one folder per 1,000 files plus the root.")
        if "name_bytes" not in values:
            notes.append("Assumed a 42-byte average filename component.")
        values.setdefault("directories", (n + 999) // 1000 + 1)
        return "manual"
    key = refs[0]
    require(
        store is not None
        and isinstance(values[key], str)
        and values[key]
        and not set(COUNT_KEYS).intersection(values)
        and not values.get("ordinary"),
        "FORECAST_INPUT",
        "Recorded inputs supply their own counts",
    )
    if key == "snapshot_id":
        record = store.need("snapshots", values[key])
        require(
            record["state"] in ("COMPLETE", "REVIEW"),
            "FORECAST_INPUT",
            "Choose a completed observation",
        )
        c = json.loads(record["counts"])
        # The summary has exact byte totals. Multiplying rounded means by
        # millions of entries would otherwise overcharge short suffixes.
        for field in ("file_name_bytes", "directory_name_bytes", "extension_bytes"):
            if field in c:
                totals[field] = _number(c[field], field)
        values.update(
            files=c["files"],
            directories=c["directories"],
            logical_bytes=c["observed_bytes"],
            name_bytes=_mean(c, "file_name_bytes", 42),
            directory_name_bytes=_mean(c, "directory_name_bytes", 24),
            extension_bytes=_mean(c, "extension_bytes", 3),
        )
        notes.append(
            "Rescan scenario uses all recorded files, including exclusions. Actual eligible data may be smaller."
        )
        if "directory_name_bytes" not in c and c["directories"] > 1:
            notes.append("Folder names were not measured. Assumed 24 bytes per component.")
        if record["backend"] != "filesystem":
            notes.append(
                "An index can omit entries. This models a new direct walk of the recorded population only."
            )
        return "snapshot"
    if key == "build_id":
        build = store.need("builds", values[key])
        require(
            build["state"] == "COMPLETE" and "archive_bytes" not in values,
            "FORECAST_INPUT",
            "Use a complete build without an archive size override",
        )
        detail = json.loads(build["detail"])
        if detail.get("archive_bytes") is not None:
            values["archive_bytes"] = detail["archive_bytes"]
            notes.append(
                "Recorded encoded bytes cover package payloads. Extra kit and sidecar space is estimated."
            )
        plan_id = build["plan_id"]
    else:
        plan_id = values[key]
    plan = store.need("plans", plan_id)
    c = json.loads(plan["counts"])
    require(
        c.get("exact_once") is True and plan["state"] in ("READY", "REVIEW"),
        "FORECAST_INPUT",
        "Choose a complete, unblocked plan",
    )
    values.update(files=c["files"], directories=c["directories"], logical_bytes=c["logical_bytes"])
    values["packages"] = _number(c["packages"], "packages")
    notes.append(
        "Full-plan totals. Use plan review for per-package limits and compression forecasts."
    )
    return "build" if key == "build_id" else "plan"


def _phase(key, title, seconds, control, output, ram, reads):
    return dict(
        operation=key,
        title=title,
        seconds=seconds,
        control_bytes=control,
        output_bytes=output,
        reference_rss_bytes=[v * MEGABYTE for v in ram] if ram else None,
        reads=reads,
    )


def _index_budget(values, totals):
    """Planning coefficients are calibrated allowances, not SQLite field widths."""
    n, d = values["files"], values["directories"]
    names = _number(values["name_bytes"], "name_bytes", 1, 1048576)
    folders = _number(values["directory_name_bytes"], "directory_name_bytes", 1, 1048576)
    suffix = _number(values["extension_bytes"], "extension_bytes", 0, 4194304)
    file_bytes = totals.get("file_name_bytes", n * names)
    folder_bytes = totals.get("directory_name_bytes", max(0, d - 1) * folders)
    suffix_bytes = totals.get("extension_bytes", n * suffix)

    def choice(key, title, amount):
        return dict(
            label=title, option=key, bytes=amount if values[key] else 0, enabled_bytes=amount
        )

    # Fit stored components and indexes separately. Round once over each
    # population, never via float or per name. Inputs can exceed 2**53.
    files = [
        dict(label="File records and index overhead", bytes=112 * n),
        dict(label="File names and lookup keys", bytes=(19 * file_bytes + 7) // 8),
        choice("cache_extensions", "Extension cache", suffix_bytes),
        choice("cache_fingerprints", "Metadata fingerprints", 34 * n),
        choice("hash_files", "SHA-256 evidence", 34 * n),
    ]
    file_cost = sum(row["bytes"] for row in files)
    parts = {
        "scan": files
        + [
            dict(label="Folder records and names", bytes=255 * d + (7 * folder_bytes + 1) // 2),
            dict(label="Workspace setup", bytes=500000),
        ],
        "plan": [
            dict(label="File membership", bytes=OWNERSHIP_ROW_ALLOWANCE * n),
            dict(label="Folder membership and names", bytes=360 * d + folder_bytes),
            dict(label="Package allowance", bytes=4096 * values.get("packages", 2)),
        ],
    }
    return parts, (file_cost + n - 1) // n if n else 0


def _membership_scenarios(files, closed):
    """Vary one assumption only. Fixed pages remain in the workspace allowance."""
    result = []
    for width in (owner_schema.MAX_SPAN, 128, 1):
        rows = (files + width - 1) // width
        settled = closed - (files - rows) * OWNERSHIP_ROW_ALLOWANCE
        result.append(
            dict(
                assumed_files_per_row=width,
                ownership_rows=rows,
                variable_membership_bytes=rows * OWNERSHIP_ROW_ALLOWANCE,
                settled_control_bytes=settled,
                working_allowance_bytes=5 * MEGABYTE + 2 * settled,
            )
        )
    return result


def _alternating_scenarios(files, closed):
    """Aligned circular assignment, full pages only, sparse tail charged as rows."""
    pages, tail = divmod(files, owner_schema.PAGE_SIZE)
    result = []
    for owners in (2, 8):
        masks = pages * owners
        # 28 B per indexed owner row plus a full mask and its checksum.
        # Apply an explicit occupancy assumption to the page component only.
        raw = masks * (OWNERSHIP_ROW_ALLOWANCE + owner_schema.PAGE_SIZE // 8 + 8)
        variable = (100 * raw + 69) // 70 + tail * OWNERSHIP_ROW_ALLOWANCE
        settled = closed - files * OWNERSHIP_ROW_ALLOWANCE + variable
        result.append(
            dict(
                alternating_owners=owners,
                bitmap_rows=masks,
                tail_rows=tail,
                assumed_occupancy_percent=70,
                variable_membership_bytes=variable,
                settled_control_bytes=settled,
                working_allowance_bytes=5 * MEGABYTE + 2 * settled,
            )
        )
    return result


def _scenario(values, scope, totals):
    n, d = values["files"], values["directories"]
    size = values.get("logical_bytes")
    names = _number(values.get("name_bytes", 42), "name_bytes", 1, 1048576)
    hashes, fp = values["hash_files"], values["cache_fingerprints"]
    steps = []
    # Effective throughput per whole step, including any mandatory readback.
    # The raw archive scenario counts three passes explicitly instead.
    rates = {}

    def duration(key, work, amount, slow=None, fast=None, factors=(0.8, 1.4)):
        if amount is None:
            return None
        if not amount:
            return [round(work * factor, 3) for factor in factors]
        pair = [values["rate"]] * 2 if "rate" in values else [slow * MEGABYTE, fast * MEGABYTE]
        rates[key] = pair
        return [
            round(work * factor + amount / rate, 3) for rate, factor in zip(reversed(pair), factors)
        ]

    count = n + d
    packages = values.get("packages", 2)
    archive = values.get("archive_bytes")
    if archive is None and size is not None:
        archive = size + 1536 * count + 10240 * packages
    retained = None if archive is None else archive + 200000 + 160 * count + 4096 * packages
    parts, unit, reads = {}, 0, None
    if scope in ("manual", "snapshot"):
        parts, unit = _index_budget(values, totals)
        scan = sum(item["bytes"] for item in parts["scan"])
        plan = sum(item["bytes"] for item in parts["plan"])
        extra_work = 115 * n / 1e6
        passes = (1 + int(hashes)) if n else 0
        reads = dict(
            payload_passes_through_build=passes,
            bytes_through_build=None if size is None else passes * size,
            archive_verify_source_bytes=0,
            extra_pass_bytes=size,
            extra_pass_seconds=duration("extra_pass", extra_work, size, 100, 700, (0.7, 1.4)),
            baseline="scan" if hashes else "build",
        )
        metadata = 0.02 + (n * (55 + max(0, names - 42) * 0.13) + d * 230) / 1e6
        if hashes:
            metadata += extra_work
        steps.append(
            _phase(
                "scan",
                "Scan",
                duration("scan", metadata, size if hashes else 0, 100, 700, (0.7, 1.4)),
                scan,
                0,
                (29, 62),
                "Metadata and all eligible contents" if hashes else "Filesystem metadata only",
            )
        )
        steps.append(
            _phase(
                "plan",
                "Plan",
                duration(
                    "plan", 0.016 + ((14 if fp else 19) * n + 105 * d) / 1e6, 0, factors=(0.7, 2.4)
                ),
                plan,
                0,
                (29, 62),
                "Inventory only",
            )
        )
    if scope == "ordinary":
        # The ordinary reader retains the listing and member handles. During
        # restore it also tracks the output identities and directory index.
        def reader_ram(low, high):
            return (28 + count * low // MEGABYTE, 43 + (count * high + MEGABYTE - 1) // MEGABYTE)

        # An ordinary archive restore reads the selected data during live
        # review and extraction, then independently reads back the output.
        steps.append(
            _phase(
                "archive_verify",
                "Check archive",
                duration("archive_verify", 0.01 + 0.000055 * count, size, 350, 1250, (0.5, 2.0)),
                None,
                0,
                reader_ram(900, 2300),
                "Listing and one content pass",
            )
        )
        steps.append(
            _phase(
                "archive_restore",
                "Restore archive",
                duration(
                    "archive_restore",
                    0.06 + 0.0027 * count,
                    3 * size if size is not None else None,
                    250,
                    850,
                    (0.7, 3.0),
                ),
                None,
                size,
                reader_ram(1100, 2800),
                "Review, extraction and output readback",
            )
        )
    else:
        if scope != "build":
            steps.append(
                _phase(
                    "build",
                    "Stage",
                    duration("build", 0.05 + 0.00062 * count, size, 75, 185),
                    None,
                    retained,
                    (37, 60),
                    "One source pass, staging and readback",
                )
            )
        steps.append(
            _phase(
                "copy",
                "Copy + readback",
                duration("copy", 0.04 + 0.00024 * count, retained, 100, 300),
                None,
                retained,
                (37, 60),
                "Staged set and replica, no source",
            )
        )
        steps.append(
            _phase(
                "verify",
                "Verify again",
                duration("verify", 0.02 + 0.0002 * count, size, 300, 700),
                None,
                0,
                (37, 60),
                "One additional decoded pass",
            )
        )
        steps.append(
            _phase(
                "restore",
                "Restore",
                duration("restore", 0.08 + 0.0022 * count, size, 75, 225),
                None,
                size,
                (37, 60),
                "Replica, new files and readback",
            )
        )
    return steps, unit, parts, rates, reads


def evaluate(store, arguments, progress=None):
    """Only consult fixed-size recorded summaries, never enumerate the tree or the archive."""
    require(
        isinstance(arguments, dict) and set(arguments) <= set(KEYS),
        "FORECAST_INPUT",
        "Unknown forecast option",
    )
    values = {k: v for k, v in arguments.items() if v is not None}
    notes = list(NOTES)
    for key in settings.INDEX_OPTIONS:
        values.setdefault(key, settings.BY_KEY["defaults.scan." + key].default)
        require(type(values[key]) is bool, "FORECAST_INPUT", "Use true or false", option=key)
    require(type(values.get("ordinary", False)) is bool, "FORECAST_INPUT", "Invalid archive choice")
    totals = {}
    scope = _workload(store, values, notes, totals)
    for key in NUMBERS:
        if key in values:
            maximum = MAX_AGGREGATE if key in ("logical_bytes", "archive_bytes") else MAX
            _number(values[key], key, 1 if key == "rate" else 0, maximum)
    if any(values.get(key, 0) > MAX for key in ("logical_bytes", "archive_bytes")):
        notes.append(
            "Aggregate forecast only. A single workspace, medium or reader may require smaller collections."
        )
    if values["files"] == 0:
        require(not values.get("logical_bytes"), "FORECAST_INPUT", "Zero files cannot contain data")
        values["logical_bytes"] = 0
    if scope in ("manual", "snapshot"):
        if "directory_name_bytes" not in values and values["directories"] > 1:
            notes.append("Assumed a 24-byte average folder name component.")
        values.setdefault("directory_name_bytes", 24)
        values.setdefault("name_bytes", 42)
        values.setdefault("extension_bytes", min(3, values["name_bytes"]))
        if values["cache_extensions"] and "extension_bytes" not in totals:
            notes.append(
                f"Using {values['extension_bytes']} suffix bytes per file on average, including files with no suffix."
            )
        if totals:
            notes.append(
                "Using recorded name and suffix totals where available. Means are rounded up for display."
            )
        notes.append(
            "Fresh schema 10 workspace and one plan. The space check assumes one ownership row per file. Grouping scenarios vary only the file membership. Alternating assignments assume complete aligned 512-ID pages at 70% occupancy and a sparse tail. Fixed pages, folder and package costs stay in the baseline. Extra revisions, backups and unusually many packages can need more space."
        )
        if values["files"] > 100000 or values["directories"] > 10001:
            notes.append(
                "Storage extrapolates beyond the compact workspace calibration. Check a smaller representative tree first."
            )
    if "logical_bytes" not in values:
        notes.append("Add logical bytes for content times, staging and restore space.")
    if (
        values["files"] > 1000000
        or values["directories"] > 100001
        or values.get("directory_name_bytes", 0) > 180
        or values.get("name_bytes", 0) > 240
    ):
        notes.append(
            "Outside the measured acquisition population. Check a representative smaller tree first."
        )
    if scope == "ordinary":
        from .foreign_archive import MAX_ENTRIES, MAX_LOGICAL_BYTES

        entries = values["files"] + values["directories"]
        require(
            entries <= MAX_ENTRIES and values.get("logical_bytes", 0) <= MAX_LOGICAL_BYTES,
            "FORECAST_LIMIT",
            "This scenario exceeds the ordinary reader's entry or logical byte limit",
            maximum_entries=MAX_ENTRIES,
            maximum_logical_bytes=MAX_LOGICAL_BYTES,
        )
        notes.append(
            "Whole unwrapped TAR or ZIP. Short-name fixtures only. Review, extraction and readback are included. Each restored file incurs a separate flush. Even empty files require filesystem space."
        )
        if entries > 20000:
            notes.append(
                "Outside the measured restore population. Reader metadata and path budgets can reject an archive even within the count limit."
            )
    elif scope in ("manual", "snapshot"):
        notes.append("Assumes a direct filesystem walk and plain PAX on mounted storage.")
    projection = None
    if scope == "plan" and "archive_bytes" not in values:
        from .analytics import plan_projection

        projection = plan_projection(store, values["plan_id"], progress)
        require(
            all(values[key] == projection[key] for key in ("files", "packages", "logical_bytes")),
            "PLAN_CHANGED",
            "Plan totals differ from the saved package rows",
        )
        values["archive_bytes"] = projection["archive_projection_bytes"]
        notes.append(
            "Copy volume uses projected archive sizes. Staging allowance includes estimated manifests, receipts and set overhead before optional preservation, parity and reserves. Codec time is uncalibrated. Only a build review checks space."
        )
    steps, unit, parts, rates, reads = _scenario(values, scope, totals)
    report = dict(
        format=FORMAT,
        scope=scope,
        inputs=values,
        steps=steps,
        notes=notes,
        effective_bytes_per_second=rates,
        grants_approval=False,
    )
    if projection is not None:
        report["compression"] = projection
    if scope in ("manual", "snapshot"):
        # WAL space is workload-sensitive. Display headroom separately from
        # settled forecasts. This allowance cannot replace free-space checks.
        closed = sum(item["bytes"] for group in parts.values() for item in group)
        peak = 5 * MEGABYTE + 2 * closed
        report.update(
            source_reads=reads,
            index_breakdown=parts,
            membership_scenarios=_membership_scenarios(values["files"], closed),
            alternating_scenarios=_alternating_scenarios(values["files"], closed),
            file_row_budget_bytes=unit,
            settled_control_bytes=closed,
            working_allowance_bytes=peak,
            source_content_bytes=values.get("logical_bytes") if values["hash_files"] else 0,
        )
        if store is not None:
            reserve = settings.read(store)["values"]["resources.workspace_reserve"]
            try:
                free = workspace_budget.available(store.root)
            except OSError:
                notes.append("Could not inspect free space on the control volume.")
            else:
                report.update(
                    free_bytes=free,
                    reserve_bytes=reserve,
                    allowance_exceeds_free=peak + reserve >= free,
                )
                if peak + reserve >= free:
                    notes.insert(
                        0,
                        "Estimated working space plus reserve reaches or exceeds available control storage.",
                    )
    return report
