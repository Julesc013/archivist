"""Typed workspace defaults, revision checks and immutable job argument resolution.

Safety rules remain operation invariants. This service only supplies defaults for
options that the corresponding operation already implements and validates.
"""

from __future__ import annotations

import copy
import json
import math
from dataclasses import asdict, dataclass
from typing import Any, Optional, Tuple

from . import compression, preservation
from .planning import (
    MAX_GROUP_DEPTH,
    SIZE_FIELDS,
    Policy,
    new_sizes,
    package_sizes,
    size_for_inventory,
)
from .util import MAX_AGGREGATE, canonical, digest, now, require, root_identity

DOCUMENT_KEY = "operational_settings_v1"
FORMAT = "ArchivistSettings/1"
PREFERENCE_KEYS = ("appearance", "view", "selected_plan", "selected_snapshot")
CONFIGURABLE_ACTIONS = frozenset(
    (
        "scan",
        "preflight_scan",
        "forecast",
        "preflight_plan",
        "plan",
        "build",
        "preflight_build",
        "staging_allocate",
        "staging_build",
        "preflight_staging_build",
        "restore",
        "preflight_restore",
        "collection_restore",
        "preflight_collection_restore",
    )
)


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str
    default: Any
    group: str
    description: str
    choices: Tuple[str, ...] = ()
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    unit: str = ""

    def validate(self, value):
        valid = {
            "boolean": type(value) is bool,
            "integer": type(value) is int,
            "number": type(value) is int or (type(value) is float and math.isfinite(value)),
            "string": isinstance(value, str) and "\x00" not in value and len(value) <= 4096,
            "choice": isinstance(value, str) and value in self.choices,
        }[self.kind]
        require(valid, "SETTINGS_VALUE", "Invalid setting value", key=self.key, kind=self.kind)
        if self.minimum is not None:
            require(value >= self.minimum, "SETTINGS_VALUE", "Setting is too small", key=self.key)
        if self.maximum is not None:
            require(value <= self.maximum, "SETTINGS_VALUE", "Setting is too large", key=self.key)


INDEX_OPTIONS = ("hash_files", "cache_fingerprints", "cache_extensions")

