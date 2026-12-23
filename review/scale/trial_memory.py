"""Exercise the whole-package limit with real data and levels 9 and 3 on Linux."""

from pathlib import Path
from unittest.mock import patch
import hashlib
import tempfile
import time
import json
import resource
import os
import sys
from archivist import __commit__, __version__, sampling, recovery
from archivist.util import Problem
from approval_helpers import approved_call, reviewed_app

assert sys.platform == "linux" and __debug__
if len(sys.argv) != 2 or sys.argv[1] not in ("gzip", "zstd", "zip-deflate", "7z-lzma2"):
    raise SystemExit("Supply one codec (gzip, zstd, zip-deflate or 7z-lzma2)")
codec = sys.argv[1]
size = 64 * 1024**2
with tempfile.TemporaryDirectory() as temp:
    base = Path(temp)
    os.environ["ARCHIVIST_CONFIG_HOME"] = str(base / "cfg")
    source = base / "Contents"
    source.mkdir()
    for i in range(512):
        path = source / ("file-%03d-" % i + "b" * 105 + "é.json")
        if i % 2:
            data = hashlib.shake_256(("opaque block number %d" % i).encode()).digest(size // 512)
        else:
            text = ('{"id":%d,"file":"%s","description":"test"}\n' % (i, path.name)).encode()
            data = (text * (1 + size // 512 // len(text)))[: size // 512]
        path.write_bytes(data)
    app = reviewed_app(base / "Control")

    def ask():
        snap = approved_call(app, "scan", dict(root=str(source)))
        proposal = approved_call(
            app,
            "plan",
            dict(
                snapshots=[snap["snapshot_id"]],
                policy=dict(codec=codec, level=9, minimum=0, target=96000000, maximum=128000000),
            ),
        )
        packages = app.call("packages", dict(plan_id=proposal["id"], kind="data"))["packages"]
        assert len(packages) == 1 and packages[0]["file_count"] == 512
        return dict(
            plan_id=proposal["id"],
            package_id=packages[0]["id"],
            max_bytes=size,
            whole=True,
            trial=dict(codec=codec, level=3),
        )

    def guard(request):
        with patch.object(sampling, "regular_source", side_effect=AssertionError) as opened:
            try:
                app.call("preflight_sample", request)
            except Problem as e:
                assert e.code == "SAMPLE_WHOLE", e
                assert not opened.call_count
                return dict(bytes=e.detail["bytes"], limit=e.detail["limit"], opens=0, code=e.code)
            raise AssertionError("Exceeded read limit")

    args = ask()
    report = dict(
        commit=__commit__,
        product=__version__,
        input_bytes=size,
        files=512,
        short_budget=guard(dict(args, max_bytes=size - 1)),
    )
    assert app.call("preflight_sample", args)["read_bytes"] == size

    def estimate():
        return next(
            r
            for r in app.call("estimates", dict(plan_id=args["plan_id"]))["rows"]
            if r["package_id"] == args["package_id"]
        )

    cold = estimate()
    start = time.monotonic()
    with patch.object(sampling, "regular_source", wraps=sampling.regular_source) as opened:
        measurement = approved_call(app, "sample", args)
        assert opened.call_count == 512
    measured = estimate()
    report.update(
        elapsed_seconds=time.monotonic() - start,
        bytes_read=measurement["sample_bytes"],
        opens=opened.call_count,
        settings=[
            {
                k: r[k]
                for k in (
                    "codec",
                    "level",
                    "forecast_encoded_bytes",
                    "encode_seconds",
                    "decode_seconds",
                    "planned",
                )
            }
            for r in measurement["results"]
        ],
        process_peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        child_peak_rss_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
    )
    assert measurement["sample_bytes"] == size and len(measurement["results"]) == 2
    assert cold["estimated_artifact_bytes"] == measured["estimated_artifact_bytes"]
    build = approved_call(app, "build", dict(plan_id=args["plan_id"], output=str(base / "Stage")))
    archive, _, refs = recovery.inspect(build["path"])
    ref = next(r for r in refs if r["package_id"] == args["package_id"])
    receipt, p, _ = recovery.validate_receipt(archive, ref)
    actual = p.stat().st_size
    assert (
        build["state"] == "COMPLETE"
        and receipt["artifact_bytes"] == actual
        and actual <= cold["estimated_artifact_bytes"]
    )
    with path.open("ab") as f:
        f.write(b"x")
    report.update(
        oversize=guard(ask()),
        actual=actual,
        predicted=measured["forecast_encoded_bytes"],
        allowance=cold["estimated_artifact_bytes"],
    )
    assert report["oversize"]["bytes"] == size + 1
    assert report["predicted"] == actual
    print(json.dumps(dict(report, status="PASS", exact=report["predicted"] == actual), indent=2))
