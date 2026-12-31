"""Map reviewed operations to their exact temporary filesystem write authority."""

from __future__ import annotations

from pathlib import Path

from . import handoff, intent_files, sealed_copy, source_media, write_access
from .operations import PLAN_CHANGES, SETTINGS_WRITES, SOURCE_WRITES
from .recovery import path_is_within
from .util import Problem, digest, disjoint, no_links, require, sizes

NEW_APPROVALS = frozenset(
    (
        *SOURCE_WRITES,
        *SETTINGS_WRITES,
        *PLAN_CHANGES,
        "compare_source",
        "sample",
        "destination",
        "export",
        "export_inventory",
        "export_review",
        "export_diagnostics",
        "export_intent",
        "handoff_export",
        "sealed_copy_manifest",
        "import",
    )
)


def protected_paths(store, action, arguments, raw=None):
    roots = set(store.source_roots())
    if raw and raw.get("memory_project"):
        roots.add(raw["memory_project"]["root"])
    if (
        action == "snapshot_remove"
        and raw
        and raw.get("operation") == "filesystem_snapshot_remove"
        and raw.get("id") == arguments.get("snapshot_id")
        and not raw.get("already_removed")
    ):
        # The verified lifecycle review names an owned derived snapshot whose
        # explicit removal is the requested effect. Its original source remains
        # protected. No other operation can obtain this cleanup exception.
        owned = Path(raw["path"])
        roots = {root for root in roots if not path_is_within(Path(root), owned)}
    if action == "export_intent":
        intent = intent_files.validate(store, arguments.get("intent"))
        roots.update(protected_paths(store, intent["action"], intent["arguments"]))
        roots.update(intent["protected_sources"])
    if action == "handoff_bind":
        roots.update(str(no_links(Path(item["root"]))) for item in arguments["bindings"]["sources"])
        roots.update(
            str(no_links(Path(item["root"]))) for item in arguments["bindings"]["protection"]
        )
        roots.add(str(no_links(Path(arguments["input"]))))
    # These inputs must stay readable without acquiring destination authority.
    for key in ("bundle", "image", "source"):
        value = arguments.get(key)
        if isinstance(value, str) and value:
            roots.add(str(no_links(Path(value), missing_ok=True)))
    if action in ("scan", "import_efu", "bind", "export_inventory", "export") and arguments.get(
        "root"
    ):
        # EFU's foreign root is logical evidence, not a host pathname.
        if action != "import_efu":
            roots.add(str(no_links(Path(arguments["root"]), missing_ok=True)))
    for value in arguments.get("bundles", []):
        roots.add(str(no_links(Path(value), missing_ok=True)))
    if action in ("import", "migrate", "import_efu", "archive_restore") and arguments.get("input"):
        roots.add(str(no_links(Path(arguments["input"]), missing_ok=True)))
    if raw and action == "batch_copy":
        for item in raw["items"]:
            source = item.get("source_evidence", {})
            if source.get("path"):
                roots.add(source["path"])
            if source.get("root"):
                roots.add(source["root"])
    return sorted(roots)


