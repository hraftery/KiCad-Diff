#!/usr/bin/env python3
"""Stamp a release version into a shields.io endpoint badge document.

Usage:
  stamp_badge.py VERSION SOURCE DEST
  stamp_badge.py --release VERSION DEST

The first form reads the badge JSON at SOURCE and writes it to DEST with
VERSION prefixed to its message, for example "12 passed" becomes
"v1.2.3 \u00b7 12 passed". The second writes the release version badge.
"""

import json
import sys


def stamp_badge(badge, version):
    """Return a copy of a badge document with the version in its message."""

    stamped = dict(badge)
    stamped["message"] = "{} \u00b7 {}".format(version, stamped["message"])
    return stamped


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
    if len(argv) == 4 and argv[1] == "--release":
        write_badge(release_badge(argv[2]), argv[3])
        return 0
    if len(argv) != 4:
        print(
            "usage: stamp_badge.py VERSION SOURCE DEST\n"
            "       stamp_badge.py --release VERSION DEST",
            file=sys.stderr,
        )
        return 2
    version, source, dest = argv[1:]
    with open(source, encoding="utf-8") as handle:
        badge = json.load(handle)
    write_badge(stamp_badge(badge, version), dest)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
