#!/usr/bin/env python3
"""Stamp a release version into a shields.io endpoint badge document.

Usage: stamp_badge.py VERSION SOURCE DEST

Reads the badge JSON at SOURCE and writes it to DEST with VERSION prefixed to
its message, for example "12 passed" becomes "v1.2.3 \u00b7 12 passed".
"""

import json
import sys


def stamp_badge(badge, version):
    """Return a copy of a badge document with the version in its message."""

    stamped = dict(badge)
    stamped["message"] = "{} \u00b7 {}".format(version, stamped["message"])
    return stamped


def main(argv):
    if len(argv) != 4:
        print("usage: stamp_badge.py VERSION SOURCE DEST", file=sys.stderr)
        return 2
    version, source, dest = argv[1:]
    with open(source, encoding="utf-8") as handle:
        badge = json.load(handle)
    with open(dest, "w", encoding="utf-8") as handle:
        json.dump(stamp_badge(badge, version), handle, ensure_ascii=False)
        handle.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
