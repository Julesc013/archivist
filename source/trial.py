"""One disposable exact filesystem observation and plan, with an optional checked save."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from copy import deepcopy
from pathlib import Path
import json
import threading
import sqlite3

from . import evidence, inventory, planning, ram_recovery, resources, survey
from .operations import PLAN_PREFIX, temporary_ref as temporary_ref
from .schema import database_bytes
from .store import Store
from .survey import HEAD_BYTES
from .util import Problem, canonical, disjoint, no_links, require, root_identity, uid


def _label(args):
    label = args.get("label", "Archive plan")
    require(
        isinstance(label, str) and 0 < len(label) <= 4096 and "\0" not in label,
        "PLAN_LABEL",
        "Enter a plan name",
    )
    return label


def options(control, args):
    require(
        isinstance(args, dict)
        and set(args) <= {"root", "label", "policy", "ram_budget", "queue_bytes", "cross_mounts"}
        and isinstance(args.get("root"), str)
        and args["root"]
        and "\0" not in args["root"]
        and type(args.get("cross_mounts", False)) is bool,
        "RAM_OPTIONS",
        "Choose one mounted folder and valid planning options",
    )
    _label(args)
    budget = resources.window(fresh=True)
    limit = args.get("ram_budget", budget.database)
    queue = args.get("queue_bytes", budget.queue)
    require(
        resources.fits_database(limit),
        "RAM_LIMIT",
        "Specify an addressable SQLite page allowance in bytes",
    )
    require(
        resources.fits_queue(queue),
        "RAM_LIMIT",
        "Specify a positive, addressable path queue size",
    )
    policy = planning.resolve_policy(args.get("policy"), fresh=True).record()
    for name in planning.SIZE_FIELDS:
        if name not in (args.get("policy") or {}):
            policy.pop(name, None)
    root = no_links(Path(args["root"]))
    require(root.is_dir(), "SOURCE_DIR", "Source must be a directory")
    require(
        control is None or disjoint(root, control.root),
        "SOURCE_WORKSPACE",
        "Choose a source outside the control workspace",
    )
    return root, limit, queue, policy


def preview(store, plan, policy):
    rows = []
    used = 0
    for record in store.db.execute(
        "SELECT id,kind,anchor,codec,level,file_count,dir_count,logical_bytes,estimated_bytes,reason "
        "FROM packages WHERE plan_id=? ORDER BY estimated_bytes DESC,id LIMIT 100",
        (plan["id"],),
    ):
        row = dict(record)
        used += len(canonical(row))
        if used > HEAD_BYTES:
            break
        rows.append(row)
    return {
        "grouping": policy.describe_groups(rows),
        "packages": rows,
        "truncated": plan["counts"]["packages"] > len(rows),
        "planning_bytes": sum(
            row[0]
            for row in store.db.execute(
                "SELECT estimated_bytes FROM packages WHERE plan_id=?", (plan["id"],)
            )
        ),
    }


def _proposal(store, args, scan, policy, progress):
    return planning.create_plan(
        store,
        [scan["snapshot_id"]],
        progress,
        label=_label(args),
        policy=policy.record(),
        commit=False,
    )


def _plan(store, args, scan, queue, policy, progress):
    return _result(store, scan, _proposal(store, args, scan, policy, progress), queue, policy)


def _result(store, scan, plan, queue, policy):
    return {
        "format": "ArchivistTrial/1",
        "scope": "One exact in-memory scan and plan. Only a saved project can be reopened.",
        "scan": scan,
        "plan": plan,
        "state": plan["state"],
        "saved": False,
        "database_bytes": database_bytes(store.db),
        "limit_per_database": store.memory_limit,
        "queue_bytes": queue,
        "payload_bytes_read": 0,
        **preview(store, plan, policy),
    }


@contextmanager
def _capacity(limit):
    try:
        yield
    except MemoryError as exc:
        raise Problem(
            "RAM_LIMIT",
            "Allocation failed. Free memory, reduce the working allowance or choose a disk workspace.",
        ) from exc
    except sqlite3.OperationalError as exc:
        if (
            getattr(exc, "sqlite_errorcode", None) == getattr(sqlite3, "SQLITE_FULL", 13)
            or "database or disk is full" in str(exc).lower()
        ):
            raise Problem(
                "RAM_LIMIT",
                "SQLite capacity reached. Increase the RAM allowance or use a disk workspace.",
                limit_per_database=limit,
            ) from exc
        raise


def run(control, args, progress, *, output=None, checked_source=None, retain=None):
    memory_only = args.get("no_disk_scratch", False)
    if output is not None:
        args = {k: v for k, v in args.items() if k != "no_disk_scratch"}
    root, limit, queue, policy = options(control, args)
    identity = root_identity(root)
    if output is not None:
        require(
            control is not None and checked_source == identity,
            "SOURCE_CHANGED",
            "Source changed after save approval",
        )
    with _capacity(limit), ExitStack() as lifetime:
        progress.check()
        store = lifetime.enter_context(Store.in_memory(limit, serialised=retain is not None))
        with progress.sqlite(store.db):
            scan = inventory.scan_filesystem(
                store,
                root,
                None,
                progress,
                cross_mounts=args.get("cross_mounts", False),
                queue_bytes=queue,
            )
            require(
                root_identity(no_links(root)) == identity,
                "SOURCE_CHANGED",
                "Source changed during the scan",
            )
            with store.db:
                resolved = planning.size_for_inventory(store, [scan["snapshot_id"]], policy)
                result = _plan(
                    store, args, scan, queue, planning.resolve_policy(resolved), progress
                )
                progress.check()
            if output is not None:
                require(
                    root_identity(no_links(root)) == checked_source,
                    "SOURCE_CHANGED",
                    "Source changed before export",
                )
        if retain is not None:
            # Transfer the complete private project before trying the separate
            # disk write. The session lock covers both steps. A failed save
            # must leave the observation available without advertising a copy.
            result = retain.install(store, result)
            lifetime.pop_all()
            if output is not None:
                retain.save_locked(control, output, progress, memory_only)
                result = deepcopy(retain.latest)
        elif output is not None:
            with progress.sqlite(store.db):
                result["export"] = evidence.export_workspace(
                    store, output, progress, control_root=control.root, memory_only=memory_only
                )
                result["saved"] = True
        return result


class Session:
    """One process-local project. Serialize all SQLite users, including desktop workers."""

    def __init__(self):
        self.lock = threading.Lock()
        self.store = self.latest = None

    @contextmanager
    def _locked(self):
        require(
            self.lock.acquire(False), "RAM_BUSY", "Wait for the current RAM operation to finish"
        )
        try:
            yield
        finally:
            try:
                if self.store is not None:
                    self.store.release_caches()
            finally:
                self.lock.release()

    def _check(self, project):
        require(
            self.latest is not None and self.latest["project"] == project,
            "RAM_STALE",
            "Reopen the current RAM project. This proposal is stale or the session ended.",
        )

    def describe(self, store, result):
        value = dict(
            result,
            project=result["plan"]["id"],
            retained=True,
            scope="Retained in this process. Save before closing. Replanning keeps previous proposals.",
            proposals=store.one("SELECT COUNT(*) n FROM plans")["n"],
        )
        if value.get("recovered"):
            # Even the unchanged base must reject buttons/approvals in an old tab.
            value["project"] = uid("ram")
        value["plan_ref"] = PLAN_PREFIX + value["project"]
        return value

    def install(self, store, result):
        value = self.describe(store, result)
        self.latest = deepcopy(value)
        self.store = store
        return value

    def status(self):
        """Report the current proposal without waiting for SQLite or copying its preview."""
        if not self.lock.acquire(False):
            return {"state": "busy"}
        try:
            if self.latest is None:
                return {"state": "empty"}
            status = {
                "state": "saved" if self.latest["saved"] else "unsaved",
                "project": self.latest["project"],
                "proposals": self.latest["proposals"],
            }
            # Only a measurement can advance the image independently of
            # the plan. Keep the usual task heartbeat small and compatible.
            if self.latest["plan_ref"] != PLAN_PREFIX + self.latest["project"]:
                status["plan_ref"] = self.latest["plan_ref"]
            return status
        finally:
            self.lock.release()

    def current(self, control):
        with self._locked():
            if self.latest is None:
                return {"retained": False}
            return deepcopy(ram_recovery.confirmed(control, self.latest))

    def has_checkpoint(self):
        with self._locked():
            return bool(self.latest and self.latest.get("checkpoint"))

    def _empty(self):
        require(
            self.store is None,
            "RAM_ACTIVE",
            "Close the current RAM project before starting another one",
        )

    def scan_save(self, control, args, p):
        options = {
            k: v for k, v in args.items() if k not in ("output", "_checked_source", "retain")
        }
        save = dict(output=args["output"], checked_source=args["_checked_source"])
        if "retain" not in args:
            return run(control, options, p, **save)
        with self._locked():
            self._empty()
            return run(control, options, p, retain=self, **save)

    def _recover(self, control, args, p):
        require(
            set(args) <= {"recover_job", "retain", "ram_budget"}
            and type(args.get("ram_budget", 0)) is int,
            "RAM_OPTIONS",
            "Select one recorded job and an optional RAM allowance",
        )
        base, receipt, changes = ram_recovery.history(control, args["recover_job"], p)
        tip = changes.tip
        limit = args.get("ram_budget", resources.window(fresh=True).database)
        with _capacity(limit), ExitStack() as lifetime:
            store = lifetime.enter_context(ram_recovery.open_saved(receipt, limit, p))
            with p.sqlite(store.db), ExitStack() as replay:
                ram_recovery.validate(store, base, p)
                scan = inventory.scan_receipt(store.need("snapshots", base["snapshot"]))
                replay.enter_context(ram_recovery.replay_frames(store, scan, changes))
                row, policy, counts = planning.validate_plan(store, base["plan"], p)
                require(
                    scan["fingerprint"] == base["inventory"]
                    and row["fingerprint"] == base["fingerprint"]
                    and row["label"] == base["label"]
                    and json.loads(row["counts"]) == counts,
                    "RAM_HISTORY",
                    "Saved inventory or plan differs from the recovery record",
                )
                plan = dict(
                    row,
                    policy=policy.record(),
                    counts=counts,
                    provenance=json.loads(row["provenance"]),
                )
                if store.replay_frames is not None:
                    store.replay_frames.seal(counts["files"])
                # Build in an unpublished connection. A failed or cancelled step
                # drops the entire candidate, including earlier replayed proposals.
                for mark, settings in changes:
                    p.check()
                    with store.db:
                        if "measurement" in mark:
                            # The completed report has already been checked against
                            # the local job. Never repeat the original source read.
                            from . import sampling

                            sampling.remember(store, plan["id"], settings)
                        elif "revision" in mark:
                            action, edit = settings
                            inputs = dict(edit, plan_id=plan["id"])
                            if action == "revert":
                                inputs["target_plan_id"] = plan["parent_plan"]
                            planning.review_change(
                                store, action, inputs, p, session=(control, mark["job"])
                            )
                            plan = planning.apply_revision(store, action, inputs, p, commit=False)
                            policy = planning.Policy(**plan["policy"]).validate()
                        else:
                            policy = planning.resolve_policy(settings)
                            plan = _proposal(store, mark, scan, policy, p)
                        require(
                            plan["fingerprint"] == mark["fingerprint"]
                            and plan["label"] == mark["label"],
                            "RAM_REPLAY",
                            "The planner could not reproduce a recorded proposal. Open an earlier save.",
                            job=mark["job"],
                        )
                result = _result(store, scan, plan, resources.window(fresh=True).queue, policy)
                result.update(saved=not changes, export=receipt, checkpoint=tip, recovered=True)
                p.check()
            value = self.install(store, result)
            lifetime.pop_all()
            return value

    def plan(self, control, args, p):
        if not {"project", "retain", "recover_job"}.intersection(args):
            return run(control, args, p)
        with self._locked():
            if "project" in args:
                self._check(args["project"])
                require(
                    set(args) <= {"project", "policy", "label"}
                    and isinstance(args.get("policy"), dict),
                    "RAM_OPTIONS",
                    "Replan using only a policy and optional plan name",
                )
                prior = self.latest["plan"]["policy"]
                require(
                    not prior.get("locked_packages"),
                    "PACKAGE_LOCKED",
                    "Unlock protected groups before replacing the grouping.",
                )
                values = {**prior, **args["policy"]}
                if "codec" in args["policy"] and "level" not in args["policy"]:
                    values.pop("level", None)
                policy = planning.resolve_policy(values)
                with _capacity(self.store.memory_limit), p.sqlite(self.store.db):
                    p.check()
                    # Keep the proposal invisible until its preview and detached
                    # client response are both ready. Roll back on a late stop.
                    with self.store.db:
                        result = _plan(
                            self.store,
                            args,
                            self.latest["scan"],
                            self.latest["queue_bytes"],
                            policy,
                            p,
                        )
                        retained, response = self._receipt(control, result, p)
                    self.latest = retained
                    return response
            require(args.get("retain") is True, "RAM_OPTIONS", "Request retention explicitly")
            self._empty()
            if "recover_job" in args:
                return self._recover(control, args, p)
            return run(control, {k: v for k, v in args.items() if k != "retain"}, p, retain=self)

    def _receipt(self, control, result, p, revision=None):
        retained = self.describe(self.store, result)
        prior = ram_recovery.confirmed(control, self.latest)
        ram_recovery.record(retained, p, prior, revision=deepcopy(revision))
        response = deepcopy(retained)
        p.check()
        return retained, response

    @contextmanager
    def access_plan(self, reference, p):
        """Resolve an opaque, current-tab reference only while the session is held."""
        with self._locked():
            require(
                self.latest is not None and self.latest["plan_ref"] == reference,
                "RAM_STALE",
                "Reopen the current temporary plan.",
            )
            with _capacity(self.store.memory_limit), p.sqlite(self.store.db):
                p.check()
                yield self.store, self.latest["plan"]

    def measure(self, control, args, p):
        """Keep the plan stable and retire approvals for the previous project image."""
        from . import sampling

        with self.access_plan(args["plan_id"], p) as (store, plan):
            with store.db:
                report = sampling.apply(
                    store,
                    dict(args, plan_id=plan["id"]),
                    p,
                    commit=False,
                    session=(control, args["plan_id"], self.latest["project"]),
                )
                prior = ram_recovery.confirmed(control, self.latest)
                value = dict(
                    self.latest,
                    project=uid("ram"),
                    saved=False,
                    database_bytes=database_bytes(store.db),
                )
                for field in ("export", "recovered", "revision"):
                    value.pop(field, None)
                report.update(project=value["project"], plan_ref=value["plan_ref"])
                ram_recovery.record(value, p, prior, measurement=report)
                for key in ("checkpoint", "recovery_limit", "recovery_gap"):
                    if key in value:
                        report[key] = deepcopy(value[key])
                p.check()
            self.latest = value
            return report

    def revise(self, control, action, args, p):
        with self.access_plan(args["plan_id"], p) as (store, parent):
            edit = {k: v for k, v in args.items() if k not in ("plan_id", "target_plan_id")}
            with store.db:
                plan = planning.apply_revision(
                    store, action, dict(args, plan_id=parent["id"]), p, commit=False
                )
                policy = planning.Policy(**plan["policy"]).validate()
                result = _result(
                    store, self.latest["scan"], plan, self.latest["queue_bytes"], policy
                )
                retained, response = self._receipt(control, result, p, (action, edit))
            self.latest = retained
            return response

    def binding(self, project):
        with self._locked():
            self._check(project)
            info = self.latest
            return dict(
                project=project,
                root=self.store.need("sources", info["scan"]["source_id"])["root"],
                scan=info["scan"]["snapshot_id"],
                fingerprint=info["plan"]["fingerprint"],
                proposals=info["proposals"],
                database_bytes=info["database_bytes"],
            )

    def save_locked(self, control, output, p, memory_only):
        try:
            with p.sqlite(self.store.db):
                result = evidence.export_workspace(
                    self.store, output, p, control_root=control.root, memory_only=memory_only
                )
        except (Problem, OSError, sqlite3.Error, MemoryError) as exc:
            # Keep the primary error and cancellation state in the job record.
            # Even after publication a final flush can fail. Never promise that
            # the destination is empty or reuse it automatically.
            detail = dict(exc.detail) if isinstance(exc, Problem) else {}
            detail["retained_project"] = self.latest["project"]
            if isinstance(exc, OSError):
                detail["errno"] = exc.errno
            raise Problem(
                getattr(exc, "code", type(exc).__name__),
                f"{exc} The project remains open in RAM. Check the output before saving another copy.",
                **detail,
            ) from exc
        self.latest.pop("recovered", None)
        self.latest.update(saved=True, export=result)
        ram_recovery.record(self.latest, p)
        return result

    def save(self, control, args, p):
        with self._locked():
            self._check(args["project"])
            result = self.save_locked(
                control, args["output"], p, args.get("no_disk_scratch", False)
            )
            response = {**result, "project": args["project"], "proposals": self.latest["proposals"]}
            if "checkpoint" in self.latest:
                response["checkpoint"] = deepcopy(self.latest["checkpoint"])
            return response

    def copy_to_workspace(self, control, args, p):
        """Keep the live proposal until the operator decides to close it."""
        with self._locked():
            self._check(args["project"])
            root = self.store.need("sources", self.latest["scan"]["source_id"])["root"]
            with p.sqlite(self.store.db):
                receipt = evidence.import_workspace(
                    None,
                    args["output"],
                    p,
                    retained=self.store,
                    protected_roots=(control.root, root),
                )
            return dict(receipt, project=args["project"], proposals=self.latest["proposals"])

    def forecast(self, args, p):
        """Use the same offline forecast as a durable plan, on request only."""
        from . import forecast

        with self._locked():
            self._check(args["project"])
            inputs = {k: v for k, v in args.items() if k != "project" and v is not None}
            require("plan_id" not in inputs, "FORECAST_INPUT", "Choose one plan")
            with p.sqlite(self.store.db):
                # Recovery rotates the public session token, even when opening
                # the unchanged save. Only the retained plan ID belongs in SQLite.
                return forecast.evaluate(
                    self.store, dict(inputs, plan_id=self.latest["plan"]["id"]), p
                )

    def summary(self, args, p):
        with self._locked():
            self._check(args["project"])
            require(
                "snapshot_id" not in args and "root" not in args,
                "SUMMARY_OPTIONS",
                "Choose only one inventory",
            )
            inputs = {k: v for k, v in args.items() if k not in ("project", "output")}
            inputs["snapshot_id"] = self.latest["scan"]["snapshot_id"]
            with p.sqlite(self.store.db):
                if "output" in args:
                    return survey.export(self.store, inputs, args["output"], p)
                return survey.run(self.store, inputs, p)

    def discard(self, args):
        with self._locked():
            require(
                set(args) == {"project"}, "RAM_OPTIONS", "Identify the exact project to discard"
            )
            self._check(args["project"])
            self.store.close()
            self.store = self.latest = None
            return dict(discarded=True, project=args["project"])

    def close(self):
        with self.lock:
            if self.store is not None:
                self.store.close()
                self.store = self.latest = None