def output_review(store, action, arguments, progress, *, retained=None):
    require(
        action in NEW_APPROVALS - {*SOURCE_WRITES, *SETTINGS_WRITES, "destination", *PLAN_CHANGES},
        "ACTION",
        "Unknown output review",
    )
    if action == "import":
        key = "project" if retained is not None else "input"
        require(
            set(arguments) == {key, "output"}
            and isinstance(arguments[key], str)
            and arguments[key],
            "IMPORT_INPUT",
            "Choose a project file or the current in-memory plan and a new workspace",
        )
    if action == "export" or (action == "import" and retained is not None):
        source_media.require_transfer_supported(store.root)
    require(
        isinstance(arguments.get("output"), str) and arguments["output"],
        "WRITE_TARGET",
        "Choose an explicit output path",
    )
    target = no_links(Path(arguments["output"]), missing_ok=True)
    require(
        not target.exists(),
        "WRITE_TARGET_EXISTS",
        "Choose a new output; existing files are retained",
        path=str(target),
    )
    require(
        disjoint(target, store.root),
        "WRITE_TARGET_OVERLAP",
        "Output must be separate from the control workspace",
    )
    protected = protected_paths(store, action, arguments)
    if retained is not None:
        protected.append(retained["root"])
    for table, column in (("builds", "path"), ("replicas", "path"), ("destinations", "path")):
        protected.extend(row[column] for row in store.rows("SELECT " + column + " FROM " + table))
    for value in protected:
        progress.check()
        require(
            disjoint(target, Path(value)),
            "WRITE_TARGET_OVERLAP",
            "Output must be separate from recorded source and archive locations, including offline media",
            protected=value,
        )
    if action == "export_intent":
        require(target.parent.is_dir(), "INTENT_TARGET", "Choose an existing output parent")
    value = {
        "operation": action,
        "output": str(target),
        "arguments": arguments,
        "effect": "Create a new reviewed output and its owned working files; existing output is never replaced",
    }
    if action == "export":
        from .evidence import PROJECT_FORMAT

        value["project_format"] = PROJECT_FORMAT
        value["effect"] = (
            "Save a checked AP2 project copy. Source files and archives stay in place."
        )
    memory_only = arguments.get("no_disk_scratch", False)
    if action == "export" and "no_disk_scratch" in arguments:
        require(
            type(memory_only) is bool
            and (not memory_only or callable(getattr(store.db, "serialize", None))),
            "RAM_IMAGE",
            "SQLite serialization is required to avoid an uncompressed scratch image",
        )
    if retained is not None:
        require(
            arguments.get("project") == retained["project"],
            "RAM_STALE",
            "Review the current proposal",
        )
        value["memory_project"] = retained
        if action == "import":
            value["effect"] = (
                "Copy this in-memory scan and all proposals into a new workspace. "
                "The original project stays open. Reconnect the source before building."
            )
        elif action == "export":
            require(
                set(arguments) - {"no_disk_scratch"} == {"project", "output"},
                "RAM_OPTIONS",
                "Select only a RAM proposal and output",
            )
            from .evidence import save_space

            # The reviewed policy (including any prohibition on scratch) is stable.
            # Current pressure can change the estimate between review and save.
            approval = digest(value)
            value["save_space"] = save_space(store.db, retained["database_bytes"], memory_only)
            value["effect"] = "Save this scan and its proposals. " + value["save_space"]["note"]
            return {**value, "approval": approval}
        else:
            from . import survey

            require(
                set(arguments) <= {"project", "output", "depth", "mix", "queue_bytes"}
                and "depth" in arguments,
                "SUMMARY_OPTIONS",
                "Choose the RAM project and a summary depth",
            )
            survey.options(
                dict(
                    {k: v for k, v in arguments.items() if k not in ("project", "output")},
                    snapshot_id=retained["scan"],
                )
            )
            value["effect"] = (
                "Export a compressed non-executable summary from the RAM scan without reading the original files."
            )
        return {**value, "approval": digest(value)}
    if action == "import":
        source = no_links(Path(arguments["input"]))
        from .evidence import project_review

        value["source_identity"], length = project_review(source)
        value["database_bytes"] = length
        value["effect"] = (
            f"Check this project and expand {sizes(length)} into a new workspace. "
            "Allow additional disk space for journal and history. Reconnect sources before building."
        )
    if action == "export" and "root" in arguments:
        from . import trial
        from .util import root_identity

        require(
            "retain" not in arguments or arguments["retain"] is True,
            "RAM_OPTIONS",
            "Request retention explicitly",
        )
        root, limit, queue, policy = trial.options(
            store,
            {
                k: v
                for k, v in arguments.items()
                if k not in ("output", "no_disk_scratch", "retain")
            },
        )
        value.update(
            source_identity=root_identity(root),
            # Live estimates are advisory, never part of an approval digest.
            limit_per_database=arguments.get("ram_budget", "auto"),
            queue_bytes=arguments.get("queue_bytes", "auto"),
            policy=policy,
            effect="Scan live metadata and save this RAM project using additional memory for the database image. No uncompressed scratch database will be created."
            if memory_only
            else "Scan live metadata and save just this RAM scan and plan in a new compressed project. A temporary database may be needed on approved scratch storage. The control project keeps job history.",
        )
        if arguments.get("retain"):
            value["effect"] += " Keep the project open in RAM after saving."
    elif action == "export":
        require(set(arguments) == {"output"}, "RAM_OPTIONS", "Supply a root for a RAM project")
    if action == "export_inventory":
        if "depth" in arguments:
            from . import survey

            survey.options({k: v for k, v in arguments.items() if k != "output"})
            value["effect"] = (
                "Create a compressed, non-executable inventory summary. The project keeps operation history."
            )
            if "root" in arguments:
                from .util import root_identity

                root = no_links(Path(arguments["root"]))
                require(
                    root.is_dir() and disjoint(root, store.root),
                    "SOURCE_WORKSPACE",
                    "Choose a directory outside the control workspace",
                )
                value["source_identity"] = root_identity(root)
            else:
                value["fingerprint"] = store.need("snapshots", arguments["snapshot_id"])[
                    "fingerprint"
                ]
        else:
            require(
                set(arguments) == {"snapshot_id", "output"},
                "SUMMARY_OPTIONS",
                "Supply --depth for a reduced inventory report",
            )
    if action == "sealed_copy_manifest":
        require(target.parent.is_dir(), "SEALED_COPY_TARGET", "Choose an existing export parent")
        value["closure"] = sealed_copy.review(arguments["bundle"], progress)
    if action == "handoff_export":
        header, receipt = handoff.review_export(
            store,
            arguments["plan_id"],
            progress,
            arguments.get("criteria"),
            arguments.get("preservation", "logical-files-v1"),
            arguments.get("parity_percent", 0),
            arguments.get("accept_exclusions", False),
        )
        require(target.parent.is_dir(), "HANDOFF_TARGET", "Choose an existing export parent")
        value.update(
            {
                "handoff": header,
                "selection": receipt,
                "contains_payload": False,
                "execution_approved": False,
            }
        )
    approved = digest(value)
    if action == "export" and "root" in arguments:
        value.update(limit_per_database=limit, queue_bytes=queue)
    return {**value, "approval": approved}