FIELDS = (
    Field(
        "defaults.scan.backend",
        "Acquisition backend",
        "choice",
        "filesystem",
        "Acquisition",
        "Filesystem traversal is the default on every OS. Everything and fallback require opt-in.",
        ("filesystem", "everything", "auto"),
    ),
    Field(
        "defaults.scan.hash_files",
        "Hash source contents during scan",
        "boolean",
        False,
        "Acquisition",
        "Reads every eligible file. Every archive build hashes its actual input regardless.",
    ),
    Field(
        "defaults.scan.cache_fingerprints",
        "Cache file metadata for repeated planning",
        "boolean",
        False,
        "Acquisition",
        "Keep a 32-byte metadata fingerprint per leaf. Otherwise derive it from saved fields when needed. This never reads file contents.",
    ),
    Field(
        "defaults.scan.cache_extensions",
        "Cache file extensions for type reports",
        "boolean",
        True,
        "Acquisition",
        "Save lowercase suffixes for faster type reports without reading file contents. Clear to derive them from saved names. Grouping is unchanged.",
    ),
    Field(
        "defaults.scan.cross_mounts",
        "Traverse mounted filesystems",
        "boolean",
        False,
        "Acquisition",
        "Filesystem traversal only; links and unsafe special files remain excluded.",
    ),
    Field(
        "defaults.scan.index_policy",
        "Everything coverage policy",
        "choice",
        "report",
        "Acquisition",
        "Report unproven index coverage, require completeness, or explicitly reconcile by filesystem traversal.",
        ("report", "require-complete", "reconcile"),
    ),
    Field(
        "tools.everything.executable",
        "Everything ES executable",
        "string",
        "",
        "Optional tools",
        "Full path to es.exe, or empty to discover it on PATH. Discovery never enables acquisition.",
    ),
    Field(
        "tools.everything.instance",
        "Everything instance",
        "string",
        "1.5a",
        "Optional tools",
        "The named running Everything instance; empty selects the unnamed instance.",
    ),
    Field(
        "resources.workspace_reserve",
        "Free space to keep for other work",
        "integer",
        0,
        "Resources",
        "Stop scanning or planning when observed free space reaches this threshold. Zero disables the extra margin. Other writers or a transaction may consume space between checks.",
        minimum=0,
        maximum=MAX_AGGREGATE,
        unit="bytes",
    ),
    Field(
        "defaults.scan.timeout",
        "Everything export timeout",
        "integer",
        1800,
        "Resources",
        "Maximum time allowed for one indexed export. A timeout stops the child process.",
        minimum=1,
        maximum=86400,
        unit="seconds",
    ),
    Field(
        "defaults.plan.minimum",
        "Minimum package size",
        "integer",
        None,
        "Planning",
        "Directory-first grouping threshold; the final remainder may be smaller.",
        minimum=0,
        maximum=Policy.maximum,
        unit="bytes",
    ),
    Field(
        "defaults.plan.target",
        "Target package size",
        "integer",
        None,
        "Planning",
        "Preferred logical package size; capacity checks also account for archive overhead.",
        minimum=0,
        maximum=Policy.maximum,
        unit="bytes",
    ),
    Field(
        "defaults.plan.maximum",
        "Maximum package size",
        "integer",
        None,
        "Planning",
        "Upper policy bound. Oversized individual files require explicit handling.",
        minimum=16384,
        maximum=Policy.maximum,
        unit="bytes",
    ),
    Field(
        "defaults.plan.codec",
        "Compression choice",
        "choice",
        Policy.codec,
        "Planning",
        "Zstandard is the default and requires zstd for building and recovery. ZIP and 7z support ordinary files. Auto uses recorded file types.",
        tuple(compression.PROFILES),
    ),
    Field(
        "defaults.plan.level",
        "Compression level",
        "integer",
        Policy.level,
        "Planning",
        "Gzip, bzip2, XZ, 7z LZMA2 and ZIP Deflate use 1–9. Zstandard uses 1–22. Levels 20–22 require extra memory. Zero means uncompressed.",
        minimum=0,
        maximum=22,
    ),
    Field(
        "defaults.plan.outer_depth",
        "Outer directory depth",
        "integer",
        Policy.outer_depth,
        "Planning",
        "Original folder levels outside each archive. The actual layout must fit the selected destination.",
        minimum=0,
        maximum=MAX_GROUP_DEPTH,
    ),
    Field(
        "defaults.plan.group_depth",
        "Prefer grouping at depth",
        "integer",
        Policy.group_depth,
        "Planning",
        "Zero groups automatically. Count folders below the source root. Archive limits and pooling still apply.",
        minimum=0,
        maximum=MAX_GROUP_DEPTH,
    ),
    Field(
        "defaults.plan.keep_whole",
        "Keep whole subtree threshold",
        "integer",
        Policy.keep_whole,
        "Planning",
        "Zero uses the planner's ordinary whole-subtree policy.",
        minimum=0,
        maximum=MAX_AGGREGATE,
        unit="bytes",
    ),
    Field(
        "defaults.plan.merge_below",
        "Merge small packages below",
        "integer",
        Policy.merge_below,
        "Planning",
        "Zero uses the minimum package size. Set both to zero to disable consolidation.",
        minimum=0,
        maximum=MAX_AGGREGATE,
        unit="bytes",
    ),
    Field(
        "defaults.plan.text_fraction",
        "Text fraction for automatic compression",
        "number",
        Policy.text_fraction,
        "Planning",
        "Heuristic fraction, from zero to one; not a measured compression ratio.",
        minimum=0,
        maximum=1,
    ),
    Field(
        "defaults.plan.text_minimum",
        "Minimum text bytes for automatic compression",
        "integer",
        Policy.text_minimum,
        "Planning",
        "Heuristic minimum before auto selects zstd.",
        minimum=0,
        maximum=MAX_AGGREGATE,
        unit="bytes",
    ),
    Field(
        "defaults.build.preservation",
        "Preservation profile",
        "choice",
        "logical-files-v1",
        "Build and preservation",
        "Explicit metadata profiles require their native APIs; unsupported or omitted metadata is reported.",
        preservation.PROFILES,
    ),
    Field(
        "defaults.restore.native_metadata",
        "Native metadata recovery",
        "choice",
        "native",
        "Recovery",
        "Apply native forks/ADS, export a portable representation, or explicitly discard them; a continuing collection keeps its recorded policy.",
        ("native", "portable", "discard"),
    ),
    Field(
        "defaults.build.parity_percent",
        "PAR2 redundancy",
        "integer",
        0,
        "Build and preservation",
        "Zero disables parity. Nonzero requires par2; preflight includes its extra space.",
        minimum=0,
        maximum=100,
        unit="percent",
    ),
    Field(
        "interface.appearance",
        "Appearance",
        "choice",
        "system",
        "Appearance",
        "System follows the browser's colour preference; light and dark are explicit choices.",
        ("system", "light", "dark"),
    ),
)
BY_KEY = {field.key: field for field in FIELDS}
PLAN_BYTES = frozenset(
    key.rsplit(".", 1)[1]
    for key, field in BY_KEY.items()
    if key.startswith("defaults.plan.") and field.unit == "bytes"
)


