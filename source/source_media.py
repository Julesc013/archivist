"""Explicit source-volume preservation, checked before control or media writes.

The bounded sidecar can be read before opening SQLite or creating workspace
locks. A permanent presence marker precedes the first policy, so interruption
or later deletion cannot silently turn a designated medium into a folder-only
source. Existing archives and evidence formats are unchanged.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat

from . import resources, source_media_native
from .util import Problem, atomic_json, canonical, digest, fsync_dir, is_link, no_links, require

FORMAT = "ArchivistSourceMediaPolicy/1"
FILENAME = "source-media-policy.json"
MARKER = "source-media-policy.required"
MARKER_BYTES = b"ArchivistSourceMediaPolicyRequired/1\n"


def empty():
    return {
        "format": FORMAT,
        "revision": 0,
        "assignments": [],
        "scope": "OBSERVED_VOLUME_AND_BACKING",
        "os_read_only_changed": False,
    }


def _admit_policy(size, *, fresh=False):
    # Use the same budget for stored bytes and the canonical file we would publish.
    # A refusal must leave the entire protection policy in force.
    allowance = min(resources.ADDRESSABLE - 1, resources.window(fresh=fresh).queue)
    require(
        size <= allowance,
        "SOURCE_MEDIA_MEMORY",
        "Free memory before reopening the complete source-media policy. Keep both policy files.",
        requested=size,
        allowance=allowance,
    )


def validate(value):
    require(
        isinstance(value, dict) and set(value) == set(empty()) and value.get("format") == FORMAT,
        "SOURCE_MEDIA_POLICY",
        "Unsupported source-media policy",
    )
    require(
        type(value.get("revision")) is int and value["revision"] >= 0,
        "SOURCE_MEDIA_POLICY",
        "Invalid source-media policy revision",
    )
    require(
        value.get("scope") == "OBSERVED_VOLUME_AND_BACKING"
        and value.get("os_read_only_changed") is False,
        "SOURCE_MEDIA_POLICY",
        "Unsupported source-media protection scope",
    )
    assignments = value.get("assignments")
    require(
        isinstance(assignments, list),
        "SOURCE_MEDIA_POLICY",
        "Source-media assignments must be a list",
    )
    roots = set()
    for item in assignments:
        require(
            isinstance(item, dict) and set(item) == {"root", "identity"},
            "SOURCE_MEDIA_POLICY",
            "Invalid source-media assignment",
        )
        root, identity = item.get("root"), item.get("identity")
        require(
            isinstance(root, str)
            and root
            and "\0" not in root
            and Path(root).is_absolute()
            and root not in roots,
            "SOURCE_MEDIA_POLICY",
            "Invalid or duplicate protected source root",
        )
        roots.add(root)
        require(
            isinstance(identity, dict)
            and set(identity)
            == {"platform", "volume", "backing", "pool", "driver", "kind", "node"},
            "SOURCE_MEDIA_POLICY",
            "Invalid recorded media identity",
        )
        require(
            all(
                isinstance(identity.get(key), str) and 0 < len(identity[key]) <= 4096
                for key in ("platform", "volume", "driver", "kind")
            ),
            "SOURCE_MEDIA_POLICY",
            "Missing media identity",
        )
        require(
            identity["kind"] == "filesystem" and isinstance(identity["node"], dict),
            "SOURCE_MEDIA_POLICY",
            "Only explicit filesystem roots may be designated here",
        )
        require(
            identity["pool"] is None
            or isinstance(identity["pool"], str)
            and 0 < len(identity["pool"]) <= 4096,
            "SOURCE_MEDIA_POLICY",
            "Invalid pool identity",
        )
        backing = identity.get("backing")
        require(
            isinstance(backing, list)
            and 1 <= len(backing) <= source_media_native.MAX_DOMAINS
            and all(isinstance(item, str) and 0 < len(item) <= 4096 for item in backing)
            and len(backing) == len(set(backing)),
            "SOURCE_MEDIA_POLICY",
            "Missing or unbounded backing identity",
        )
    encoded = canonical(value)
    _admit_policy(len(encoded) + 1)  # atomic_json terminates its document with LF.
    return json.loads(encoded)


def _fingerprint(path):
    try:
        value = path.lstat()
    except FileNotFoundError:
        return None
    require(
        not is_link(value) and stat.S_ISREG(value.st_mode) and value.st_nlink == 1,
        "SOURCE_MEDIA_POLICY",
        "Policy files must be ordinary single-link files",
        path=str(path),
    )
    return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)


def _bytes(path, maximum=None):
    before = _fingerprint(path)
    require(
        before is not None and (maximum is None or before[2] <= maximum),
        "SOURCE_MEDIA_POLICY",
        "Missing or oversized source-media policy file",
        path=str(path),
    )
    size = before[2]
    if maximum is None:
        _admit_policy(size, fresh=True)
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        require(
            (opened.st_dev, opened.st_ino) == before[:2],
            "SOURCE_MEDIA_CHANGED",
            "Source-media policy changed while opening",
        )
        value = stream.read(size + 1)
    require(
        len(value) == size and _fingerprint(path) == before,
        "SOURCE_MEDIA_CHANGED",
        "Source-media policy changed while reading",
    )
    return value


def _unique(pairs):
    value = {}
    for key, item in pairs:
        require(key not in value, "SOURCE_MEDIA_POLICY", "Duplicate source-media policy key")
        value[key] = item
    return value


def read(workspace):
    root = no_links(Path(workspace), missing_ok=True)
    marker, path = root / MARKER, root / FILENAME
    marker_identity, identity = _fingerprint(marker), _fingerprint(path)
    if marker_identity is None and identity is None:
        return empty()
    require(
        marker_identity is not None and identity is not None,
        "SOURCE_MEDIA_POLICY",
        "Source-media policy is incomplete or missing. Restore the recorded policy; missing files cannot disable protection.",
    )
    require(
        _bytes(marker, len(MARKER_BYTES)) == MARKER_BYTES,
        "SOURCE_MEDIA_POLICY",
        "Invalid source-media presence marker",
    )
    try:
        value = json.loads(_bytes(path), object_pairs_hook=_unique)
        return validate(value)
    except MemoryError as exc:
        raise Problem("SOURCE_MEDIA_MEMORY", "Free memory and reopen the complete policy") from exc
    except (ValueError, RecursionError) as exc:
        raise Problem("SOURCE_MEDIA_POLICY", "Malformed source-media policy") from exc


def watch(workspace):
    root = no_links(Path(workspace), missing_ok=True)
    return {
        "workspace": str(root),
        "marker": _fingerprint(root / MARKER),
        "policy": _fingerprint(root / FILENAME),
    }


def check_watch(expected):
    require(
        watch(expected["workspace"]) == expected,
        "SOURCE_MEDIA_CHANGED",
        "Source-media policy changed during this operation; stop and obtain a current review",
    )


def binding(workspace, policy=None, *, pending=False):
    root = no_links(Path(workspace), missing_ok=True)
    document = read(root) if policy is None else validate(policy)
    return {"workspace": str(root), "policy": document, "pending_initial": bool(pending)}


def validate_binding(value):
    require(
        isinstance(value, dict)
        and set(value) == {"workspace", "policy", "pending_initial"}
        and isinstance(value.get("workspace"), str)
        and Path(value["workspace"]).is_absolute()
        and type(value.get("pending_initial")) is bool,
        "SOURCE_MEDIA_POLICY",
        "Invalid bound source-media policy",
    )
    validate(value["policy"])
    current = read(value["workspace"])
    require(
        current == value["policy"]
        or value["pending_initial"]
        and current == empty()
        and watch(value["workspace"])["marker"] is None,
        "SOURCE_MEDIA_CHANGED",
        "Source-media policy changed; obtain a current review",
    )
    return watch(value["workspace"])


def current_assignments(policy):
    document = validate(policy)
    for item in document["assignments"]:
        root = no_links(Path(item["root"]), missing_ok=True)
        require(
            root.is_dir(),
            "SOURCE_MEDIA_UNKNOWN",
            "A designated source root is unavailable; reattach it before reviewing writes",
            source=item["root"],
        )
        observed = source_media_native.observe(root)
        require(
            observed == item["identity"],
            "SOURCE_MEDIA_CHANGED",
            "A protected source volume or backing identity changed; obtain a current explicit designation",
            source=item["root"],
        )
    return document["assignments"]


def _domains(identity):
    yield "volume", identity["volume"]
    if identity["pool"]:
        yield "pool", identity["pool"]
    for name in identity["backing"]:
        yield "backing", name


def require_targets(targets, policy, *, recheck_sources=True):
    assignments = (
        current_assignments(policy) if recheck_sources else validate(policy)["assignments"]
    )
    if not assignments:
        return
    # The index lives for one review. Keep the first assignment in policy
    # order when multiple sources share a disk or capacity pool.
    platform = assignments[0]["identity"]["platform"]
    unknown = "Cross-host source-media identities need current reassignment"
    owners = {}
    for position, item in enumerate(assignments):
        protected = item["identity"]
        require(protected["platform"] == platform, "SOURCE_MEDIA_UNKNOWN", unknown)
        for domain in _domains(protected):
            owners.setdefault(domain, position)
    checked = set()
    for target in targets:
        path, device = target["path"], target.get("kind") == "device"
        key = (path, device)
        if key in checked:
            continue
        observed = source_media_native.observe(path, device=device)
        require(observed["platform"] == platform, "SOURCE_MEDIA_UNKNOWN", unknown)
        conflict = min((owners[d] for d in _domains(observed) if d in owners), default=None)
        if conflict is not None:
            raise Problem(
                "SOURCE_MEDIA_PROTECTED",
                "Every writable role is denied on designated source media and its observed shared backing or pool",
                source=assignments[conflict]["root"],
                target=path,
                role=target.get("role"),
            )
        checked.add(key)


def _roots(roots):
    require(
        isinstance(roots, (list, tuple))
        and all(isinstance(root, str) and root and "\0" not in root for root in roots),
        "SOURCE_MEDIA_POLICY",
        "Choose an explicit list of protected source directories",
    )
    resolved = [str(no_links(Path(root))) for root in roots]
    require(
        len(set(resolved)) == len(resolved),
        "SOURCE_MEDIA_POLICY",
        "Duplicate protected source directory",
    )
    return sorted(resolved)


def proposed(workspace, roots, expected_revision):
    current = read(workspace)
    require(
        type(expected_revision) is int and expected_revision == current["revision"],
        "SOURCE_MEDIA_STALE",
        "Source-media policy changed; reload before changing assignments",
    )
    assignments = []
    for root in _roots(roots):
        require(
            Path(root).is_dir(),
            "SOURCE_MEDIA_UNKNOWN",
            "Designate an existing source directory",
            source=root,
        )
        assignments.append({"root": root, "identity": source_media_native.observe(root)})
    if assignments == current["assignments"]:
        return current
    value = {**empty(), "revision": current["revision"] + 1, "assignments": assignments}
    require_targets([{"path": str(workspace), "role": "workspace"}], value)
    return validate(value)


def bootstrap(workspace, protected_sources=None):
    current = read(workspace)
    if protected_sources is None:
        return binding(workspace, current)
    roots = _roots(protected_sources)
    # Repeated invocation carries designations forward, never clears or silently
    # replaces an existing policy through a workspace-opening flag.
    if current != empty():
        require(
            roots == sorted(item["root"] for item in current["assignments"]),
            "SOURCE_MEDIA_STALE",
            "Workspace opening cannot replace source-media assignments; use the explicitly reviewed policy operation",
        )
        return binding(workspace, current)
    value = proposed(workspace, roots, current["revision"])
    return binding(workspace, value, pending=value != current)


def _persist(workspace, policy):
    from . import write_access

    with write_access.source_policy_publication(workspace):
        _persist_control(workspace, policy)


def _persist_control(workspace, policy):
    root = no_links(Path(workspace))
    # Check the whole replacement before the first durable change.
    policy = validate(policy)
    marker = root / MARKER
    if _fingerprint(marker) is None:
        # This durable marker must precede the policy, including on first use.
        # An interruption in between causes a fail-closed startup, never a reset.
        with marker.open("xb") as stream:
            stream.write(MARKER_BYTES)
            stream.flush()
            os.fsync(stream.fileno())
        fsync_dir(root)
    else:
        require(
            _bytes(marker, len(MARKER_BYTES)) == MARKER_BYTES,
            "SOURCE_MEDIA_POLICY",
            "Invalid source-media presence marker",
        )
    atomic_json(root / FILENAME, policy)
    require(
        read(root) == policy,
        "SOURCE_MEDIA_CHANGED",
        "Published source-media policy did not read back",
    )


def persist_initial(bound):
    if bound["pending_initial"]:
        validate_binding(bound)
        _persist(bound["workspace"], bound["policy"])


def review_update(workspace, roots, expected_revision):
    value = proposed(workspace, roots, expected_revision)
    result = {
        "operation": "source_media_update",
        "workspace": str(no_links(Path(workspace))),
        "expected_revision": expected_revision,
        "policy": value,
        "effect": "Explicitly replace source-media designations in the approved control workspace; no source mount or hardware protection is changed",
    }
    return {**result, "approval": digest(result)}


def update(workspace, roots, expected_revision, approval):
    review = review_update(workspace, roots, expected_revision)
    require(
        isinstance(approval, str) and approval == review["approval"],
        "APPROVAL",
        "Source-media assignments changed; review and approve again",
    )
    if review["policy"] != read(workspace):
        _persist(workspace, review["policy"])
        from . import write_access

        write_access.refresh_source_policy_watch(workspace)
    return read(workspace)


def require_transfer_supported(workspace):
    require(
        not read(workspace)["assignments"],
        "SOURCE_MEDIA_TRANSFER",
        "Full-workspace transfer with source-media designations is not implemented. The transfer cannot silently omit protection. Keep this workspace and transfer sealed archives or non-authorizing inventory/review exports instead.",
    )
