"""Bounded, cancellable execution of optional native tools; never a shell."""

from __future__ import annotations

from . import execution_evidence

import hashlib
import os
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Mapping, Optional, Sequence

from .util import Problem, require


@dataclass(frozen=True)
class ToolResult:
    argv: tuple
    returncode: Optional[int]
    stdout: str
    stderr: str
    stdout_sha256: str
    stderr_sha256: str
    elapsed_seconds: float
    truncated: bool = False

    def record(self) -> dict:
        return {
            "argv": list(self.argv),
            "returncode": self.returncode,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "stdout_sha256": self.stdout_sha256,
            "stderr_sha256": self.stderr_sha256,
            "elapsed_seconds": self.elapsed_seconds,
            "truncated": self.truncated,
        }


def run_tool(
    argv: Sequence[str],
    *,
    timeout: float = 30,
    progress=None,
    output_limit: int = 262144,
    env: Optional[Mapping[str, str]] = None,
    cwd=None,
    pass_fds: Sequence[int] = (),
    write_targets=(),
) -> ToolResult:
    """Run explicit arguments and retain at most output_limit bytes in total.

    stdout/stderr are UTF-8 text with replacement for undecodable diagnostics;
    their SHA-256 fields cover the retained bytes. On output overflow those
    digests describe truncated evidence, never a complete process transcript.
    env is a set of overrides on the current environment. Cancellation, timeout
    and excess output terminate and reap only this owned process. Native tools
    used here must not delegate work to detached background processes.
    pass_fds is an explicit POSIX-only allowlist used by owned native adapters;
    no other descriptors are inherited.
    write_targets names paths or descriptors that this child will mutate. An
    active application scope rechecks them immediately before launch; this is
    destination validation, not an operating-system sandbox for the child.
    """
    require(
        not isinstance(argv, (str, bytes))
        and 0 < len(argv) <= 256
        and all(isinstance(v, str) and "\0" not in v and len(v) <= 32768 for v in argv),
        "TOOL_ARGUMENTS",
        "Native tools require a bounded explicit argument list",
    )
    require(
        isinstance(timeout, (int, float)) and 0 < timeout <= 7 * 86400,
        "TOOL_TIMEOUT",
        "Native-tool timeout must be positive and no more than seven days",
    )
    require(
        type(output_limit) is int and 1024 <= output_limit <= 16 * 1024 * 1024,
        "TOOL_OUTPUT_LIMIT",
        "Native-tool output limit must be between 1 KiB and 16 MiB",
    )
    require(
        isinstance(pass_fds, (tuple, list))
        and len(pass_fds) <= 16
        and all(type(descriptor) is int and descriptor >= 3 for descriptor in pass_fds)
        and len(set(pass_fds)) == len(pass_fds)
        and (not pass_fds or os.name == "posix"),
        "TOOL_DESCRIPTORS",
        "Native descriptor inheritance requires a bounded POSIX allowlist",
    )
    if progress:
        progress.check()
    require(
        isinstance(write_targets, (tuple, list)) and len(write_targets) <= 32,
        "TOOL_WRITE_TARGETS",
        "Native writes require a bounded explicit target list",
    )
    environment = os.environ.copy()
    if env:
        environment.update(env)
    started = time.monotonic()
    try:
        if write_targets:
            from . import write_access

            if write_access.active():
                for target in write_targets:
                    write_access.require_write(target)
        process = execution_evidence.start(
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            cwd=cwd,
            env=environment,
            **({"pass_fds": tuple(pass_fds)} if pass_fds else {}),
        )
    except OSError as exc:
        raise Problem(
            "TOOL_START", "Could not start the native tool", tool=argv[0], error=str(exc)
        ) from exc
    buffers = [bytearray(), bytearray()]
    hashes = [hashlib.sha256(), hashlib.sha256()]
    lock = threading.Lock()
    overflow = threading.Event()
    stream_failed = threading.Event()

    def read_stream(stream, index):
        try:
            while True:
                block = stream.read(65536)
                if not block:
                    return
                with lock:
                    available = max(0, output_limit - sum(map(len, buffers)))
                    retained = block[:available]
                    hashes[index].update(retained)
                    buffers[index].extend(retained)
                    if len(block) > available:
                        overflow.set()
                        return
        except (OSError, ValueError):
            stream_failed.set()

    readers = [
        threading.Thread(target=read_stream, args=(process.stdout, 0), daemon=True),
        threading.Thread(target=read_stream, args=(process.stderr, 1), daemon=True),
    ]
    started_readers = []

    def stop():
        if process.poll() is None:
            try:
                process.terminate()
            except OSError:
                if process.poll() is None:
                    # A failed graceful signal must not skip the final attempt
                    # to stop this exact owned child.
                    try:
                        process.kill()
                    except OSError:
                        if process.poll() is None:
                            raise
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                except OSError:
                    if process.poll() is None:
                        raise
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired as exc:
                    raise Problem(
                        "TOOL_STOP_TIMEOUT",
                        "The owned process has not exited after termination and kill requests",
                        pid=process.pid,
                    ) from exc

    failure = None
    try:
        for reader in readers:
            reader.start()
            started_readers.append(reader)
        while process.poll() is None:
            if progress:
                progress.check()
            require(
                not overflow.is_set(), "TOOL_OUTPUT_LIMIT", "Native tool exceeded its output limit"
            )
            require(not stream_failed.is_set(), "TOOL_OUTPUT", "Cannot read native-tool output")
            require(time.monotonic() - started < timeout, "TOOL_TIMEOUT", "Native tool timed out")
            try:
                process.wait(timeout=0.05)
            except subprocess.TimeoutExpired:
                pass
    except BaseException as exc:
        failure = exc
    finally:
        try:
            stop()
        except Exception as exc:
            if failure is None:
                failure = exc
            elif isinstance(failure, Problem):
                failure.detail["tool_cleanup_error"] = str(exc)[:500]
        for reader in started_readers:
            reader.join(timeout=2)
        # FileIO is unbuffered, so closing it does not wait for a Python read lock.
        process.stdout.close()
        process.stderr.close()
    with lock:
        result = ToolResult(
            tuple(argv),
            process.returncode,
            bytes(buffers[0]).decode("utf-8", "replace"),
            bytes(buffers[1]).decode("utf-8", "replace"),
            hashes[0].hexdigest(),
            hashes[1].hexdigest(),
            round(time.monotonic() - started, 6),
            overflow.is_set(),
        )
    if failure is not None:
        if isinstance(failure, Problem):
            failure.detail["tool_result"] = result.record()
        raise failure
    require(
        not result.truncated,
        "TOOL_OUTPUT_LIMIT",
        "Native tool exceeded its output limit",
        tool_result=result.record(),
    )
    require(
        not stream_failed.is_set() and not any(reader.is_alive() for reader in readers),
        "TOOL_OUTPUT",
        "Native-tool output did not close cleanly",
        tool_result=result.record(),
    )
    if progress:
        progress.check()
    return result