def access_review(store, action, arguments, raw):
    targets = []

    def directory(path, role, *, siblings=(), create=False):
        targets.append(
            {
                "path": str(path),
                "role": role,
                "kind": "directory",
                "sibling_prefixes": list(siblings),
                "create_parents": create,
            }
        )

    def file(path, role="export", create=False):
        path = Path(path)
        targets.append(
            {
                "path": str(path),
                "role": role,
                "kind": "file",
                "sibling_prefixes": ["." + path.name + ".partial-", path.name + ".partial-"],
                "create_parents": create,
            }
        )

    if action == "destination":
        directory(arguments["path"], "destination", create=True)
    elif action == "build":
        directory(arguments["output"], "staging", create=True)
        targets.append(
            {"path": raw["staging_location"]["path"], "role": "staging", "kind": "probe"}
        )
    elif action == "staging_build":
        for placement in raw["placements"]:
            if placement.get("build_packages"):
                directory(placement["output"], "staging", create=True)
                targets.append(
                    {
                        "path": placement["build_review"]["staging_location"]["path"],
                        "role": "staging",
                        "kind": "probe",
                    }
                )
    elif action == "copy":
        directory(store.need("destinations", arguments["destination"])["path"], "replica")
    elif action == "batch_copy":
        for item in raw["items"]:
            if item["state"] == "READY" and item.get("mode") == "copy":
                directory(store.need("destinations", item["destination_id"])["path"], "replica")
    elif action in ("restore", "archive_restore"):
        output = Path(raw["output"])
        directory(
            output,
            "restore",
            siblings=("." + output.name + ".partial-", ".archivist-storage-check-"),
        )
    elif action == "collection_restore":
        directory(raw["output"], "restore", siblings=(".archivist-storage-check-",))
        session = Path(raw["session"])
        directory(session, "recovery-state", siblings=(session.name + ".initializing-",))
    elif action in ("rebind_build", "rebase_rebind"):
        directory(raw["path"], "staging")
    elif action == "staging_retire":
        for key in ("original_path", "quarantine_path", "journal_path"):
            target = Path(raw[key])
            directory(
                target,
                "retention",
                siblings=(target.name + ".initializing-",) if key == "journal_path" else (),
            )
    elif action == "snapshot_create":
        directory(raw["output"], "snapshot")
    elif action == "snapshot_remove":
        if not raw["already_removed"]:
            directory(raw["container"], "snapshot")
    elif action == "replica_finalize":
        directory(Path(raw["path"]).parent.parent, "replica")
    elif action == "transport_write":
        for volume in raw["volumes"]:
            if volume["groups"]:
                directory(volume["path"], "transport")
    elif action in ("transport_read", "tape_capture"):
        directory(arguments["output"], "transport")
    elif action == "tape_write":
        targets.append({"path": arguments["device"], "role": "tape-write", "kind": "device"})
    elif action == "import":
        output = Path(arguments["output"])
        directory(output, "import", siblings=("." + output.name + ".partial-",), create=True)
    elif action in (
        "export",
        "export_inventory",
        "export_review",
        "export_diagnostics",
        "export_intent",
        "handoff_export",
        "sealed_copy_manifest",
        "history_compact",
    ):
        file(arguments["output"], create=action in ("export", "export_inventory"))
    elif action not in (
        *SOURCE_WRITES,
        *SETTINGS_WRITES,
        *PLAN_CHANGES,
        "replica_verify",
        "compare_source",
        "sample",
        "destination_repair",
        "source_media_update",
        "handoff_bind",
    ):
        require(
            False, "WRITE_POLICY", "No write policy is defined for this operation", action=action
        )

    # Several batch items can share one medium. Review that root only once.
    targets = list(
        {
            (str(Path(item["path"]).absolute()), item["role"], item["kind"]): item
            for item in targets
        }.values()
    )
    for target in targets:
        if target["kind"] in ("device", "probe"):
            continue
        for source in protected_paths(store, action, arguments, raw):
            require(
                disjoint(Path(target["path"]), Path(source)),
                "WRITE_SOURCE",
                "A source or archive input cannot receive write authority",
                source=source,
            )
    return write_access.review_targets(
        targets, source_media_policy=source_media.binding(store.root)
    )


