#!/bin/bash

# Install the development KiCad-Diff plugin from the same staged tree as the
# PCM package. A thin wrapper around install_plugin.py so it also works on
# Windows via Git Bash; native Windows can run `python kicad/install_plugin.py`.
#
# Usage:
#   kicad/install_plugin.sh [kicad-version ...]
#
# See install_plugin.py for options.

set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python="${KIDIFF_PYTHON:-python3}"

exec "${python}" "${script_dir}/install_plugin.py" "$@"
