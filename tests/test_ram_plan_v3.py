"""Parity, limits and authority boundaries for disposable exact plans."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
from unittest import mock
import zipfile

from approval_helpers import approved_call, approved_arguments, reviewed_app, reviewed_restore
from test_core import Fixture
from archivist import cli, evidence, inventory, recovery, trial
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


class RamPlanTests(Fixture):
    def request(self):
        for name in ("doc/a.txt", "doc/b.txt", "series/2026/clip.mkv", "loose.csv"):
            self.file(name, name.encode() * 2048)
        (self.source / "empty").mkdir()
        return dict(
            root=str(self.source),
            policy=dict(
                minimum=30000,
                target=60000,
                maximum=120000,
                group_depth=1,
                outer_depth=1,
                target_slack=10,
                codec="none",
                cache_mix=False,
            ),
        )

    def test_discarded_draft_bytes_do_not_inflate_private_images(self):
        with Store.in_memory(8 * 1024**2) as store:
            db = store.db
            self.assertEqual(db.execute("PRAGMA secure_delete").fetchone()[0], 1)
            if not callable(getattr(db, "serialize", None)):
                return
            # A large sentinel spans overflow pages like discarded draft data.
            marker = b"unused-draft-data-" * 8192
            db.execute("CREATE TABLE draft_test(payload BLOB)")
            db.execute("INSERT INTO draft_test VALUES (?)", (marker,))
            db.commit()
            self.assertIn(marker[:100], db.serialize())
            db.execute("DELETE FROM draft_test")
            db.commit()
            self.assertNotIn(marker[:100], db.serialize())

    def test_offline_preview_matches_durable_scan_and_package_boundaries(self):
        args = self.request()
        with mock.patch.object(inventory, "FOLD_BATCH", 1), mock.patch.object(
            recovery, "temporary_database", side_effect=AssertionError
        ), mock.patch.object(inventory, "regular_source", side_effect=AssertionError):
            run = self.app.call("ram_plan", args)
        self.assertFalse(run["saved"])
        self.assertEqual(self.app.call("scans"), [])
        self.assertEqual(self.app.call("plans"), [])
        scan = self.scan(cache_extensions=False)
        self.assertEqual(run["scan"]["fingerprint"], scan["fingerprint"])
        plan = self.plan(scan["snapshot_id"], **args["policy"])
        self.assertEqual(run["plan"]["counts"], plan["counts"])
        rows = self.app.call("packages", {"plan_id": plan["id"]})["packages"]

        def project(row):
            return [row[k] for k in ("kind", "anchor", "file_count", "estimated_bytes", "codec")]

        self.assertCountEqual(list(map(project, rows)), list(map(project, run["packages"])))
        self.assertEqual(run["planning_bytes"], sum(row["estimated_bytes"] for row in rows))
        self.assertEqual(run["payload_bytes_read"], 0)

    def test_cli_uses_only_private_connections_and_never_creates_a_workspace(self):
        args = self.request()
        stream = io.StringIO()
        connect = sqlite3.connect

        def memory(name, *pos, **kwargs):
            self.assertEqual(name, ":memory:")
            return connect(name, *pos, **kwargs)

        with mock.patch.object(sqlite3, "connect", side_effect=memory), redirect_stdout(stream):
            cli.execute(
                [
                    "ram-plan",
                    args["root"],
                    "--quiet",
                    "--json",
                    "--group-depth",
                    "auto",
                    "--ram-budget",
                    "8MiB",
                    "--target-slack",
                    "0",
                    "--no-cache-mix",
                ]
            )
        result = json.loads(stream.getvalue())
        self.assertEqual(result["limit_per_database"], 8 * 1024**2)
        self.assertEqual(result["grouping"]["target_slack"], 0)
        self.assertTrue(result["plan"]["counts"]["exact_once"])
        self.assertFalse(result["plan"]["policy"]["cache_mix"])

    def test_save_only_this_plan_then_import_rebind_build_and_restore_without_project(self):
        args = self.request()
        self.plan()
        dest = self.base / "trial.ap2"
        saved = approved_call(self.app, "export", dict(args, output=str(dest)))
        self.assertTrue(saved["saved"])
        self.assertTrue(saved["export"]["readback"])
        with zipfile.ZipFile(dest) as z:
            self.assertEqual(set(z.namelist()), {"FORMAT.json", "workspace.sqlite"})
            self.assertEqual(json.loads(z.read("FORMAT.json"))["format"], "AP2/12")
            self.assertEqual(z.getinfo("workspace.sqlite").file_size, saved["database_bytes"])
        other_root = self.base / "new-control"
        approved_call(self.app, "import", dict(input=str(dest), output=str(other_root)))
        other = reviewed_app(other_root)
        self.assertEqual(len(other.call("plans")), 1)
        self.assertEqual(other.call("plans")[0]["fingerprint"], saved["plan"]["fingerprint"])
        plan_id = saved["plan"]["id"]
        build = dict(plan_id=plan_id, output=str(self.base / "stage"))
        with self.assertRaises(Problem) as e:
            other.call("preflight_build", build)
        self.assertEqual(e.exception.code, "SOURCE_UNBOUND")
        approved_call(
            other, "bind", dict(source_id=saved["scan"]["source_id"], root=str(self.source))
        )
        built = approved_call(other, "build", build)
        namespace = other.call("packages", {"plan_id": plan_id})["sources"][0]["namespace"]
        self.source.rename(self.base / "offline")
        other_root.rename(self.base / "gone")
        restored = self.base / "restored"
        self.assertEqual(
            reviewed_restore(Path(built["path"]), restored)["state"], "RESTORED_VERIFIED"
        )
        self.assertEqual((restored / namespace / "doc/a.txt").read_bytes(), b"doc/a.txt" * 2048)
        self.assertTrue((restored / namespace / "empty").is_dir())

    def test_limits_and_cancellation_never_spill(self):
        args = self.request()
        for limit in (True, 0, 1 << 64, None):
            self.assert_problem("RAM_LIMIT", "ram_plan", dict(args, ram_budget=limit))
        self.assert_problem("RAM_OPTIONS", "ram_plan", dict(args, hash_files=True))
        self.assert_problem("POLICY_OPTIONS", "ram_plan", dict(args, policy={"bad": 1}))
        self.assert_problem("SOURCE_WORKSPACE", "ram_plan", dict(args, root=str(self.base)))
        p = Progress()
        p.cancelled.set()
        with self.assertRaises(Problem) as error:
            trial.run(None, args, p)
        self.assertEqual(error.exception.code, "CANCELLED")
        with Store.in_memory(1024**2) as store:
            self.assertFalse(store.db.execute("PRAGMA database_list").fetchone()[2])
            self.assertEqual(store.db.execute("PRAGMA temp_store").fetchone()[0], 2)
            with store.temporary_database("scratch-") as db:
                with self.assertRaises(sqlite3.OperationalError):
                    db.execute("CREATE TABLE test AS SELECT zeroblob(2000000)")
        # Exhaust the real main database during a scan, without a huge fixture.
        with mock.patch.object(
            inventory,
            "scan_filesystem",
            side_effect=lambda s, *a, **kw: s.db.execute(
                "CREATE TABLE t AS SELECT zeroblob(2000000)"
            ),
        ):
            self.assert_problem("RAM_LIMIT", "ram_plan", dict(args, ram_budget=1024**2))
        for i in range(96):
            (self.source / ("nested-long-folder-%d" % i)).mkdir()
        with mock.patch.object(recovery, "temporary_file", side_effect=AssertionError):
            self.assert_problem("SCAN_FRONTIER", "ram_plan", dict(args, queue_bytes=1024))

    def test_approval_binds_source_and_bad_readback_does_not_publish(self):
        args = self.request()
        output = self.base / "output.ap2"
        self.assert_problem(
            "WRITE_TARGET_OVERLAP",
            "preflight_export",
            dict(args, output=str(self.source / "bad.ap2")),
        )
        args["output"] = str(output)
        frozen = approved_arguments(self.app, "export", args)
        old = self.source.rename(self.base / "old")
        self.source.mkdir()
        self.assert_problem("APPROVAL", "export", frozen)
        self.source.rmdir()
        old.rename(self.source)
        with mock.patch.object(evidence.zipfile.ZipFile, "read", return_value=b"corrupt"):
            self.assert_approved_problem("EXPORT_READBACK", "export", args)
        self.assertFalse(output.exists())
        self.assertEqual(list(self.base.glob(".output.ap2.partial-*")), [])

    def test_retained_replan_and_both_exports_work_offline_and_discard_stales_approvals(self):
        from concurrent.futures import ThreadPoolExecutor
        import gzip

        args = self.request()
        first = self.app.call("ram_plan", dict(args, retain=True))
        self.assertEqual(first["proposals"], 1)
        self.assert_problem("RAM_ACTIVE", "ram_plan", dict(args, retain=True))
        export = dict(output=str(self.base / "saved.ap2"), project=first["project"])
        self.assert_problem(
            "WRITE_TARGET_OVERLAP",
            "preflight_export",
            dict(export, output=str(self.source / "bad")),
        )
        old = approved_arguments(self.app, "export", export)
        self.source.rename(self.base / "offline")
        with mock.patch.object(
            inventory, "scan_filesystem", side_effect=AssertionError
        ), ThreadPoolExecutor(max_workers=2) as pool:
            self.assert_problem(
                "POLICY_RANGE",
                "ram_plan",
                dict(project=first["project"], policy=dict(group_depth=-1)),
            )
            self.assertEqual(self.app.call("ram_current")["project"], first["project"])
            second = pool.submit(
                self.app.call,
                "ram_plan",
                dict(project=first["project"], policy=dict(group_depth=19, codec="gzip")),
            ).result()
            self.assertEqual(second["plan"]["policy"]["group_depth"], 19)
            self.assertEqual(second["plan"]["policy"]["target_slack"], 10)
            self.assertEqual(second["plan"]["policy"]["level"], 6)
            self.assertEqual(second["scan"]["fingerprint"], first["scan"]["fingerprint"])
            self.assertEqual(second["proposals"], 2)
            self.assert_problem("RAM_STALE", "export", old)
            self.assert_problem("RAM_STALE", "ram_discard", dict(project=first["project"]))
            project = second["project"]
            summary = dict(project=project, depth=1, mix=False)
            self.assert_problem(
                "SUMMARY_OPTIONS", "survey", dict(summary, output=str(self.base / "bypass"))
            )
            preview = self.app.call("survey", summary)
            self.assertEqual(preview["totals"]["files"], 4)
            dest = self.base / "tree.gz"
            approved_call(self.app, "export_inventory", dict(summary, output=str(dest)))
            with gzip.open(dest, "rt") as stream:
                self.assertEqual(json.loads(stream.readlines()[-1])["totals"], preview["totals"])
            saved = approved_call(self.app, "export", dict(export, project=project))
            self.assertEqual(saved["proposals"], 2)
            self.assertTrue(self.app.call("ram_current")["saved"])
            with self.app.trials.lock:
                self.assert_problem("RAM_BUSY", "ram_discard", dict(project=project))
            self.app.call("ram_discard", dict(project=project))
            self.assertFalse(self.app.call("ram_current")["retained"])
            self.assert_problem("RAM_STALE", "survey", summary)
        target = self.base / "imported"
        approved_call(self.app, "import", dict(input=export["output"], output=str(target)))
        other = reviewed_app(target)
        self.assertEqual({p["id"] for p in other.call("plans")}, {first["project"], project})
        self.assertEqual(len(other.call("scans")), 1)

    def test_continue_on_disk_offline_no_zip_or_rescan(self):
        first = self.app.call("ram_plan", dict(self.request(), retain=True))
        old = first["project"]
        target = self.base / "Working copy"
        move = dict(project=old, output=str(target))
        stale = approved_arguments(self.app, "import", move)
        self.source.rename(self.base / "unplugged")
        with mock.patch.object(
            inventory, "scan_filesystem", side_effect=AssertionError
        ), mock.patch.object(
            evidence, "export_workspace", side_effect=AssertionError
        ), mock.patch.object(zipfile, "ZipFile", side_effect=AssertionError):
            second = self.app.call("ram_plan", dict(project=old, policy=dict(group_depth=2)))
            self.assert_problem("RAM_STALE", "import", stale)
            self.assertFalse(target.exists())
            self.assert_problem("RAM_STALE", "forecast", dict(project=old))
            self.assert_problem(
                "FORECAST_INPUT", "forecast", dict(project=second["project"], plan_id=old)
            )
            forecast = self.app.call("forecast", dict(project=second["project"]))
            move["project"] = second["project"]
            self.assert_problem(
                "IMPORT_INPUT",
                "preflight_import",
                dict(move, input=str(self.base / "unrelated.ap2")),
            )
            with self.app.trials.lock:
                self.assert_problem("RAM_BUSY", "preflight_import", move)
            receipt = approved_call(self.app, "import", move)
        self.assertEqual(receipt["state"], "IMPORTED_UNBOUND")
        self.assertEqual(receipt["project"], second["project"])
        self.assertEqual(receipt["proposals"], 2)
        self.assertEqual(self.app.call("ram_current"), second)
        self.assertEqual(self.app.call("scans"), [])
        self.assertFalse(list(self.base.glob("*.ap2")))
        other = reviewed_app(target)
        with Store(target) as disk:
            self.assertTrue(
                json.loads(disk.need("sources", first["scan"]["source_id"])["identity"])["unbound"]
            )
            for proposal in (first, second):
                plan = proposal["plan"]
                self.assertEqual(disk.need("plans", plan["id"])["fingerprint"], plan["fingerprint"])
        self.assertEqual(len(other.call("plans")), 2)
        self.assertEqual(forecast, other.call("forecast", dict(plan_id=second["project"])))
        self.assertIn("archive_projection_bytes", forecast["compression"])
        self.assertEqual(
            other.call("survey", dict(snapshot_id=first["scan"]["snapshot_id"], depth=1))["totals"][
                "files"
            ],
            4,
        )
        self.assert_problem("WRITE_TARGET_EXISTS", "preflight_import", move)

    def test_continue_on_disk_guards_and_interruption_keep_the_live_plan(self):
        held = self.app.call("ram_plan", dict(self.request(), retain=True))
        target = self.base / "copy"
        move = dict(project=held["project"], output=str(target))
        for root in self.source, self.workspace:
            self.assert_problem(
                "WRITE_TARGET_OVERLAP", "preflight_import", dict(move, output=str(root / "copy"))
            )
        self.assert_problem("IMPORT_INPUT", "preflight_import", dict(output=str(target)))
        args = approved_arguments(self.app, "import", move)
        self.assert_problem("APPROVAL", "import", dict(args, output=str(self.base / "other")))
        with mock.patch.object(
            evidence, "check_database", side_effect=Problem("CANCELLED", "test stop")
        ):
            self.assert_problem("CANCELLED", "import", args)
        self.assertFalse(target.exists())
        self.assertEqual(list(self.base.glob(".copy.partial-*")), [])
        self.assertEqual(self.app.call("ram_current"), held)
        self.assertEqual(approved_call(self.app, "import", move)["project"], held["project"])

    def test_shell_retains_replans_and_saves_only_with_explicit_target(self):
        args = self.request()

        def invoke(*params):
            with redirect_stdout(io.StringIO()):
                return cli.execute(
                    ["--workspace", str(self.workspace), "--json", "--quiet", *params],
                    session_app=self.app,
                )

        held = invoke("ram-plan", args["root"], "--retain", "--codec", "none")
        current = invoke("ram-current")
        self.assertEqual(current["project"], held["project"])
        second = invoke("ram-replan", held["project"], "--target-slack", "15")
        self.assertEqual(second["plan"]["policy"]["target_slack"], 15)
        projection = invoke("forecast", "--ram-project", second["project"])
        self.assertEqual(projection["scope"], "plan")
        report = invoke("survey", "--ram-project", second["project"], "--depth", "1")
        self.assertEqual(report["totals"]["files"], 4)
        output = self.base / "shell-workspace"
        invoke("import", "--ram-project", second["project"], "--output", str(output), "--yes")
        self.assertEqual(len(reviewed_app(output).call("plans")), 2)
        dest = self.base / "shell.ap2"
        invoke("export", str(dest), "--ram-project", second["project"], "--yes")
        self.assertTrue(dest.is_file())
        invoke("ram-discard", second["project"])
        self.assertFalse(invoke("ram-current")["retained"])
        with self.assertRaises(Problem) as error:
            cli.execute(["ram-plan", args["root"], "--retain", "--quiet"])
        self.assertEqual(error.exception.code, "RAM_SESSION")

    def test_image_allocation_failure_respects_scratch_choice(self):
        with Store.in_memory(8 * 1024**2) as real:
            db = mock.Mock(wraps=real.db)
            store = mock.Mock(root=None, db=db)
            for error in (
                sqlite3.OperationalError("unable to serialize 'main'"),
                MemoryError(),
                OverflowError(),
            ):
                db.serialize = mock.Mock(side_effect=error)
                with self.subTest(error=error):
                    with mock.patch.object(
                        evidence, "_database_draft", side_effect=AssertionError
                    ), self.assertRaises(Problem) as refused:
                        with evidence._export_image(store, Progress(), memory_only=True):
                            self.fail("Strict save proceeded without an image")
                    self.assertEqual(refused.exception.code, "RAM_IMAGE")
                    with recovery.scratch_scope(self.base), evidence._export_image(
                        store, Progress()
                    ) as (length, chunks, kind):
                        self.assertEqual(kind, "scratch")
                        self.assertEqual(sum(map(len, chunks)), length)
                    self.assertEqual(db.serialize.call_count, 2)

            db.serialize = mock.Mock(side_effect=sqlite3.OperationalError("interrupted"))
            with self.assertRaisesRegex(sqlite3.OperationalError, "interrupted"):
                with evidence._export_image(store, Progress()):
                    self.fail("Unexpectedly retried an unrelated failure")

    def test_scratch_image_is_read_once_and_released_before_output_verification(self):
        project = self.app.call("ram_plan", dict(self.request(), retain=True))["project"]
        path = self.base / "checked.ap2"
        opened = []
        original = Path.open
        verify = zipfile.ZipFile.read

        def record(p, mode="r", *args, **kwargs):
            if (
                p.name == "workspace.sqlite"
                and p.parent.name.startswith(".ap20-export-")
                and mode == "rb"
            ):
                opened.append(p)
            return original(p, mode, *args, **kwargs)

        def check(archive, name, *args, **kwargs):
            if name == "FORMAT.json":
                self.assertEqual(len(opened), 1)
                self.assertFalse(opened[0].exists())
            return verify(archive, name, *args, **kwargs)

        with mock.patch.object(evidence, "AUTO_RAM_IMAGE_BYTES", 0), mock.patch.object(
            Path, "open", record
        ), mock.patch.object(zipfile.ZipFile, "read", check):
            result = approved_call(self.app, "export", dict(project=project, output=str(path)))
        self.assertEqual(result["database_image"], "scratch")
        with zipfile.ZipFile(path) as archive:
            data = archive.read("workspace.sqlite")
            manifest = json.loads(archive.read("FORMAT.json"))
            self.assertEqual(len(data), manifest["bytes"])
            self.assertEqual(evidence.hashlib.sha256(data).hexdigest(), manifest["sha256"])
            self.assertEqual(manifest["sha256"], result["database_sha256"])

    @mock.patch.object(evidence, "_can_unlink_open_image", return_value=False)
    def test_a_changed_scratch_image_cannot_be_published(self, _):
        project = self.app.call("ram_plan", dict(self.request(), retain=True))["project"]
        dest = self.base / "changed.ap2"
        original = Path.open

        def record(p, mode="r", *args, **kwargs):
            if (
                p.name == "workspace.sqlite"
                and p.parent.name.startswith(".ap20-export-")
                and mode == "rb"
            ):
                temp.append(p)
            return original(p, mode, *args, **kwargs)

        def touch(progress, amount, *args, **kwargs):
            if temp and not touched:
                import os

                before = temp[0].stat()
                os.utime(temp[0], ns=(before.st_atime_ns, before.st_mtime_ns + 10**10))
                touched.append(True)
            return advance(progress, amount, *args, **kwargs)

        advance = Progress.advance
        temp, touched = [], []
        with mock.patch.object(evidence, "AUTO_RAM_IMAGE_BYTES", 0), mock.patch.object(
            Path, "open", record
        ), mock.patch.object(Progress, "advance", touch):
            self.assert_approved_problem(
                "EXPORT_IMAGE", "export", dict(project=project, output=str(dest))
            )
        self.assertTrue(touched)
        self.assertFalse(dest.exists())
        self.assertEqual(self.app.call("ram_current")["project"], project)

    def test_review_uses_the_writer_threshold_and_separates_each_copy(self):
        result = self.app.call("ram_plan", dict(self.request(), retain=True))
        size = result["database_bytes"]
        args = dict(project=result["project"], output=str(self.base / "project.ap2"))

        def review(**extra):
            raw = self.app.call("preflight_export", dict(args, **extra))
            self.assertIn(raw["save_space"]["note"], raw["effect"])
            return raw["save_space"]

        with mock.patch.object(evidence, "AUTO_RAM_IMAGE_BYTES", size - 1):
            scratch = review()
            self.assertEqual(scratch["initial_image"], "scratch")
            self.assertEqual(scratch["scratch_image_bytes"], size)
            self.assertEqual(scratch["extra_image_ram_estimate_bytes"], 0)
            if callable(getattr(sqlite3.Connection, "serialize", None)):
                strict = review(no_disk_scratch=True)
                self.assertEqual(strict["initial_image"], "memory")
                self.assertEqual(strict["scratch_image_bytes"], 0)
                self.assertEqual(strict["extra_image_ram_estimate_bytes"], 2 * size)
        with mock.patch.object(evidence, "AUTO_RAM_IMAGE_BYTES", size):
            auto = review()
            self.assertEqual(auto["scratch_image_bytes"], size)
            self.assertEqual(
                auto["initial_image"],
                "memory" if callable(getattr(sqlite3.Connection, "serialize", None)) else "scratch",
            )
        self.assertFalse((self.base / "project.ap2").exists())
        self.app.call("ram_discard", dict(project=result["project"]))

    def test_snapshot_storage_is_explicit_and_no_scratch_never_falls_back(self):
        args = self.request()
        project = self.app.call("ram_plan", dict(args, retain=True))["project"]

        def save(name, **options):
            return approved_call(
                self.app, "export", dict(project=project, output=str(self.base / name), **options)
            )

        with mock.patch.object(evidence, "AUTO_RAM_IMAGE_BYTES", 0):
            self.assertEqual(save("auto.ap2")["database_image"], "scratch")
            with mock.patch.object(evidence, "_database_draft", side_effect=AssertionError):
                if callable(getattr(sqlite3.Connection, "serialize", None)):
                    result = save("memory.ap2", no_disk_scratch=True)
                    self.assertEqual(result["database_image"], "memory")
                    self.assertTrue(result["readback"])
                    self.assertEqual(
                        result["database_bytes"], self.app.call("ram_current")["database_bytes"]
                    )
                else:
                    with self.assertRaises(Problem) as caught:
                        save("memory.ap2", no_disk_scratch=True)
                    self.assertEqual(caught.exception.code, "RAM_IMAGE")
                self.assert_problem(
                    "RAM_IMAGE",
                    "preflight_export",
                    dict(project=project, output=str(self.base / "invalid"), no_disk_scratch=1),
                )
        self.app.call("ram_discard", dict(project=project))

    def test_cancel_between_final_membership_and_preview_preserves_prior_save_scope(self):
        first = self.app.call("ram_plan", dict(self.request(), retain=True))
        project = first["project"]
        with mock.patch.object(
            trial, "preview", side_effect=Problem("CANCELLED", "stop after layout")
        ):
            self.assert_problem(
                "CANCELLED", "ram_plan", dict(project=project, policy=dict(group_depth=7))
            )
        self.assertEqual(self.app.call("ram_current")["project"], project)
        path = self.base / "after-stop.ap2"
        approved_call(self.app, "export", dict(project=project, output=str(path)))
        other = self.base / "imported-after-stop"
        approved_call(self.app, "import", dict(input=str(path), output=str(other)))
        self.assertEqual([r["id"] for r in reviewed_app(other).call("plans")], [project])
        self.app.call("ram_discard", dict(project=project))
