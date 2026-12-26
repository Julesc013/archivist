#!/usr/bin/env bash
# Invoke only after prepare_release.py or check_downloads.py verifies all eight files.
set -euo pipefail

assets=${1:?Supply the verified asset directory}
prefix=${2:?Supply a new report prefix}
product="$(python archivist.py --version)"
package="$(python -c 'from archivist import __package_version__; print(__package_version__)')"

python scripts/check_release.py "$assets/archivist-$product.zip" \
  "$assets/archivist-$product.tar.gz" --json-out "$prefix-portable.json"
python scripts/check_python_distribution.py \
  --wheel "$assets/archivist_archive-$package-py3-none-any.whl" \
  --sdist "$assets/archivist_archive-$package.tar.gz" --output "$prefix-python"
