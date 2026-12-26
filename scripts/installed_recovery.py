"""Qualify a portable installation and an installed wheel with identical data."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys


def check(condition, message):
    if not condition:
        raise ValueError(message)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def clean_environment():
    env = dict(os.environ)
    for name in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
        env.pop(name, None)
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONSAFEPATH"] = "1"
    env["PIP_NO_INDEX"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    return env


def execute(command, cwd, *, input_text=None, env=None, timeout=120):
    result = subprocess.run(
        [str(value) for value in command],
        cwd=cwd,
        env=clean_environment() if env is None else env,
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if result.returncode:
        raise RuntimeError(
            "Command failed ("
            + str(result.returncode)
            + "): "
            + str(command)
            + "\n"
            + result.stdout[-4000:]
            + "\n"
            + result.stderr[-4000:]
        )
    return result


def create_archive(working, command, unrelated, expected_reader):
    """Run an installed CLI in a disposable tree and remove its inputs before recovery."""
    source, workspace, bundle = (working / name for name in ("input", "workspace", "archive-set"))
    source.mkdir()
    payloads = {
        "Projects/readme.txt": b"Installed archive recovery fixture.\n",
        "Photos/caf\u00e9.txt": "Unicode filename, ordinary bytes.\n".encode("utf-8"),
        "binary.bin": bytes(range(256)) * 8,
    }
    for name, content in payloads.items():
        target = source / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    # A normalizing filesystem can return a decomposed spelling. Select the
    # exact name seen by the scanner and require that spelling on readback.
    (photo,) = (source / "Photos").iterdir()
    requested = "Photos/café.txt"
    check(photo.samefile(source / requested), "Source photo identity changed")
    chosen = photo.relative_to(source).as_posix()
    payloads[chosen] = payloads.pop(requested)
    (source / "Projects/empty").mkdir()
    global_options = ["--workspace", workspace, "--quiet", "--json", "--yes"]
    transcript = []

    def cli(*arguments):
        result = json.loads(execute(command + global_options + list(arguments), unrelated).stdout)
        transcript.append({"command": str(arguments[0]), "result": result})
        return result

    scan = cli("scan", source, "--backend", "filesystem", "--hash-files")
    plan = cli(
        "plan",
        scan["snapshot_id"],
        "--minimum",
        "0",
        "--target",
        "1048576",
        "--maximum",
        "2097152",
        "--codec",
        "none",
    )
    built = cli("build", plan["id"], "--output", bundle, "--yes")
    verified = cli("verify", bundle)
    check(
        built["state"] == "COMPLETE" and verified["state"] == "CONTENTS_VERIFIED",
        "Installed CLI did not complete the archive flow",
    )
    check(
        sha256(bundle / "RESTORE.py") == expected_reader,
        "Archive did not copy the authoritative installed recovery reader",
    )
    index = json.loads((bundle / "ARCHIVE.json").read_text(encoding="utf-8"))
    namespace = index["sources"][0]["namespace"]
    shutil.rmtree(source)
    shutil.rmtree(workspace)
    return (bundle, namespace, payloads, chosen), transcript


def restore_archive(archive, unrelated):
    """Run only after the caller has removed the installed program."""
    bundle, namespace, payloads, chosen = archive
    scratch = bundle.parent / "recovery-scratch"
    scratch.mkdir()
    for partial in (True, False):
        output = bundle.parent / ("selected" if partial else "restored")
        command = [
            sys.executable,
            "-I",
            "-S",
            bundle / "RESTORE.py",
            bundle,
            "--to",
            output,
            "--yes",
            "--scratch",
            scratch,
        ]
        if partial:
            command.extend(["--member", namespace + "/" + chosen])
        recovered = json.loads(execute(command, unrelated).stdout)
        check(recovered["state"] == "RESTORED_VERIFIED", "Reader did not verify recovery")
        expected = {chosen: payloads[chosen]} if partial else payloads
        tree = {namespace, namespace + "/Photos"}
        if not partial:
            tree.update((namespace + "/Projects", namespace + "/Projects/empty"))
        for name, content in expected.items():
            tree.add(namespace + "/" + name)
            check(
                (output / namespace / name).read_bytes() == content,
                "Standalone restored bytes differ: " + name,
            )
        actual = {p.relative_to(output).as_posix() for p in output.rglob("*")}
        check(
            actual == tree, "Standalone restore produced a different tree: " + repr(actual ^ tree)
        )
        check(not any(scratch.iterdir()), "Reader left temporary recovery files")
    return {
        "state": recovered["state"],
        "files": len(payloads),
        "logical_bytes": sum(map(len, payloads.values())),
        "empty_directories": 1,
        "selected_files": 1,
        "selected_bytes": len(payloads[chosen]),
        "helper_sha256": sha256(bundle / "RESTORE.py"),
        "interpreter_flags": ["-I", "-S"],
        "scratch_empty": True,
    }
