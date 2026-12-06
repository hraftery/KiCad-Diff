"""Small byte-comparison helpers used by the page renderer.

Kept wx/KiCad-free so unit tests can import it without bringing in wxPython.
"""

import filecmp
import os


def files_equal(path1, path2):
    """True when the two files have the same content.

    Used by the main page to mark tiles whose source file did not change
    between revisions. A file that is missing on both sides counts as equal
    (e.g. a sheet that is not versioned in either revision); a file that is
    missing on only one side does not.

    Bytes are compared first. Revision extracts used to lose the file's final
    newline (the shared command runner trimmed stdout), so files whose content
    is otherwise identical but whose trailing whitespace differs still count as
    equal. This also keeps old cached revision folders usable.
    """

    if path1 is None and path2 is None:
        return True
    if path1 is None or path2 is None:
        return False

    exists1 = os.path.isfile(path1)
    exists2 = os.path.isfile(path2)

    if not exists1 and not exists2:
        return True
    if not exists1 or not exists2:
        return False

    if filecmp.cmp(path1, path2, shallow=False):
        return True

    return _text_without_trailing_whitespace(path1) == _text_without_trailing_whitespace(
        path2
    )


def _text_without_trailing_whitespace(path):
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as handle:
        return handle.read().rstrip()
