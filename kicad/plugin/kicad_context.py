"""Pure context helpers for the KiCad PCB Editor plugin.

This module deliberately avoids importing ``pcbnew`` or ``wx`` so the editor
context rules can be unit tested without a running KiCad process.  The adapter
layer passes the live ``pcbnew`` module and environment into these helpers.
"""

import os
from typing import NamedTuple, Optional


class EditorContext(NamedTuple):
    """Resolved context collected from the KiCad editor.

    ``target`` is always project-scoped: a project directory or matching
    ``.kicad_pro`` file, or ``None`` to open kidiff's picker.  The active board
    path is kept as context and is never passed as a board-only CLI target.
    """

    project_dir: Optional[str]
    board_path: Optional[str]
    board_saved: bool
    board_modified: bool
    target: Optional[str]

    @property
    def unsaved_changes(self):
        """Whether the saved board has unsaved edits in the editor buffer."""

        return bool(self.board_saved and self.board_modified)

    @property
    def unsaved_warning(self):
        """User-facing warning when the editor has unsaved board changes."""

        if not self.unsaved_changes:
            return None
        return (
            "The board '{}' has unsaved changes. KiCad-Diff compares the files "
            "saved on disk, not the unsaved editor buffer. Save the board in "
            "KiCad first if those edits should be included."
        ).format(self.board_path or "current board")


def normalize_project_dir(path):
    """Return an absolute existing project directory, or ``None``."""

    if path is None:
        return None
    try:
        text = os.fspath(path)
    except TypeError:
        return None
    if not text or not str(text).strip():
        return None
    normalized = os.path.abspath(os.path.expanduser(text))
    return normalized if os.path.isdir(normalized) else None


def normalize_board_path(board_path, project_dir=None):
    """Normalize the editor's board filename, resolving relative paths.

    A saved board name can be relative to ``KIPRJMOD``; unsaved boards return
    an empty filename and therefore normalize to ``None``.
    """

    if board_path is None:
        return None
    try:
        text = os.fspath(board_path)
    except TypeError:
        return None
    if not text or not str(text).strip():
        return None

    expanded = os.path.expanduser(text)
    if not os.path.isabs(expanded):
        expanded = os.path.join(project_dir or os.getcwd(), expanded)
    return os.path.normpath(os.path.abspath(expanded))


def _matching_project_file(project_dir, board_path):
    """Return ``<project_dir>/<board-stem>.kicad_pro`` when it exists."""

    if not project_dir or not board_path:
        return None
    board_parent = os.path.dirname(board_path)
    if os.path.normcase(board_parent) != os.path.normcase(project_dir):
        return None
    stem = os.path.splitext(os.path.basename(board_path))[0]
    candidate = os.path.join(project_dir, stem + ".kicad_pro")
    if os.path.isfile(candidate):
        return candidate
    return None


def build_editor_context(project_dir=None, board_path=None, board_modified=False):
    """Map raw editor values to a project-scoped launcher target.

    The project directory comes from ``KIPRJMOD`` when it points at an existing
    directory.  A relative board filename is resolved against it.  When the
    editor has a saved board but no ``KIPRJMOD``, the board's containing
    directory supplies the project directory.  The launcher target is the
    project directory (or its matching ``.kicad_pro`` file) so a plugin click
    never narrows the run to board-only scope.
    """

    directory = normalize_project_dir(project_dir)
    board = normalize_board_path(board_path, project_dir=directory)

    if directory is None and board is not None and board_path is not None:
        try:
            raw_board = os.fspath(board_path)
        except TypeError:
            raw_board = ""
        if raw_board and os.path.isabs(os.path.expanduser(raw_board)):
            directory = normalize_project_dir(os.path.dirname(board))

    target = None
    if directory is not None:
        target = _matching_project_file(directory, board) or directory

    board_saved = board is not None
    modified = bool(board_modified) if board_saved else False

    return EditorContext(
        project_dir=directory,
        board_path=board,
        board_saved=board_saved,
        board_modified=modified,
        target=target,
    )


def collect_editor_context(pcbnew_module, env=None):
    """Read ``KIPRJMOD`` and the active board from a ``pcbnew``-like module."""

    if env is None:
        env = os.environ

    try:
        project_dir = env.get("KIPRJMOD")
    except AttributeError:
        project_dir = None

    board = None
    get_board = getattr(pcbnew_module, "GetBoard", None)
    if callable(get_board):
        try:
            board = get_board()
        except Exception:
            board = None

    board_path = None
    board_modified = False
    if board is not None:
        get_file_name = getattr(board, "GetFileName", None)
        if callable(get_file_name):
            try:
                board_path = get_file_name()
            except Exception:
                board_path = None

        is_modified = getattr(board, "IsModified", None)
        if callable(is_modified):
            try:
                board_modified = bool(is_modified())
            except Exception:
                board_modified = False

    return build_editor_context(
        project_dir=project_dir,
        board_path=board_path,
        board_modified=board_modified,
    )


def bundled_kidiff_script(plugin_file=None):
    """Return the path to the bundled ``kidiff/kidiff.py`` script."""

    if plugin_file is None:
        plugin_file = __file__
    plugin_dir = os.path.dirname(os.path.realpath(os.fspath(plugin_file)))
    return os.path.join(plugin_dir, "kidiff", "kidiff.py")


# Friendly aliases for callers/tests.
editor_context = build_editor_context
context_from_editor = build_editor_context
kidiff_script_path = bundled_kidiff_script
