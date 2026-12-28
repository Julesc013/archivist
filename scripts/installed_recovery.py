"""Qualify a portable installation and an installed wheel with identical data."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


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
    env = clean_environment()
    env["ARCHIVIST_CONFIG_HOME"] = str(working / "settings")

    def cli(*arguments):
        run = execute(command + global_options + list(arguments), unrelated, env=env)
        result = json.loads(run.stdout)
        transcript.append({"command": str(arguments[0]), "result": result})
        return result

    scan = cli("scan", source, "--backend", "filesystem", "--hash-files")
    offline = source.rename(working / "offline")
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
    check(plan["counts"]["exact_once"], "Offline plan did not cover each file once")
    offline.rename(source)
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

    # Only fixture-owned trees disappear. The second transfer must use the
    # recorded first copy, even if an installation still has its own reader.
    locations = [working / "first", working / "last"]
    previous = None
    for folder in locations:
        dest = cli("dest", folder, "--label", folder.name)
        origin = ["--source-replica", previous["replica_id"]] if previous else []
        receipt = cli("copy", bundle, "--destination", dest["id"], *origin)
        check(receipt["state"] == "COPY_READBACK", "Copy did not complete readback")
        if previous:
            check(
                previous["replica_id"] != receipt["replica_id"]
                and previous["verification"]["catalogue_sha256"]
                == receipt["verification"]["catalogue_sha256"],
                "Copy identities or catalogues disagree",
            )
        else:
            bundle.rename(working / "staging-offline")
        previous = receipt
        bundle = Path(receipt["path"])
        check(folder.resolve() in bundle.resolve(strict=True).parents, "Unexpected replica path")
        check(sha256(bundle / "RESTORE.py") == expected_reader, "Copy changed the reader")
    locations[0].rename(working / "first-offline")
    shutil.rmtree(workspace)
    readbacks = sum(
        row["command"] == "copy" and row["result"]["state"] == "COPY_READBACK" for row in transcript
    )
    return (working, bundle, namespace, payloads, chosen, readbacks), transcript


def restore_archive(archive, unrelated):
    """Use the last copy alone. Installation checks also remove the installed program."""
    working, bundle, namespace, payloads, chosen, readbacks = archive
    scratch = working / "recovery-scratch"
    scratch.mkdir()
    for partial in (True, False):
        output = working / ("selected" if partial else "restored")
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
        "copy_readbacks": readbacks,
    }


def rehearse():
    """Exercise a trusted portable extraction without accepting input or output paths."""
    kit = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="archivist-check-") as tmp:
        base = Path(tmp).resolve()
        work = base / "trial"
        work.mkdir()
        command = [sys.executable, "-ISB", kit / "archivist.py"]
        env = clean_environment()
        env["ARCHIVIST_CONFIG_HOME"] = str(work / "settings")
        doctor = json.loads(
            execute(
                command + ["--workspace", work / "workspace", "--json", "doctor"], base, env=env
            ).stdout
        )
        archive, transcript = create_archive(
            work, command, base, sha256(kit / "source/recovery.py")
        )
        result = restore_archive(archive, base)
    check(not base.exists(), "Trial directory was not removed")
    return {
        "version": doctor["version"],
        "source_commit": doctor["source_commit"],
        "available_cpus": doctor["resources"]["available_cpus"],
        "headroom_bytes": doctor["resources"]["headroom_bytes"],
        "operations": [row["command"] for row in transcript],
        "temporary_directory_removed": True,
        **result,
    }


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("Run without arguments. Only generated temporary files are used.")
    print(json.dumps(rehearse(), indent=2))
