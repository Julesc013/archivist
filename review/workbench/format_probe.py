"""Disposable design comparison only. No Archivist process or user files.

Linux, Python 3.12, GNU tar, Info-ZIP unzip, zstd, libarchive-c 5.3,
py7zr 1.1.4. Emit results to stdout. Leave the working tree unchanged.
"""

import hashlib
import importlib.metadata as meta
import io
import json
import platform
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path

import libarchive
import py7zr


def run(*args, cwd=None):
    return subprocess.run(
        args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=30
    ).stdout


def test(base):
    normal = {
        "plain.txt": b"archivist\n",
        "data/empty": b"",
        "data/mix.bin": bytes(range(256)) * 16,
    }
    wide = {**normal, "data/東京.txt": b"name test", "a" * 140 + "/" + "b" * 135: b"long path"}
    rows = []

    def check(blob, expected, producer, kind, decoder):
        with libarchive.memory_reader(blob) as archive:
            items = [(entry.pathname, b"".join(entry.get_blocks())) for entry in archive]
        if len(items) != len(expected) or dict(items) != expected:
            raise RuntimeError((producer, kind, "native decoded data mismatch"))
        if decoder == "tarfile":
            with tarfile.open(fileobj=io.BytesIO(blob), mode="r:*") as archive:
                others = [(e.name, archive.extractfile(e).read()) for e in archive]
            if len(others) != len(expected) or dict(others) != expected:
                raise RuntimeError(kind)
        elif decoder == "GNU tar":
            for name, data in expected.items():
                result = subprocess.run(
                    ["tar", "-xOf", "-", "--", name],
                    input=blob,
                    capture_output=True,
                    check=True,
                    timeout=30,
                )
                if result.stdout != data:
                    raise RuntimeError(name)
        elif decoder == "unzip":
            p = base / "check.zip"
            p.write_bytes(blob)
            for name, data in expected.items():
                if run("unzip", "-p", str(p), name) != data:
                    raise RuntimeError(name)
        rows.append(
            dict(
                format=kind,
                writer=producer,
                readers=["libarchive"] + ([decoder] if decoder else []),
                entries=len(items),
                bytes=len(blob),
                sha256=hashlib.sha256(blob).hexdigest(),
                result="same names and contents",
            )
        )

    for name, data in wide.items():
        p = base / name
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(data)
    for kind in ("v7", "ustar", "gnu", "pax"):
        files = normal if kind in ("v7", "ustar") else wide
        blob = run("tar", "--format=" + kind, "-cf", "-", "--", *files, cwd=base)
        check(blob, files, "GNU tar", kind, "tarfile")
    for kind, fmt in (
        ("ustar", tarfile.USTAR_FORMAT),
        ("gnu", tarfile.GNU_FORMAT),
        ("pax", tarfile.PAX_FORMAT),
    ):
        files = normal if kind == "ustar" else wide
        for codec in ["none", "gzip", "zstd"] if kind == "pax" else ["none"]:
            stream = io.BytesIO()
            with tarfile.open(
                mode="w:gz" if codec == "gzip" else "w", fileobj=stream, format=fmt
            ) as archive:
                for name in files:
                    archive.add(base / name, arcname=name, recursive=False)
            blob = stream.getvalue()
            if codec == "zstd":
                blob = subprocess.run(
                    ["zstd", "-q", "-c"], input=blob, capture_output=True, check=True, timeout=30
                ).stdout
            check(
                blob, files, "tarfile", kind + " / " + codec, "GNU tar" if codec == "none" else None
            )
    for kind, method in (("store", zipfile.ZIP_STORED), ("deflate", zipfile.ZIP_DEFLATED)):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", compression=method) as archive:
            for name, data in normal.items():
                archive.writestr(name, data)
        check(stream.getvalue(), normal, "zipfile", "zip / " + kind, "unzip")
    for kind, method in (("copy", py7zr.FILTER_COPY), ("lzma2", py7zr.FILTER_LZMA2)):
        p = base / "test.7z"
        with py7zr.SevenZipFile(p, "w", filters=[{"id": method}]) as archive:
            for name in wide:
                archive.write(base / name, arcname=name)
        check(p.read_bytes(), wide, "py7zr", "7z / " + kind, None)
    # ZIP64 count threshold with no large file or disk expansion.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", allowZip64=True) as archive:
        for i in range(65536):
            archive.writestr(f"e{i:05d}", b"")
    with libarchive.memory_reader(buf.getvalue()) as archive:
        count = 0
        for i, entry in enumerate(archive):
            if entry.pathname != f"e{i:05d}" or entry.size != 0:
                raise RuntimeError(i)
            count += 1
    if count != 65536 or b"PK\x06\x06" not in buf.getvalue()[-256:]:
        raise RuntimeError("No ZIP64 directory evidence")
    rows.append(
        dict(
            format="zip64 / count",
            writer="zipfile",
            readers=["libarchive"],
            entries=count,
            result="names and empty lengths match",
            bytes=len(buf.getvalue()),
        )
    )
    return rows


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        report = dict(
            python=platform.python_version(),
            system=platform.system(),
            gnu=run("tar", "--version").splitlines()[0].decode(),
            unzip=run("unzip", "-v").splitlines()[0].decode(),
            zstd=run("zstd", "--version").decode().strip(),
            packages={k: meta.version(k) for k in ("libarchive-c", "py7zr")},
            trials=test(Path(folder)),
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
