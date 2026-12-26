"""Run unchanged cases against two clean checkouts with one fixed source corpus.

Use python -I -B stream_forecasts.py IMPLEMENTATION CORPUS. Each case builds a
new verified archive. Match input digests, settings, budgets and encoded bytes.
Report the read counts separately when coverage changes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
import tempfile
import time
from unittest import mock


def revision(directory):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(directory), *args], text=True).strip()

    if git("status", "--porcelain"):
        raise ValueError("Run on clean checkouts only")
    return git("rev-parse", "HEAD")


def workloads(corpus, bench):
    for dirname, ext in (("source", ".py"), ("docs", ".md")):
        files = sorted((corpus / dirname).rglob("*" + ext))
        yield dirname + "-32", {str(i) + p.suffix: p.read_bytes() for i, p in enumerate(files[:32])}
    yield (
        "small-long-mixed",
        {
            "document-" + "a" * 120 + ".csv": b"aa,bb,cc\\n" * 160,
            "raw": bytes(range(256)) * 320,
            "index.xml": b"<log><seq>3</seq></log>" * 3200,
            "foto.png": b"abcd" * 90,
            "empty": b"",
            "測試.txt": b"hello" * 873,
        },
    )
    yield from bench.holdout()
    yield from bench.validation()


def fixed_namespace(planning):
    """Preserve production naming except the per-scan suffix in these one-source trials."""
    namespace = planning.namespace

    def fixed(source, snapshot):
        return namespace(source, snapshot[:-8] + "fedc1234")

    return mock.patch.object(planning, "namespace", fixed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("corpus", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--planned", action="store_true", help="Use the automatic planned setting")
    modes.add_argument(
        "--whole", action="store_true", help="Measure the planned setting on every nonempty file"
    )
    args = parser.parse_args()
    checkout = args.checkout.resolve()
    impl = revision(checkout)
    corpus = revision(args.corpus)
    sys.path.insert(0, str(checkout))
    from scripts import benchmark_projection as bench
    from archivist import planning, sampling

    limit = 32 * 1024**2
    print(
        json.dumps(
            dict(
                commit=impl,
                corpus=corpus,
                limit=limit,
                whole=args.whole,
                planned=args.planned,
                python=platform.python_version(),
                sqlite=sqlite3.sqlite_version,
                zstd=subprocess.check_output(["zstd", "--version"], text=True).strip(),
            )
        ),
        flush=True,
    )
    original = sampling._measure
    # Historical builds exposed sample(), current reviews use apply().
    # Observe the complete operation on either side of that interface change.
    entry = "apply" if hasattr(sampling, "apply") else "sample"
    trial = getattr(sampling, entry)
    for name, files in workloads(args.corpus, bench):
        check = hashlib.sha256()
        for key, value in files.items():
            check.update(key.encode() + b"\\0" + hashlib.sha256(value).digest())
        for codec in ("gzip", "xz", "zstd", "bzip2", "zip-deflate", "7z-lzma2"):
            calls = []
            timing = {}

            def sample(*pos, **kwargs):
                start = time.perf_counter()
                report = trial(*pos, **kwargs)
                timing["sample_seconds"] = time.perf_counter() - start
                timing["opened"] = report["sampled_files"]
                timing["report_bytes"] = len(sampling.canonical(report))
                return report

            def counted(data, method, *pos, **kwargs):
                calls.append(method)
                return original(data, method, *pos, **kwargs)

            with tempfile.TemporaryDirectory() as base, mock.patch.object(
                sampling, "_measure", counted
            ), mock.patch.object(sampling, entry, sample):
                with fixed_namespace(planning):
                    result = bench.measure(
                        Path(base).resolve(),
                        name,
                        files,
                        codec,
                        whole=args.whole,
                        limit=limit,
                        planned=args.planned,
                    )
                result.update(
                    input_digest=check.hexdigest(),
                    roundtrips=len(calls),
                    recipe_roundtrips=calls.count(codec),
                    **timing,
                )
                print(json.dumps(result), flush=True)
    if revision(checkout) != impl or revision(args.corpus) != corpus:
        raise ValueError("Inputs changed")


if __name__ == "__main__":
    main()