def schema():
    return {"format": FORMAT, "fields": [asdict(field) for field in FIELDS]}


def preferences(store):
    """Keep the existing presentation-preference API free of operational documents."""
    return {key: value for key, value in store.settings().items() if key in PREFERENCE_KEYS}


def _validate(overrides):
    require(isinstance(overrides, dict), "SETTINGS_VALUE", "Settings changes must be an object")
    for key, value in overrides.items():
        require(key in BY_KEY, "SETTINGS_KEY", "Unknown or nonconfigurable setting", key=key)
        BY_KEY[key].validate(value)
    values = {field.key: copy.deepcopy(field.default) for field in FIELDS}
    values.update(overrides)
    values["defaults.plan.codec"], values["defaults.plan.level"] = compression.recipe(
        values["defaults.plan.codec"], overrides.get("defaults.plan.level")
    )
    Policy(
        **package_sizes(
            {
                key.rsplit(".", 1)[1]: value
                for key, value in values.items()
                if key.startswith("defaults.plan.") and value is not None
            }
        )
    ).validate()
    return values


def _document(store):
    row = store.db.execute("SELECT value FROM settings WHERE key=?", (DOCUMENT_KEY,)).fetchone()
    if row is None:
        old = preferences(store)
        overrides = {"interface.appearance": old["appearance"]} if "appearance" in old else {}
        return {"format": FORMAT, "revision": 0, "overrides": overrides, "updated": None}
    document = json.loads(row[0])
    require(
        isinstance(document, dict) and document.get("format") == FORMAT,
        "SETTINGS_FORMAT",
        "Unsupported settings document",
    )
    require(
        type(document.get("revision")) is int and document["revision"] >= 0,
        "SETTINGS_FORMAT",
        "Invalid settings revision",
    )
    _validate(document.get("overrides"))
    return document


def read(store):
    document = _document(store)
    return {
        **document,
        "workspace": str(store.root),
        "values": _validate(document["overrides"]),
        "origins": {
            field.key: "workspace" if field.key in document["overrides"] else "default"
            for field in FIELDS
        },
    }


def _prepare(store, changes, expected_revision, reset):
    require(
        type(expected_revision) is int and expected_revision >= 0,
        "SETTINGS_REVISION",
        "Supply the settings revision you reviewed",
    )
    require(isinstance(changes, dict), "SETTINGS_VALUE", "Settings changes must be an object")
    require(
        isinstance(reset, (list, tuple)) and all(isinstance(key, str) for key in reset),
        "SETTINGS_KEY",
        "Reset keys must be a list",
    )
    current = _document(store)
    require(
        expected_revision == current["revision"],
        "SETTINGS_STALE",
        "Workspace settings changed; reload and review before saving",
        expected=expected_revision,
        actual=current["revision"],
    )
    overrides = dict(current["overrides"])
    for key in reset:
        require(key in BY_KEY, "SETTINGS_KEY", "Unknown setting", key=key)
        overrides.pop(key, None)
    if (
        "defaults.plan.codec" in changes or "defaults.plan.codec" in reset
    ) and "defaults.plan.level" not in changes:
        overrides.pop("defaults.plan.level", None)
    overrides.update(changes)
    return current, overrides, _validate(overrides)


def review_change(store, action, arguments):
    """Resolve exactly the same proposed settings document as the writer, without saving."""
    reset = action == "settings_reset"
    allowed = {"expected_revision", "keys" if reset else "changes"}
    require(set(arguments) <= allowed, "ARGUMENTS", "Unknown settings argument")
    keys = arguments.get("keys", list(BY_KEY)) if reset else ()
    changes = {} if reset else arguments.get("changes")
    prior, proposed, values = _prepare(store, changes, arguments.get("expected_revision"), keys)
    old = _validate(prior["overrides"])
    delta = [
        {
            "key": key,
            "label": BY_KEY[key].label,
            "before": old[key],
            "after": values[key],
            "origin": "workspace" if key in proposed else "default",
        }
        for key in BY_KEY
        if (key in prior["overrides"]) != (key in proposed) or old[key] != values[key]
    ]
    payload = {
        "operation": action,
        "arguments": arguments,
        "workspace": str(store.root),
        "workspace_identity": root_identity(store.root),
        "collection_id": store.one("SELECT value FROM meta WHERE key='collection_id'")["value"],
        "settings_revision": prior["revision"],
        "previous_digest": digest(prior["overrides"]),
        "changes": delta,
        "effect": "Change defaults for future operations in this workspace",
    }
    return {**payload, "approval": digest(payload)}


