"""Explicit staging retirement uses real copies and modelled distinct filesystems."""

import contextlib
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

from test_core import Fixture, ROOT
from approval_helpers import approved_call, reviewed_app
from archivist import build_rebind, catalogue_format, retention, recovery, storage_capabilities
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem, locked, hash_file


class RetentionTests(Fixture):
    def prepare(self, copies=2):
        self.file("one.txt", b"retained archive contents")
        self.built = self.build()
        self.root = Path(self.built["path"])
        self.replica_ids = []
        self.replica_roots = []
        for n in range(copies):
            destination = approved_call(
                self.app,
                "destination",
                {"path": str(self.base / ("replica-disk-" + str(n))), "label": "Copy " + str(n)},
            )
            args = {"bundle": str(self.root), "destination": destination["id"]}
            args["approval"] = self.app.call("preflight_copy", args)["approval"]
            copied = self.app.call("copy", args)
            self.replica_ids.append(copied["replica_id"])
            self.replica_roots.append(Path(copied["path"]))
        # Real files/copy/readback on one temporary filesystem. This explicit
        # model tests the policy but does not claim multiple physical devices.
        self.domains = mock.patch.object(
            retention.storage_capabilities,
            "capacity_domain",
            side_effect=lambda report: "model-volume:" + report["requested_path"],
        )

    def review(self, action="retire", **extra):
        args = {
            "action": action,
            **(
                {"replica_ids": self.replica_ids, "minimum_copies": len(self.replica_ids)}
                if action != "undo"
                else {}
            ),
            **extra,
        }
        with Store(self.workspace) as store:
            return retention.preflight(store, self.built["build_id"], **args)

    def execute(self, action="retire", progress=None, **extra):
        args = {
            "action": action,
            **(
                {"replica_ids": self.replica_ids, "minimum_copies": len(self.replica_ids)}
                if action != "undo"
                else {}
            ),
            **extra,
        }
        with locked(self.workspace / ".writer.lock"), Store(self.workspace) as store:
            report = retention.preflight(store, self.built["build_id"], **args)
            return retention.run(
                store, self.built["build_id"], progress or Progress(), report["approval"], **args
            )

    def test_retirement_reads_one_staging_inventory_per_review(self):
        self.prepare()
        with self.domains, mock.patch.object(
            recovery, "validate_kit", wraps=recovery.validate_kit
        ) as kits, mock.patch.object(
            storage_capabilities, "inspect_path", wraps=storage_capabilities.inspect_path
        ) as volumes:
            self.review()
        self.assertEqual(sum(c.args[0] == self.root for c in kits.call_args_list), 1)
        self.assertEqual(
            sum(c.args[:2] == (self.root, "staging") for c in volumes.call_args_list), 1
        )

    def test_retirement_rejects_a_marker_edited_after_inventory(self):
        self.prepare()
        original = build_rebind._inventory

        def edit_marker(root, expected, progress):
            original(root, expected, progress)
            with (root / "BUILD.json").open("ab") as marker:
                marker.write(b" ")

        with self.domains, mock.patch.object(build_rebind, "_inventory", edit_marker):
            with self.assertRaises(Problem) as changed:
                self.review()
            self.assertEqual(changed.exception.code, "RETENTION_CHANGED")
        self.assertTrue(self.root.is_dir())

    def test_paged_retirement_binds_every_reference_after_move(self):
        with mock.patch.object(catalogue_format, "_fits_inline", return_value=False):
            self.prepare()
        checked = recovery.validate_kit(self.root)["index"]
        bound = retention._journal_index(checked)
        self.assertNotIn("packages", bound)
        self.assertTrue(retention._same_packages(checked, bound))
        for changed in (dict(retained_packages_sha256="0" * 64), dict(retained_package_count=0)):
            self.assertFalse(retention._same_packages(checked, dict(bound, **changed)))
        with self.domains:
            self.assertEqual(self.execute()["state"], "RETIRED")
            self.assertEqual(self.execute("undo")["state"], "RESTORED_STAGING")
        self.assertEqual(recovery.run(self.root)["state"], "CONTENTS_VERIFIED")

    def test_restart_does_not_promote_a_written_sibling_or_use_it_for_retirement(self):
        self.prepare()
        checked, pending = self.replica_ids
        before = hash_file(self.root / "ARCHIVE.json")
        receipt = self.replica_roots[1] / "REPLICA.json"
        # Model a future writer's completed transfer without a readback.
        record = json.loads(receipt.read_bytes())
        record["state"] = "WRITTEN_UNCHECKED"
        del record["verification"]
        receipt.write_text(json.dumps(record), encoding="utf-8")
        original = hash_file(receipt)
        with Store(self.workspace) as store:
            store.db.execute(
                "UPDATE replicas SET state=?,detail=? WHERE id=?",
                (record["state"], json.dumps(record), pending),
            )
            store.commit()

        for _ in range(2):
            self.app = reviewed_app(self.workspace)
            rows = {row["id"]: row for row in self.app.call("replicas", {})}
            self.assertTrue(rows[checked]["readback_recorded"])
            self.assertFalse(rows[pending]["readback_recorded"])
            self.assert_problem(
                "REPLICA_READBACK_REQUIRED", "preflight_replica_verify", {"replica_id": pending}
            )
            with self.domains, self.assertRaises(Problem) as caught:
                self.review()
            self.assertEqual(caught.exception.code, "REPLICA_READBACK_REQUIRED")
            self.assertEqual(hash_file(receipt), original)
            self.assertEqual(hash_file(self.root / "ARCHIVE.json"), before)
            self.assertFalse(list(self.base.glob("*.archivist-retire-*")))
        self.assertEqual(recovery.run(self.replica_roots[0])["state"], "CONTENTS_VERIFIED")

    def test_same_filesystem_copies_do_not_authorize_retirement(self):
        self.prepare()
        with self.assertRaises(Problem) as error:
            self.review()
        self.assertEqual(error.exception.code, "RETENTION_COPIES")
        self.assertTrue(self.root.exists())
        self.assertFalse(list(self.base.glob("*.archivist-retire-*")))

    def test_minimum_copies_is_explicit_and_distinct_domains_are_required(self):
        self.prepare()
        with self.domains:
            for value in (None, 0, True, 65):
                with self.assertRaises(Problem):
                    self.review(minimum_copies=value)
            with mock.patch.object(
                retention.storage_capabilities, "capacity_domain", return_value="same-domain"
            ):
                with self.assertRaises(Problem):
                    self.review(minimum_copies=2)
        self.assertTrue(self.root.exists())

    def test_retire_undo_and_explicit_reclaim_preserve_verified_replicas(self):
        self.prepare()
        source_hash = hash_file(self.source / "one.txt")
        with self.domains:
            retired = self.execute()
            self.assertEqual(retired["state"], "RETIRED")
            self.assertFalse(retired["files_deleted"])
            self.assertFalse(self.root.exists())
            self.assertTrue(Path(retired["quarantine_path"]).is_dir())
            undone = self.execute("undo")
            self.assertEqual(undone["state"], "RESTORED_STAGING")
            self.assertTrue(self.root.exists())
            self.execute()
            reclaimed = self.execute("reclaim")
            self.assertEqual(reclaimed["state"], "RECLAIMED")
            self.assertGreater(reclaimed["reclaimed_file_bytes"], 0)
            self.assertFalse(Path(reclaimed["quarantine_path"]).exists())
            self.assertTrue(Path(reclaimed["journal_path"]).is_dir())
            self.assertEqual(self.execute("reclaim")["reclaimed_file_bytes"], 0)
        self.assertEqual(hash_file(self.source / "one.txt"), source_hash)
        for root in self.replica_roots:
            self.assertEqual(recovery.run(root)["state"], "CONTENTS_VERIFIED")
        with Store(self.workspace) as store:
            self.assertEqual(store.need("builds", self.built["build_id"])["state"], "RECLAIMED")
            self.assertTrue(
                all(
                    row["state"] == "RETIRED"
                    for row in store.rows("SELECT state FROM artifact_locations")
                )
            )

    def test_changed_replica_fails_fresh_readback_before_retirement(self):
        self.prepare()
        index = json.loads((self.replica_roots[0] / "ARCHIVE.json").read_text())
        receipt = json.loads((self.replica_roots[0] / index["packages"][0]["receipt"]).read_text())
        artifact = self.replica_roots[0] / receipt["artifact"]
        with artifact.open("r+b") as stream:
            stream.write(b"changed")
        with self.domains:
            self.review()
            with self.assertRaises(recovery.RecoveryError):
                self.execute()
        self.assertTrue(self.root.exists())
        self.assertEqual((self.source / "one.txt").read_bytes(), b"retained archive contents")

    def test_queued_dependency_blocks_and_current_retirement_is_the_only_ignored_job(self):
        self.prepare()
        with Store(self.workspace) as store:
            for ident, action, args in (
                ("self", "staging_retire", {"build_id": self.built["build_id"]}),
                ("reader", "verify", {"bundle": str(self.root)}),
            ):
                store.db.execute(
                    "INSERT INTO jobs(id,action,arguments,settings_origins,intent_digest,state,created,updated) VALUES(?,?,?,?,?,?,?,?)",
                    (ident, action, json.dumps(args), "{}", "digest", "QUEUED", "now", "now"),
                )
            store.commit()
        progress = Progress()
        progress.job_id = "self"
        with self.domains, Store(self.workspace) as store:
            with self.assertRaises(Problem) as error:
                retention.preflight(
                    store,
                    self.built["build_id"],
                    replica_ids=self.replica_ids,
                    minimum_copies=2,
                    progress=progress,
                )
            self.assertEqual(error.exception.code, "RETENTION_BUSY")
            self.assertEqual([row["id"] for row in error.exception.detail["jobs"]], ["reader"])
            store.db.execute("UPDATE jobs SET state='CANCELLED' WHERE id='reader'")
            store.commit()
            retention.preflight(
                store,
                self.built["build_id"],
                replica_ids=self.replica_ids,
                minimum_copies=2,
                progress=progress,
            )
            store.db.execute(
                "UPDATE jobs SET action='preflight_staging_retire',state='RUNNING' WHERE id='self'"
            )
            store.commit()
            retention.preflight(
                store,
                self.built["build_id"],
                replica_ids=self.replica_ids,
                minimum_copies=2,
                progress=progress,
            )

    def test_unknown_staging_object_is_never_adopted_or_deleted(self):
        self.prepare()
        foreign = self.root / "foreign.txt"
        foreign.write_bytes(b"do not delete")
        with self.domains:
            with self.assertRaises(Problem):
                self.execute()
        self.assertEqual(foreign.read_bytes(), b"do not delete")

    def test_unfinished_local_batch_pins_retirement_until_explicit_resolution(self):
        self.prepare(copies=1)
        with Store(self.workspace) as store:
            destination = store.one("SELECT id FROM destinations LIMIT 1")["id"]
            store.db.execute(
                "INSERT INTO archive_batches VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    "batch-pin",
                    "now",
                    "Pending duplicate",
                    "a" * 64,
                    "{}",
                    "WAITING",
                    "now",
                    1,
                    "{}",
                ),
            )
            store.db.execute(
                "INSERT INTO archive_batch_items VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    "batch-pin",
                    0,
                    self.built["build_id"],
                    "b" * 64,
                    destination,
                    "WAITING",
                    1,
                    "now",
                    None,
                    None,
                ),
            )
            store.commit()
        with self.domains:
            for state in ("PENDING", "RUNNING", "WAITING", "INTERRUPTED", "FAILED"):
                with self.subTest(state=state):
                    with Store(self.workspace) as store:
                        store.db.execute("UPDATE archive_batch_items SET state=?", (state,))
                        store.commit()
                    with self.assertRaises(Problem) as caught:
                        self.review()
                    self.assertEqual(caught.exception.code, "RETENTION_BATCH_PINNED")
            with Store(self.workspace) as store:
                store.db.execute("UPDATE archive_batches SET state='CANCELLED'")
                store.commit()
            self.review()
            with Store(self.workspace) as store:
                store.db.execute("UPDATE archive_batches SET state='WAITING',local_authority=0")
                store.commit()
            self.review()
            with Store(self.workspace) as store:
                store.db.execute("UPDATE archive_batches SET local_authority=1")
                store.db.execute("UPDATE archive_batch_items SET state='COMPLETE'")
                store.commit()
            self.review()
        self.assertTrue(self.root.exists())

    def test_hardlinked_staging_payload_is_not_deleted(self):
        self.prepare()
        index = json.loads((self.root / "ARCHIVE.json").read_text())
        receipt = json.loads((self.root / index["packages"][0]["receipt"]).read_text())
        payload = self.root / receipt["artifact"]
        external = self.base / "external-owned-file"
        try:
            os.link(payload, external)
        except OSError as error:
            self.skipTest("Fixture hard links unavailable: " + str(error))
        before = hash_file(external)
        with self.domains:
            with self.assertRaises(Problem) as error:
                self.execute()
        self.assertEqual(error.exception.code, "RETENTION_OBJECT")
        self.assertEqual(hash_file(external), before)
        self.assertTrue(payload.exists())

    def test_retired_set_cannot_be_reactivated_and_new_source_binding_blocks_reclaim(self):
        self.prepare()
        with self.domains:
            retired = self.execute()
            with Store(self.workspace) as store:
                with self.assertRaises(Problem) as error:
                    retention.require_available(store, self.built["build_id"])
                self.assertEqual(error.exception.code, "RETENTION_PENDING")
                retention.require_available(store, self.built["build_id"], self.replica_roots[0])
                with self.assertRaises(Problem) as error:
                    retention.require_available(
                        store, self.built["build_id"], retired["quarantine_path"]
                    )
                self.assertEqual(error.exception.code, "RETENTION_PENDING")
                store.db.execute(
                    "INSERT INTO sources VALUES(?,?,?,?,?)",
                    ("protected-retirement", "Reserved source", str(self.root), "{}", "now"),
                )
                store.commit()
            with self.assertRaises(Problem) as error:
                self.execute("reclaim")
            self.assertEqual(error.exception.code, "DEST_SOURCE")

    def test_actual_process_death_after_unlink_resumes_from_durable_pending_record(self):
        self.prepare()
        with self.domains:
            retired = self.execute()
            args = {
                "build_id": self.built["build_id"],
                "action": "reclaim",
                "replica_ids": self.replica_ids,
                "minimum_copies": 2,
            }
            arguments = self.base / "reclaim-arguments.json"
            arguments.write_text(json.dumps(args))
            # Native preflight and two fresh replica checks can exceed the
            # old 15-second deadline. Keep a stack at each such interval.
            script = """
import faulthandler, json, os, sys
faulthandler.dump_traceback_later(15, repeat=True)
from pathlib import Path
from archivist import recovery, retention
from archivist.application import Application
from archivist.store import Store
from archivist.progress import Progress
from archivist.util import locked
print("opening workspace", file=sys.stderr, flush=True)
Application(sys.argv[1], workspace_approval=Application.review_workspace(sys.argv[1])['approval'])
retention.storage_capabilities.capacity_domain=lambda report:'model-volume:'+report['requested_path']
original=Path.unlink
quarantine=Path(sys.argv[3]).resolve()
def terminate(path, *args, **kwargs):
    result=original(path, *args, **kwargs)
    if quarantine in path.resolve().parents:
        os._exit(58)
    return result
Path.unlink=terminate
arguments=json.loads(Path(sys.argv[2]).read_text())
with recovery.scratch_scope(Path(sys.argv[1])), locked(Path(sys.argv[1])/'.writer.lock'), Store(Path(sys.argv[1])) as store:
    print("reviewing retirement", file=sys.stderr, flush=True)
    reviewed=retention.preflight(store, **arguments)
    print("rechecking replicas and reclaiming", file=sys.stderr, flush=True)
    retention.run(store, progress=Progress(), approval=reviewed['approval'], **arguments)
"""
            try:
                crashed = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        script,
                        str(self.workspace),
                        str(arguments),
                        retired["quarantine_path"],
                    ],
                    cwd=str(ROOT),
                    env=dict(os.environ, PYTHONPATH=str(ROOT)),
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
            except subprocess.TimeoutExpired as exc:
                trace = (exc.stderr or b"").decode("utf-8", "replace")
                self.fail(f"Reclaim did not reach the injected exit in {exc.timeout}s\n{trace}")
            self.assertEqual(crashed.returncode, 58, crashed.stderr)
            with retention._db(Path(retired["journal_path"])) as db:
                self.assertEqual(
                    db.execute(
                        "SELECT COUNT(*) FROM objects WHERE state='PENDING_DELETE'"
                    ).fetchone()[0],
                    1,
                )
            finished = self.execute("reclaim")
            self.assertEqual(finished["state"], "RECLAIMED")
        self.assertTrue((self.source / "one.txt").is_file())
        for root in self.replica_roots:
            self.assertEqual(recovery.run(root)["state"], "CONTENTS_VERIFIED")

    def test_undo_never_overwrites_reused_original_path(self):
        self.prepare()
        with self.domains:
            retired = self.execute()
            self.root.mkdir()
            (self.root / "new-owner").write_text("preserve")
            with self.assertRaises(Problem) as error:
                self.execute("undo")
            self.assertEqual(error.exception.code, "RETENTION_CONFLICT")
        self.assertTrue(Path(retired["quarantine_path"]).is_dir())
        self.assertEqual((self.root / "new-owner").read_text(), "preserve")

    def test_reclaim_only_removes_quarantine_after_original_path_is_reused(self):
        self.prepare()
        with self.domains:
            retired = self.execute()
            self.root.mkdir()
            (self.root / "new-owner").write_text("preserve")
            reclaimed = self.execute("reclaim")
            self.assertEqual(reclaimed["state"], "RECLAIMED")
        self.assertFalse(Path(retired["quarantine_path"]).exists())
        self.assertEqual((self.root / "new-owner").read_text(), "preserve")

    def reservation(self, ident, state):
        with Store(self.workspace) as store:
            build = store.need("builds", self.built["build_id"])
            plan_id = build["plan_id"]
            package = store.one("SELECT id FROM packages WHERE plan_id=? LIMIT 1", (plan_id,))
            volume = store.one("SELECT id FROM volumes LIMIT 1")
            store.db.execute(
                "INSERT OR IGNORE INTO staging_pools VALUES('fixture-pool','Pool','{}','now',1)"
            )
            store.db.execute(
                "INSERT INTO staging_reservations VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    ident,
                    "fixture-pool",
                    volume["id"],
                    plan_id,
                    package["id"],
                    12345,
                    state,
                    "created-" + ident,
                    "now",
                    json.dumps({"root": str(self.root)}),
                ),
            )
            store.commit()

    def test_retirement_releases_only_exact_captured_verified_reservations(self):
        self.prepare()
        self.reservation("old-reservation", "VERIFIED")
        with self.domains:
            self.execute()
            self.reservation("new-reservation", "VERIFIED")
            self.execute("reclaim")
        with Store(self.workspace) as store:
            states = {
                row["id"]: row["state"]
                for row in store.rows("SELECT id,state FROM staging_reservations")
            }
        self.assertEqual(states, {"old-reservation": "RELEASED", "new-reservation": "VERIFIED"})

    def test_unfinished_reservation_pins_staging_until_explicitly_resolved(self):
        self.prepare()
        self.reservation("interrupted-reservation", "FAILED")
        with self.domains:
            with self.assertRaises(Problem) as error:
                self.execute()
            self.assertEqual(error.exception.code, "RETENTION_PINNED")
        self.assertTrue(self.root.exists())

    def test_final_root_removal_before_receipt_is_recoverable(self):
        self.prepare()
        actual = Path.rmdir
        with self.domains:
            retired = self.execute()
            quarantine = Path(retired["quarantine_path"])

            def fail_after_root_removal(path, *args, **kwargs):
                result = actual(path, *args, **kwargs)
                if path == quarantine:
                    raise OSError("after final root removal")
                return result

            with mock.patch.object(Path, "rmdir", fail_after_root_removal):
                with self.assertRaisesRegex(OSError, "final root removal"):
                    self.execute("reclaim")
            self.assertFalse(quarantine.exists())
            finished = self.execute("reclaim")
            self.assertEqual(finished["state"], "RECLAIMED")
            self.assertFalse(finished["files_deleted"])
            self.assertEqual(finished["reclaimed_file_bytes"], 0)

    def test_retirement_changes_invalidate_an_earlier_approval(self):
        self.prepare()
        with self.domains:
            reviewed = self.review()
            self.execute()
            with locked(self.workspace / ".writer.lock"), Store(self.workspace) as store:
                with self.assertRaises(Problem) as error:
                    retention.run(
                        store,
                        self.built["build_id"],
                        Progress(),
                        reviewed["approval"],
                        replica_ids=self.replica_ids,
                        minimum_copies=2,
                    )
            self.assertEqual(error.exception.code, "APPROVAL")

    def test_raised_copy_requirement_survives_interruption(self):
        self.prepare()
        actual = Path.unlink
        with self.domains:
            retired = self.execute(minimum_copies=1)
            quarantine = Path(retired["quarantine_path"])

            def interrupt(path, *args, **kwargs):
                result = actual(path, *args, **kwargs)
                if quarantine in path.parents:
                    raise OSError("after deletion with raised copy policy")
                return result

            with mock.patch.object(Path, "unlink", interrupt):
                with self.assertRaisesRegex(OSError, "raised copy policy"):
                    self.execute("reclaim", minimum_copies=2)
            with self.assertRaises(Problem) as error:
                self.review("reclaim", minimum_copies=1)
            self.assertEqual(error.exception.code, "RETENTION_POLICY")
            self.assertEqual(self.execute("reclaim")["state"], "RECLAIMED")

    def test_relative_path_dependency_remains_pinned_without_frozen_job_cwd(self):
        self.prepare()
        # A later worker can start in the staging parent. Native Windows CI
        # keeps the checkout on D: and temporary archives on C:, so do not ask
        # for a relative path between those unrelated drive roots.
        runner_cwd = self.root.parent
        relative_bundle = os.path.relpath(self.root, runner_cwd)
        self.assertFalse(os.path.isabs(relative_bundle))
        self.assertTrue((runner_cwd / relative_bundle).samefile(self.root))
        with Store(self.workspace) as store:
            store.db.execute(
                "INSERT INTO jobs(id,action,arguments,settings_origins,intent_digest,state,created,updated) VALUES(?,?,?,?,?,?,?,?)",
                (
                    "relative-reader",
                    "verify",
                    json.dumps({"bundle": relative_bundle}),
                    "{}",
                    "digest",
                    "QUEUED",
                    "now",
                    "now",
                ),
            )
            store.commit()
        with self.domains:
            with self.assertRaises(Problem) as error:
                self.execute()
        self.assertEqual(error.exception.code, "RETENTION_BUSY")
        self.assertTrue(error.exception.detail["jobs"][0]["relative_paths"])
        self.assertTrue(self.root.exists())

    def test_replaced_quarantine_at_final_undo_boundary_is_not_published(self):
        self.prepare()
        actual = retention._dependent_jobs
        with self.domains:
            retired = self.execute()
            quarantine = Path(retired["quarantine_path"])
            displaced = self.base / "displaced-owned-quarantine"
            calls = []

            def replace(*args, **kwargs):
                result = actual(*args, **kwargs)
                calls.append(True)
                if len(calls) == 3:
                    quarantine.rename(displaced)
                    quarantine.mkdir()
                    (quarantine / "foreign").write_text("retain me")
                return result

            with mock.patch.object(retention, "_dependent_jobs", replace):
                with self.assertRaises(Problem) as error:
                    self.execute("undo")
            self.assertEqual(error.exception.code, "RETENTION_IDENTITY")
            self.assertFalse(self.root.exists())
            self.assertEqual((quarantine / "foreign").read_text(), "retain me")
            self.assertEqual(recovery.run(displaced)["state"], "CONTENTS_VERIFIED")

    def test_replaced_file_after_pending_commit_is_preserved(self):
        self.prepare()
        actual_db = retention._db
        replaced = []
        with self.domains:
            retired = self.execute()
            quarantine = Path(retired["quarantine_path"])

            class CommitBoundary:
                def __init__(self, db):
                    self.db, self.pending = db, None

                def __getattr__(self, key):
                    return getattr(self.db, key)

                def execute(self, sql, args=()):
                    if sql.startswith("UPDATE objects SET state='PENDING_DELETE'"):
                        self.pending = args[0]
                    return self.db.execute(sql, args)

                def commit(self):
                    self.db.commit()
                    if self.pending and not replaced:
                        target = quarantine / self.pending
                        target.rename(self_outer.base / "displaced-owned-payload")
                        target.write_bytes(b"foreign replacement")
                        replaced.append(target)

            self_outer = self

            @contextlib.contextmanager
            def interrupted_db(folder, read_only=True, create=False):
                with actual_db(folder, read_only, create) as db:
                    yield db if read_only or create else CommitBoundary(db)

            with mock.patch.object(retention, "_db", interrupted_db):
                with self.assertRaises(Problem) as error:
                    self.execute("reclaim")
            self.assertEqual(error.exception.code, "RETENTION_CHANGED")
            self.assertEqual(len(replaced), 1)
            self.assertEqual(replaced[0].read_bytes(), b"foreign replacement")
            self.assertTrue((self.base / "displaced-owned-payload").is_file())

    def test_control_callback_replacing_owner_is_refused_before_quarantine_move(self):
        self.prepare()
        with Store(self.workspace) as store:
            # An unrelated pending job exercises the dependency scan's real
            # cooperative control callback without legitimately pinning the set.
            store.db.execute(
                "INSERT INTO jobs(id,action,arguments,settings_origins,intent_digest,state,created,updated) VALUES(?,?,?,?,?,?,?,?)",
                ("unrelated-reader", "doctor", "{}", "{}", "digest", "QUEUED", "now", "now"),
            )
            store.commit()
        with self.domains:
            reviewed = self.review()
            folder = Path(reviewed["journal_path"])
            actual_tree = retention._tree
            armed, replaced = [], []

            def arm_after_final_inventory(root, *args, **kwargs):
                result = actual_tree(root, *args, **kwargs)
                if folder.exists() and Path(root).resolve() == self.root.resolve():
                    armed.append(True)
                return result

            def change_owner_during_control_poll():
                if armed and not replaced:
                    owner = folder / "RETIREMENT.json"
                    document = json.loads(owner.read_text())
                    document["created"] = "changed during control callback"
                    owner.write_text(json.dumps(document))
                    replaced.append(owner)

            progress = Progress()
            progress.control_poll = change_owner_during_control_poll
            with mock.patch.object(retention, "_tree", arm_after_final_inventory):
                with self.assertRaises(Problem) as error:
                    self.execute(progress=progress)
            self.assertEqual(error.exception.code, "RETENTION_JOURNAL")
            self.assertEqual(replaced, [folder / "RETIREMENT.json"])
            self.assertFalse((folder / "data").exists())
            self.assertTrue(self.root.is_dir())
            self.assertEqual(
                json.loads(replaced[0].read_text())["created"], "changed during control callback"
            )
            self.assertEqual(recovery.run(self.root)["state"], "CONTENTS_VERIFIED")

    def test_failure_after_quarantine_rename_reconciles_same_directory(self):
        self.prepare()
        actual = recovery.publish_new

        def fail_after_move(source, destination):
            actual(source, destination)
            if Path(destination).name == "data":
                raise OSError("after quarantine publication")

        with self.domains:
            with mock.patch.object(recovery, "publish_new", side_effect=fail_after_move):
                with self.assertRaisesRegex(OSError, "quarantine publication"):
                    self.execute()
            self.assertFalse(self.root.exists())
            retired = self.execute()
            self.assertEqual(retired["state"], "RETIRED")
            self.assertTrue(Path(retired["quarantine_path"]).is_dir())

    def test_interrupted_unlink_is_journalled_and_retry_requires_fresh_replicas(self):
        self.prepare()
        actual = Path.unlink
        stopped = []
        with self.domains:
            retired = self.execute()
            quarantine = Path(retired["quarantine_path"])

            def fail_after_unlink(path, *args, **kwargs):
                result = actual(path, *args, **kwargs)
                if quarantine in path.parents and not stopped:
                    stopped.append(str(path))
                    raise OSError("after owned unlink")
                return result

            with mock.patch.object(Path, "unlink", fail_after_unlink):
                with self.assertRaisesRegex(OSError, "owned unlink"):
                    self.execute("reclaim")
            self.assertEqual(len(stopped), 1)
            self.replica_roots[0].rename(self.base / "offline-replica")
            with self.assertRaises((Problem, FileNotFoundError)):
                self.execute("reclaim")
            (self.base / "offline-replica").rename(self.replica_roots[0])
            with self.assertRaises(Problem) as error:
                self.execute("undo")
            self.assertEqual(error.exception.code, "RETENTION_IRREVERSIBLE")
            completed = self.execute("reclaim")
            self.assertEqual(completed["state"], "RECLAIMED")
            self.assertFalse(quarantine.exists())
