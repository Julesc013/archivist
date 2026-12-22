"""Check and summarise the sealed 175-build projection experiment."""

import json
from pathlib import Path
import sys


def summarize(rows):
    assert rows
    total = sum(r["actual"] for r in rows)
    errors = {
        key: round(100 * sum(abs(r[key] - r["actual"]) for r in rows) / total, 3)
        for key in ("cold", "sampled")
    }
    return {
        "builds": len(rows),
        "weighted_absolute_error_percent": errors,
        "source_read_percent": round(
            100 * sum(r["read"] for r in rows) / sum(r["logical"] for r in rows), 3
        ),
        "underestimates": sum(r["sampled"] < r["actual"] for r in rows),
        "largest_shortfall": max(0, max(r["actual"] - r["sampled"] for r in rows)),
        "over_budget": sum(r["actual"] > r["budget"] for r in rows),
    }


def check(path):
    header, *rows = map(json.loads, path.read_text().splitlines())
    cases = sorted({r["case"] for r in rows})
    caps = sorted({r["limit"] for r in rows})
    assert len(cases) == 5 and caps == [98304, 524288, 2097152]
    assert len(rows) == len({(r["case"], r["codec"], r["level"], r["limit"]) for r in rows}) == 175
    assert all(0 < r["read"] <= min(r["limit"], r["logical"]) for r in rows)
    series = {}
    for case in [*cases, "all"]:
        subset = [r for r in rows if r["case"] == case or case == "all"]
        group = {}
        for cap in caps:
            methods = [r for r in subset if r["at_default"] and r["level"] and r["limit"] == cap]
            assert len(methods) == (30 if case == "all" else 6)
            group[cap] = summarize(methods)
        series[case] = group
    return {
        "commit": header["commit"],
        "all_builds": summarize(rows),
        "compressed_defaults": series,
    }


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    print(json.dumps(check(Path(sys.argv[1])), indent=2))