def storage_fields(review):
    """Compare the reviewed observation without logging paths or probing again."""
    return {key: digest(value) for key, value in review["storage_binding"].items()}


def require_approval(supplied, expected, review, message, **detail):
    if supplied == expected:
        return
    if review.get("operation") == "build":
        detail["current_storage_fields"] = storage_fields(review)
        pool = review["storage_inspection"].get("allocation_pool") or {}
        detail["current_pool_issues"] = pool.get("issues", [])
    raise Problem(
        "APPROVAL", message, current_approval_components=review.get("approval_components"), **detail
    )


def approval(raw, access):
    if "ordinary_binding" in raw:
        # Pass the independent reader proof through to its own transaction.
        return (
            raw["approval"]
            + "."
            + digest({"operation": raw["ordinary_binding"], "write_access": access["approval"]})
        )
    binding = {"operation": raw["approval"], "write_access": access["approval"]}
    if "catalogue_bindings" in raw:
        binding["catalogues"] = raw["catalogue_bindings"]
    return digest(binding)


def public_review(store, action, arguments, raw):
    access = access_review(store, action, arguments, raw)
    # A queued export logs its own operation. Page growth is advisory, outside
    # the stable permission for this exact workspace, output and scratch area.
    # The writer rechecks the limit before backup and on the completed image.
    if action == "export" and "root" not in arguments and "project" not in arguments:
        from .evidence import database_bytes, save_space

        space = save_space(store.db, database_bytes(store.db), False, disk_workspace=True)
        raw = {**raw, "save_space": space}
    return {
        **raw,
        "approval": approval(raw, access),
        "write_targets": access["targets"],
        "default_media_access": "READ_ONLY",
        "write_authority_lifetime": "THIS_OPERATION_ONLY",
        "os_read_only_changed": False,
        "source_protection": access["source_media_policy"]["policy"],
    }
