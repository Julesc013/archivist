"""Optional standard PAR2 recovery files beside an ordinary encoded TAR.

PAR2 protects the payload and its member manifest. It never mutates source data,
performs automatic repair, or replaces the archive's SHA-256 verification.
"""

from __future__ import annotations

import re
import shutil
import os

from .util import hash_file, no_links, require


def check_options(percent, *, require_tool=True):
    require(
        type(percent) is int and 0 <= percent <= 100,
        "PARITY_PERCENT",
        "PAR2 redundancy must be an integer from 0 (disabled) to 100 percent",
    )
    if percent and require_tool:
        require(
            shutil.which("par2") is not None,
            "PAR2_MISSING",
            "Install par2cmdline for PAR2 sidecars",
        )
    return percent


def estimate_bytes(input_bytes, percent):
    """Planning allowance includes block rounding and index/volume metadata."""
    if not percent:
        return 0
    return (input_bytes * percent + 99) // 100 + (input_bytes + 999) // 1000 + 1024 * 1024


def create(folder, artifact, manifest, relative_folder, percent, progress, *, extra_paths=()):
    from .tooling import run_tool

    check_options(percent)
    if not percent:
        return []
    executable = shutil.which("par2")
    progress.phase("Create PAR2 recovery data")
    args = [
        executable,
        "create",
        "-q",
        "-q",
        "-m256",
        "-t2",
        "-T1",
        "-b2000",
        "-r" + str(percent),
        "-n1",
        "--",
        "recovery.par2",
        artifact.name,
        manifest.name,
    ]
    for path in extra_paths:
        require(
            no_links(path).parent == no_links(folder) and path.name == "native-streams.bin",
            "PAR2_INPUT",
            "Additional protected input must be the package's native stream object",
        )
        args.append(path.name)
    result = run_tool(args, cwd=folder, timeout=86400, progress=progress, write_targets=(folder,))
    require(
        result.returncode == 0,
        "PAR2_CREATE_FAILED",
        "PAR2 generation failed; owned partial output retained",
        evidence=result.record(),
    )
    paths = sorted(folder.glob("*.par2"))
    require(
        len(paths) == 2 and any(path.name == "recovery.par2" for path in paths),
        "PAR2_OUTPUT",
        "PAR2 must create one index and one recovery volume",
    )
    sidecars = []
    for path in paths:
        no_links(path)
        require(
            path.is_file()
            and re.fullmatch(r"recovery(?:\.vol[0-9]+\+[0-9]+)?\.par2", path.name) is not None,
            "PAR2_OUTPUT",
            "Unexpected PAR2 output file",
            path=str(path),
        )
        with path.open("r+b") as stream:
            stream.flush()
            os.fsync(stream.fileno())
        sidecars.append(
            {
                "path": relative_folder + "/" + path.name,
                "bytes": path.stat().st_size,
                "sha256": hash_file(path, progress),
                "role": "par2-index" if path.name == "recovery.par2" else "par2-volume",
            }
        )
    progress.phase("Verify PAR2 recovery data")
    result = run_tool(
        [executable, "verify", "-q", "-q", "-m256", "-t2", "-T1", "--", "recovery.par2"],
        cwd=folder,
        timeout=86400,
        progress=progress,
    )
    require(
        result.returncode == 0,
        "PAR2_VERIFY_FAILED",
        "Generated PAR2 failed its own check",
        evidence=result.record(),
    )
    return sidecars