def _write_rows(store, values):
    """The application commits these rows with the enclosing operation receipt."""
    store.db.executemany(
        "INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        [(key, canonical(value).decode()) for key, value in values.items()],
    )


def save_preferences(store, changes):
    """Validate the entire batch before writing its presentation and revision rows."""
    values = dict(changes)
    for key, value in values.items():
        require(key in PREFERENCE_KEYS, "SETTING", "Unsupported preference")
        if key == "appearance":
            require(
                value in ("system", "light", "dark"),
                "APPEARANCE",
                "Choose system, light or dark",
            )
        elif key == "view":
            require(
                value in ("sources", "plan", "archive", "restore", "media", "settings", "jobs"),
                "VIEW",
                "Unknown view",
            )
        else:
            require(
                value is None or (isinstance(value, str) and len(value) < 128),
                "PREFERENCE",
                "Invalid selection",
            )
    if "appearance" in values:
        current = read(store)
        if current["values"]["interface.appearance"] != values["appearance"]:
            # The versioned update also mirrors appearance for preference readers.
            update(store, {"interface.appearance": values.pop("appearance")}, current["revision"])
    _write_rows(store, values)
    return preferences(store)


def update(store, changes, expected_revision, reset=()):
    current, overrides, values = _prepare(store, changes, expected_revision, reset)
    if overrides == current["overrides"]:
        return read(store)
    document = {
        "format": FORMAT,
        "revision": current["revision"] + 1,
        "overrides": overrides,
        "updated": now(),
    }
    writes = {DOCUMENT_KEY: document}
    if "interface.appearance" in changes or "interface.appearance" in reset:
        writes["appearance"] = values["interface.appearance"]
    _write_rows(store, writes)
    return read(store)


def resolve(store, action, arguments):
    """Resolve once; callers may persist this complete argument snapshot for a job."""
    result = resolve_document(read(store), action, arguments)
    args = result["arguments"]
    if action in ("plan", "preflight_plan") and args.get("snapshots"):
        args["policy"] = size_for_inventory(store, args["snapshots"], args["policy"])
    return result


def resolve_document(settings, action, arguments):
    """Resolve against an already observed document without opening any resource.

    Passive explanations use this same resolver with cached settings. The cache
    is explicitly not a live workspace observation or an execution approval.
    """
    require(isinstance(arguments, dict), "ARGUMENTS", "Operation arguments must be an object")
    result = copy.deepcopy(arguments)
    origins = {}

    def option(target, key, setting):
        if key in target and target[key] is not None:
            origins[setting] = "job"
        else:
            target[key] = copy.deepcopy(settings["values"][setting])
            origins[setting] = settings["origins"][setting]
        if target[key] is None and key in SIZE_FIELDS:
            del target[key]
            return
        BY_KEY[setting].validate(target[key])

    if action in ("scan", "preflight_scan", "plan", "preflight_plan"):
        option(result, "workspace_reserve", "resources.workspace_reserve")
    if action in ("scan", "preflight_scan"):
        for key in ("backend", *INDEX_OPTIONS, "cross_mounts", "timeout", "index_policy"):
            option(result, key, "defaults.scan." + key)
        option(result, "es", "tools.everything.executable")
        option(result, "instance", "tools.everything.instance")
    elif action == "forecast":
        for key in INDEX_OPTIONS:
            option(result, key, "defaults.scan." + key)
    elif action in ("plan", "preflight_plan"):
        policy = result.setdefault("policy", {})
        require(isinstance(policy, dict), "POLICY", "Plan policy must be an object")
        if (
            policy.get("codec") is not None
            and policy["codec"] != settings["values"]["defaults.plan.codec"]
            and policy.get("level") is None
        ):
            _, policy["level"] = compression.recipe(policy["codec"])
        for setting in BY_KEY:
            if setting.startswith("defaults.plan."):
                option(policy, setting.rsplit(".", 1)[1], setting)
        require(
            set(policy) <= set(Policy.__dataclass_fields__), "POLICY", "Unknown plan policy field"
        )
        policy["codec"], policy["level"] = compression.recipe(policy["codec"], policy["level"])
        Policy(**package_sizes(new_sizes(policy))).validate()
    elif action in (
        "build",
        "preflight_build",
        "staging_allocate",
        "staging_build",
        "preflight_staging_build",
    ):
        for key in ("preservation", "parity_percent"):
            option(result, key, "defaults.build." + key)
    elif action in (
        "restore",
        "preflight_restore",
        "collection_restore",
        "preflight_collection_restore",
    ):
        if not result.get("session"):
            option(result, "native_metadata", "defaults.restore.native_metadata")
    return {"arguments": result, "settings_revision": settings["revision"], "origins": origins}
