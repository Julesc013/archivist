#!/usr/bin/env bash
# Configure only disposable Linux Actions runners, before any apt consumers.
set -euo pipefail
if [[ "${GITHUB_ACTIONS:-}" != "true" || "${RUNNER_OS:-}" != "Linux" ]]; then
  echo "This provisioning helper requires a Linux GitHub Actions runner." >&2
  exit 1
fi

# A failed Azure mirror exhausted a job; an unused Microsoft vendor feed
# later returned HTTP 403. Keep required signed Ubuntu repositories and strict
# apt error handling; do not make unrelated feeds release prerequisites.
sudo env GITHUB_ACTIONS="$GITHUB_ACTIONS" RUNNER_OS="$RUNNER_OS" "$(command -v python)" "$(dirname "$0")/configure_apt_sources.py"
sudo tee /etc/apt/apt.conf.d/80archivist-qualification >/dev/null <<'APT'
Acquire::Retries "2";
Acquire::http::Timeout "30";
Acquire::https::Timeout "30";
APT::Update::Error-Mode "any";
APT
