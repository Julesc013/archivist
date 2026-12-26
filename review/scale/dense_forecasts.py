"""Check the automatically resolved measurement at either side of real application limits.

Run on an extracted build with the kit and tests directories on PYTHONPATH.
Each scan uses a new workspace and verified build. Names and times are fixed.
The only product substitution is the scan suffix used in archive paths, held
constant between cases to avoid adding random bytes to the archive headers.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from archivist import __version__, __commit__, planning, sampling, recovery
from approval_helpers import reviewed_app, approved_call

assert __debug__


def records(name, count, size, kind):
    out = {}
    for i in range(count):
        key = f"rec-{i:04}"
        if kind == "repeat":
            row = f"{i},Melbourne,parcel,registered,2026-12-23,1,archive\n".encode()
            data = (row * (1 + size // len(row)))[:size]
            ext = ".csv"
        elif kind == "opaque":
            data = hashlib.shake_256(key.encode()).digest(size)
            ext = ".dat"
        elif kind == "mixed":
            raw = hashlib.shake_256(key.encode()).digest(size)
            data = raw if i % 5 in (0, 3) else raw[:64] * (size // 64)
            ext = (".zip", ".txt", ".bin", ".jpg", ".csv")[i % 5]
        else:
            raise ValueError()
        out[key + ext] = data
    yield name, out
    extra = dict(out)
    if count == 512:
        extra["rec-0512.empty"] = b""
    else:
        extra[key + ext] += b"x"
    yield name, extra


def limits():
    for kind in ("repeat", "opaque", "mixed"):
        yield from records(kind + "-files", 512, 2048, kind)
        yield from records(kind + "-bytes", 32, 32768, kind)


orig_namespace = planning.namespace


def fixed(root, snapshot):
    return orig_namespace(root, snapshot[:-8] + "fedc1234")


def run(base, name, contents, codec, level, limit=1048576):
    os.environ["ARCHIVIST_CONFIG_HOME"] = str(base / "cfg")
    origin = base / "Archive"
    origin.mkdir()
    for key, content in contents.items():
        p = origin / key
        p.write_bytes(content)
        os.utime(p, ns=(1700000000123456789,) * 2)
    app = reviewed_app(base / "Project")
    sid = approved_call(app, "scan", dict(root=str(origin)))["snapshot_id"]
    with patch.object(planning, "namespace", fixed):
        plan = approved_call(
            app,
            "plan",
            dict(
                snapshots=[sid],
                policy=dict(minimum=0, target=8000000, maximum=10000000, codec=codec, level=level),
            ),
        )
    args = dict(plan_id=plan["id"], package_id="P000001", planned=True, max_bytes=limit)

    def estimate():
        return next(
            r
            for r in app.call("estimates", dict(plan_id=plan["id"]))["rows"]
            if r["package_id"] == args["package_id"]
        )

    cold = estimate()
    logical = sum(map(len, contents.values()))
    nonempty = sum(bool(data) for data in contents.values())
    expected = logical <= args["max_bytes"]
    with patch.object(sampling, "regular_source", wraps=sampling.regular_source) as opened:
        info = app.call("preflight_sample", args)
        assert (
            info["whole"] == expected and len(info["experiments"]) == 1 and opened.call_count == 0
        )
        report = approved_call(app, "sample", args)
        assert report["sample_bytes"] == info["read_bytes"] <= args["max_bytes"]
        assert opened.call_count == info["files"] == report["sampled_files"]
        if expected:
            assert opened.call_count == nonempty
        else:
            bands = sum(bool(group["bytes"]) for group in info["population"]["groups"].values())
            assert 0 < opened.call_count <= min(nonempty, max(bands, limit // 4096))
    predicted = estimate()
    result = report["results"][0]
    assert report["whole"] == expected and len(report["results"]) == 1 and result["planned"]
    assert predicted["forecast_encoded_bytes"] == result["forecast_encoded_bytes"]
    assert not report["content_signatures"]
    build = approved_call(app, "build", dict(plan_id=plan["id"], output=str(base / "Stage")))
    root, _, refs = recovery.inspect(build["path"])
    receipt, path, _ = recovery.validate_receipt(
        root, next(r for r in refs if r["package_id"] == args["package_id"])
    )
    actual = path.stat().st_size
    assert actual == receipt["artifact_bytes"] == estimate()["forecast_encoded_bytes"]
    assert actual <= cold["estimated_artifact_bytes"] == predicted["estimated_artifact_bytes"]
    forecast = predicted["forecast_encoded_bytes"]
    if expected:
        assert actual == forecast
    return dict(
        commit=__commit__,
        product=__version__,
        case=name,
        codec=codec,
        level=level,
        files=len(contents),
        logical=logical,
        whole=expected,
        opened=opened.call_count,
        read=info["read_bytes"],
        limit=limit,
        regions=len(report["positions"]) if not expected else report["sampled_files"],
        digest=hashlib.sha256(
            b"".join(
                k.encode() + b"\0" + hashlib.sha256(v).digest() for k, v in sorted(contents.items())
            )
        ).hexdigest(),
        budget=cold["estimated_artifact_bytes"],
        cold=cold["forecast_encoded_bytes"],
        forecast=forecast,
        method=result.get("projection_method", "bands"),
        sample_sha256=report["sample_sha256"],
        actual=actual,
        error_percent=100 * (forecast - actual) / actual,
    )


def corpus():
    for shape, count in [("events", 17), ("source", 9), ("text-and-media", 24), ("image", 1)]:
        files = {}
        for i in range(count):
            n = 40441 + i * 779
            seed = f"second population {shape} {i}".encode()
            if shape == "events":
                key = f"events-{i}.json"
                s = (
                    b'{"station":"Melbourne","gauge":'
                    + str(i).encode()
                    + b',"hpa":1050,"zone":"SE"}\n'
                )
            elif shape == "source":
                key = f"module-{i}.py"
                s = b"".join(
                    f"def fn{j}(x):\n    return x * {j + i}\n\n".encode() for j in range(2500)
                )
            elif shape == "text-and-media":
                key = f"log-{i}." + ("mp4" if i % 3 else "txt")
                s = hashlib.shake_256(seed).digest(n if i % 3 else 64)
            else:
                key = "backup.img"
                n = 1300001
                s = hashlib.shake_256(seed).digest(26000)
            files[key] = (s * (n // len(s) + 1))[:n]
        yield shape, files


def budgets():
    for shape, files in corpus():
        total = sum(map(len, files.values()))
        for limit in (
            total - 37,
            total * 99 // 100,
            total * 96 // 100,
            total * 91 // 100,
            total * 80 // 100,
        ):
            for codec, level in [("gzip", 3), ("zstd", 6), ("xz", 3), ("bzip2", 6)]:
                yield shape, files, codec, level, limit


def concentrated():
    for nfiles, nbytes in ((1, 1048576), (12, 32768)):
        for frac in (1, 9):
            gap = nbytes * frac // 100
            for shape in ("end", "begin", "middle"):
                offset = {"end": nbytes - gap, "begin": 0, "middle": (nbytes - gap) // 2}[shape]
                data = {
                    f"disk-{i:02}.bin": bytes(offset)
                    + hashlib.shake_256(f"{i} noise".encode()).digest(gap)
                    + bytes(nbytes - offset - gap)
                    for i in range(nfiles)
                }
                for codec, level in [("gzip", 6), ("zstd", 3)]:
                    yield shape, data, codec, level, nfiles * (nbytes - gap)


def boundaries():
    for name, files in limits():
        for codec, level in [
            ("gzip", 6),
            ("zstd", 3),
            ("xz", 6),
            ("bzip2", 9),
            ("zip-deflate", 6),
            ("7z-lzma2", 6),
        ]:
            yield name, files, codec, level, 1 << 20


def positions():
    # Same opaque block, 25 offsets including both ends. Exercise the gaps
    # between reading regions as well as their centres.
    size = 1 << 20
    for percent in (1, 9):
        width = size * percent // 100
        block = hashlib.shake_256(b"Position holdout 1").digest(width)
        for i in range(25):
            start = (size - width) * i // 24
            file = bytes(start) + block + bytes(size - width - start)
            for codec, level in (("gzip", 6), ("zstd", 3), ("xz", 6)):
                yield f"offset-{i}", {"source.bin": file}, codec, level, size - width


if __name__ == "__main__":
    suites = {
        "boundaries": boundaries,
        "budgets": budgets,
        "concentrated": concentrated,
        "positions": positions,
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=sorted(suites))
    args = parser.parse_args()
    for case in suites[args.suite]():
        with TemporaryDirectory() as scratch:
            print(json.dumps(run(Path(scratch), *case)), flush=True)
