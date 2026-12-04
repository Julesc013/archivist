#!/usr/bin/env bash
# Configure only disposable Linux Actions runners, before any apt consumers.
set -euo pipefail
if [[ "${GITHUB_ACTIONS:-}" != "true" || "${RUNNER_OS:-}" != "Linux" ]]; then
  echo "This provisioning helper requires a Linux GitHub Actions runner." >&2
  exit 1
fi

# A failed Azure mirror exhausted a complete qualification job before tests.
# Keep Ubuntu's signed repositories, use its primary archive, and bound stalls.
sudo "$(command -v python)" - <<'PY'
from pathlib import Path
import re

# Ubuntu 22.04 runners can store the selected URLs behind a mirror+file URI;
# rewriting only source-list entries leaves their Azure mirror active.
paths = [Path("/etc/apt/sources.list"), Path("/etc/apt/apt-mirrors.txt")]
paths.extend(sorted(Path("/etc/apt/sources.list.d").glob("*.list")))
paths.extend(sorted(Path("/etc/apt/sources.list.d").glob("*.sources")))
for path in paths:
    if not path.is_file():
        continue
    original = path.read_text(encoding="utf-8")
    updated = re.sub(
        r"https?://azure\.archive\.ubuntu\.com/ubuntu(?=/|\s|$)",
        "https://archive.ubuntu.com/ubuntu",
        original,
    )
    if updated != original:
        path.write_text(updated, encoding="utf-8")
PY
sudo tee /etc/apt/apt.conf.d/80archivist-qualification >/dev/null <<'APT'
Acquire::Retries "2";
Acquire::http::Timeout "30";
Acquire::https::Timeout "30";
APT::Update::Error-Mode "any";
APT
