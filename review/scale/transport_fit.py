"""Count simulated tape placements, including each final control record. No device I/O."""

from __future__ import annotations

import argparse
import json
import platform
import time
from unittest.mock import patch

from archivist import __commit__, tape_transport as tape, transport_reader as reader


def group(index):
    return {
        "group_id": f"{index:064x}",
        "bytes": (1 + index % 101) * 10240,
        "required_features": [reader.PATH_FEATURE] if index % 19 == 13 else [],
    }


def exercise(count):
    set_id = "a" * 32
    loads = 0
    original = tape._bootstrap_objects

    def observe():
        nonlocal loads
        loads += 1
        return original()

    def empty(sequence):
        return dict(
            groups=[], capacity=10**14, reserve=123, sequence=sequence, volume_id=f"{sequence:032x}"
        )

    start = time.monotonic()
    with patch.object(tape, "_bootstrap_objects", observe):
        if hasattr(tape, "_VolumeFit"):
            helpers = tape._bootstrap_objects()
            fits = [tape._VolumeFit(empty(1), set_id, helpers)]
            for index in range(count):
                item = group(index)
                if not fits[-1].place(item):
                    fits.append(tape._VolumeFit(empty(len(fits) + 1), set_id, helpers))
                    assert fits[-1].place(item)
            volumes = [(fit.volume, fit.total) for fit in fits]
        else:
            volume = empty(1)
            for index in range(count):
                item = group(index)
                length = tape._volume_length(volume, volume["groups"] + [item], set_id, 1)
                assert length <= volume["capacity"] - volume["reserve"]
                volume["groups"].append(item)
            volumes = [(volume, length)]
    seconds = time.monotonic() - start
    sizes = []
    consumed = 0
    for volume, total in volumes:
        groups = volume["groups"]
        head, tail = tape._volume_records(volume, groups, set_id, volume["sequence"])
        assert all(item == group(consumed + i) for i, item in enumerate(groups))
        consumed += len(groups)
        expected = (
            tape.tar_length(tape._bootstrap_entries(head))
            + sum(g["bytes"] for g in groups)
            + tape.tar_length([tape._control("TERMINAL.json", tail)])
        )
        assert expected == total
        bootstrap, terminal = len(reader.canonical(head)), len(reader.canonical(tail))
        assert max(bootstrap, terminal) <= reader.MAX_JSON
        assert len(groups) + 2 <= reader.MAX_FILES
        sizes.append(
            dict(groups=len(groups), total=total, bootstrap_json=bootstrap, terminal_json=terminal)
        )
    assert consumed == count
    print(
        json.dumps(
            dict(
                commit=__commit__,
                python=platform.python_version(),
                platform=platform.platform(),
                groups=count,
                seconds=seconds,
                helper_loads=loads,
                encoded_volumes=sizes,
            )
        ),
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("counts", nargs="+", type=int)
    options = parser.parse_args()
    if not __debug__ or min(options.counts) < 1:
        parser.error("Enable assertions and supply positive group counts")
    for count in options.counts:
        exercise(count)
