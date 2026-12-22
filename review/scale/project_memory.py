"""From extracted kit run python -I -B, isolated Linux child. Restrict this process's
address space only. Check offline retained data and an existing save across retries.
"""

from contextlib import contextmanager
from pathlib import Path
import sys
import json
import tempfile
import os
import hashlib
import resource
import platform
import sqlite3

if not __debug__:
    raise SystemExit("Run with assertions enabled")
sys.path[:0] = [str(Path.cwd()), str(Path.cwd() / "tests")]
from archivist import __commit__, __version__, application, recovery  # noqa: E402
from approval_helpers import reviewed_app, approved_call, approved_arguments  # noqa: E402
from archivist.progress import Progress  # noqa: E402

assert Path(application.__file__).resolve().parent == Path.cwd() / "source"


@contextmanager
def capacity(n):
    old = resource.getrlimit(resource.RLIMIT_AS)
    resource.setrlimit(resource.RLIMIT_AS, (n, old[1]))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_AS, old)


class Trace(Progress):
    last = ""

    def phase(self, name, *a, **kw):
        self.last = name
        return super().phase(name, *a, **kw)


def mem():
    return int(Path("/proc/self/statm").read_text().split()[0]) * os.sysconf("SC_PAGESIZE")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


result = dict(
    commit=__commit__,
    version=__version__,
    host=platform.platform(),
    python=platform.python_version(),
    sqlite=sqlite3.sqlite_version,
    method="RLIMIT_AS",
    rows=[],
)
with tempfile.TemporaryDirectory(prefix="archivist-mem-") as tmp:
    base = Path(tmp).resolve()
    src = base / "src"
    for j in range(32):
        directory = src / str(j)
        directory.mkdir(parents=True)
        for i in range(2048):
            (directory / (hashlib.sha256(("%d %d" % (i, j)).encode()).hexdigest() + ".log")).touch()
    app = reviewed_app(base / "control")
    with recovery.scratch_scope(base / "control"):
        first = app.call("ram_plan", dict(root=str(src), retain=True, policy={"codec": "none"}))
        second = app.call(
            "ram_plan", dict(project=first["project"], policy=dict(target_slack=10, group_depth=16))
        )
        assert second["proposals"] == 2
        src.rename(base / "offline")
        project = second["project"]
        seed = base / "first.ap20"
        save = approved_call(
            app, "export", dict(project=project, output=str(seed), no_disk_scratch=True)
        )
        image = save["database_bytes"]
        assert save["readback"] and save["database_image"] == "memory" and image > 10 * 1024**2
        original = digest(seed)
        result.update(files=65536, db_bytes=image, seed_bytes=save["bytes"])
        for n, (strict, extra) in enumerate(
            [(v, m) for v in (True, False) for m in (image // 2, image + image // 2, 3 * image)]
        ):
            target = base / ("next%d.ap20" % n)
            args = dict(project=project, output=str(target), no_disk_scratch=strict)
            request = approved_arguments(app, "export", args)
            phase = Trace()
            before = mem()
            limit = before + extra
            row = dict(strict=strict, start_as=before, extra_as=extra, limit=limit)
            try:
                with capacity(limit):
                    saved = app.call("export", request, phase)
            except Exception as e:
                if (
                    getattr(e, "code", None) != "RAM_IMAGE"
                    and str(e) != "unable to serialize 'main'"
                ):
                    raise
                row.update(
                    state="refused",
                    error=type(e).__name__,
                    code=getattr(e, "code", None),
                    message=str(e)[:100],
                    phase=phase.last,
                )
                assert not target.exists()
                assert not list(base.glob("." + target.name + ".partial-*"))
                saved = approved_call(app, "export", args)
                row["reapproved"] = True
            else:
                row.update(state="completed", reapproved=False)
            row["saved_with"] = saved["database_image"]
            assert saved["readback"] and saved["proposals"] == 2
            if strict:
                assert saved["database_image"] == "memory"
            assert digest(target) == saved["sha256"] and digest(seed) == original
            assert app.call("ram_current")["project"] == project
            dest = base / ("reopen%d" % n)
            approved_call(app, "import", dict(input=str(target), output=str(dest)))
            reopened = reviewed_app(dest)
            assert len(reopened.call("plans")) == 2 and len(reopened.call("scans")) == 1
            row.update(prior_unchanged=True, retained=True, reopened=2)
            print(row, file=sys.stderr, flush=True)
            result["rows"].append(row)
        app.call("ram_discard", dict(project=project))
assert not base.exists()
result["cleanup"] = True
print(json.dumps(result, indent=2))
