"""Model volume comparisons without mounting media. Use the target kit on PYTHONPATH."""

from __future__ import annotations

import json
from pathlib import Path
import platform
import sys
import time
from unittest import mock

from archivist import __commit__, source_media, source_media_native
from archivist.util import Problem, canonical


def identity(name):
    return {
        "platform": "model",
        "volume": "volume-" + name,
        "pool": "pool-" + name,
        "backing": ["disk-" + name],
        "driver": "model",
        "kind": "filesystem",
        "node": {},
    }


def exercise(count):
    policy = source_media.empty()
    policy["assignments"] = [
        {"root": str(Path.cwd().anchor) + "source-" + str(i), "identity": identity(str(i))}
        for i in range(count)
    ]
    targets = [{"path": "stage-" + str(i), "role": "staging"} for i in range(count)]
    observations = [0]

    def observe(path, *, device):
        assert not device
        observations[0] += 1
        return identity(path)

    with mock.patch.object(source_media_native, "observe", observe):
        started = time.perf_counter()
        source_media.require_targets(targets, policy, recheck_sources=False)
        duration = time.perf_counter() - started
        assert observations[0] == count
        last = policy["assignments"][-1]
        last["identity"]["backing"] = identity(targets[-1]["path"])["backing"]
        try:
            source_media.require_targets(targets, policy, recheck_sources=False)
        except Problem as refused:
            assert refused.code == "SOURCE_MEDIA_PROTECTED"
            assert refused.detail["source"] == last["root"]
            assert refused.detail["target"] == targets[-1]["path"]
        else:
            raise AssertionError("Final backing conflict missed")
        assert observations[0] == 2 * count
    return dict(
        sources=count,
        targets=count,
        policy_bytes=len(canonical(policy)) + 1,
        disjoint_seconds=round(duration, 6),
        final_conflict_refused=True,
    )


if __name__ == "__main__":
    print(
        json.dumps(
            dict(
                commit=__commit__,
                platform=platform.platform(),
                python=sys.version.split()[0],
                native_devices=False,
                runs=[exercise(size) for size in (1, 64, 640, 2048)],
            )
        )
    )
