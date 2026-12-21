#!/usr/bin/env python3
"""Write the shields.io endpoint badge for a released version.

Usage:
  stamp_badge.py --release VERSION DEST
"""

import json
import sys


def release_badge(version):
    """Build the shields.io endpoint badge for a released version."""

    return {
        "schemaVersion": 1,
        "label": "release",
        "message": version,
        "color": "blue",
    }


def write_badge(badge, dest):
    with open(dest, "w", encoding="utf-8") as handle:
        json.dump(badge, handle, ensure_ascii=False)
        handle.write("\n")


def main(argv):
    if len(argv) != 4 or argv[1] != "--release":
        print("usage: stamp_badge.py --release VERSION DEST", file=sys.stderr)
        return 2
    write_badge(release_badge(argv[2]), argv[3])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
