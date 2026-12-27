#!/bin/bash

# Install the development KiCad-Diff plugin from the same staged tree as the
# PCM package. A thin wrapper around install_plugin.py so it also works on
# Windows via Git Bash; native Windows can run `python kicad/install_plugin.py`.
#
# Usage:
#   kicad/install_plugin.sh [kicad-version ...]
#
# With no versions, installs into KiCad 7.0, 8.0, 9.0 and 10.0. Set
# KICAD_PLUGIN_DIR to override the exact destination, or KICAD_USER_DATA_DIR to
# override the versioned KiCad data root.

set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python="${KIDIFF_PYTHON:-python3}"

exec "${python}" "${script_dir}/install_plugin.py" "$@"
