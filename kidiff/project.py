"""Resolve KiCad-Diff command-line targets into a project context.

KiCad-Diff works on a KiCad project by default: an explicit project directory
or ``.kicad_pro`` file selects the project and includes its board and
schematic (all sheets of the selected top-level schematic).  Selecting a
``.kicad_pcb`` file narrows the run to just that board, and selecting a
``.kicad_sch`` file narrows it to just that schematic and its subsheets.

This module is deliberately free of wxPython and KiCad imports so it can be
unit tested and reused by the CLI and future launchers.
"""

import os

try:
    from dataclasses import dataclass, field
except ImportError:  # pragma: no cover - Python < 3.7 fallback
    dataclass = None


BOARD_EXTENSION = ".kicad_pcb"
SCHEMATIC_EXTENSION = ".kicad_sch"
PROJECT_EXTENSION = ".kicad_pro"

SCOPE_PROJECT = "project"
SCOPE_BOARD = "board"
SCOPE_SCHEMATIC = "schematic"


class ProjectError(ValueError):
    """Raised when a target cannot be resolved to a usable project/artifact."""


# Friendly aliases used by callers/tests.
ResolutionError = ProjectError
TargetError = ProjectError


def _normalise(path):
    return os.path.abspath(os.path.expanduser(os.fspath(path)))


def _is_suffix(name, extension):
    return name.lower().endswith(extension)


def _schematic_sheets(path):
    """Return [(sheetname, sheetfile)] for a schematic, tolerating bad input."""

    try:
        try:
            from . import schematic_diff
        except ImportError:
            import schematic_diff
        return schematic_diff.parse_schematic_sheets(path)
    except Exception:
        return []


def collect_schematic_files(schematic_path):
    """Return the schematic and every subsheet reachable through Sheetfile refs.

    Paths are absolute.  Cycles and missing files are tolerated; the starting
    file is always included first.
    """

    root = _normalise(schematic_path)
    seen = []
    seen_set = set()
    pending = [root]

    while pending:
        current = pending.pop(0)
        normal = os.path.normpath(current)

        if normal in seen_set:
            continue

        seen_set.add(normal)
        seen.append(normal)

        if not os.path.isfile(normal):
            continue

        for _name, sheet_file in _schematic_sheets(normal):
            if not sheet_file:
                continue
            child = os.path.normpath(os.path.join(os.path.dirname(normal), sheet_file))
            if child not in seen_set:
                pending.append(child)

    return seen


def discover_boards(project_dir):
    """Return sorted absolute paths of .kicad_pcb files in project_dir."""

    project_dir = _normalise(project_dir)
    try:
        names = os.listdir(project_dir)
    except OSError:
        return []

    return sorted(
        os.path.join(project_dir, name)
        for name in names
        if _is_suffix(name, BOARD_EXTENSION)
        and os.path.isfile(os.path.join(project_dir, name))
    )


def _all_schematics(project_dir):
    found = []
    for dirpath, dirnames, filenames in os.walk(project_dir):
        dirnames.sort()
        for filename in sorted(filenames):
            if _is_suffix(filename, SCHEMATIC_EXTENSION):
                found.append(os.path.join(dirpath, filename))
    return found


def discover_schematics(project_dir):
    """Return sorted top-level .kicad_sch files in project_dir.

    A schematic referenced as a ``Sheetfile`` by another schematic in the
    project is a subsheet, not a top-level entry.  Only schematics directly in
    the project directory are considered top-level candidates; subsheets may
    live in subdirectories.
    """

    project_dir = _normalise(project_dir)
    all_files = _all_schematics(project_dir)
    referenced = set()

    for schematic in all_files:
        for _name, sheet_file in _schematic_sheets(schematic):
            if not sheet_file:
                continue
            referenced.add(
                os.path.normpath(os.path.join(os.path.dirname(schematic), sheet_file))
            )

    top = [
        path for path in all_files
        if os.path.dirname(os.path.normpath(path)) == os.path.normpath(project_dir)
        and os.path.normpath(path) not in referenced
    ]

    if not top:
        top = [
            path for path in all_files
            if os.path.dirname(os.path.normpath(path)) == os.path.normpath(project_dir)
        ]

    return sorted(top)


if dataclass is not None:
    @dataclass(frozen=True)
    class ProjectContext:
        target: str
        project_dir: str
        scope: str
        project_file: object = None
        board_path: object = None
        schematic_path: object = None
        boards: tuple = ()
        schematics: tuple = ()
        schematic_files: tuple = ()

        @property
        def board_filename(self):
            return os.path.basename(self.board_path) if self.board_path else None

        @property
        def schematic_filename(self):
            return os.path.basename(self.schematic_path) if self.schematic_path else None

        @property
        def has_board(self):
            return bool(self.board_path)

        @property
        def has_schematic(self):
            return bool(self.schematic_path)

        @property
        def include_board(self):
            return self.has_board

        @property
        def include_schematic(self):
            return self.has_schematic

        @property
        def history_filename(self):
            """The file used to list commit history for this target."""

            return self.board_filename or self.schematic_filename

        @property
        def summary_filename(self):
            return self.board_filename or self.schematic_filename

        @property
        def default_output_dir(self):
            return os.path.join(self.project_dir, ".kidiff")

        @property
        def output_dir(self):
            return self.default_output_dir

        @property
        def board(self):
            return self.board_path

        @property
        def schematic(self):
            return self.schematic_path

        @property
        def project_path(self):
            return self.project_dir

        # Familiar names from the pre-project-scoped CLI.
        @property
        def kicad_project_path(self):
            return self.project_dir

        @property
        def kicad_pcb_path(self):
            return self.board_path

        @property
        def kicad_sch_path(self):
            return self.schematic_path

        @property
        def page_filename(self):
            return self.schematic_filename

        def __getitem__(self, key):
            try:
                return getattr(self, key)
            except AttributeError:
                raise KeyError(key)

        def get(self, key, default=None):
            return getattr(self, key, default)
else:  # pragma: no cover - Python < 3.7 fallback
    class ProjectContext(object):
        def __init__(
            self, target, project_dir, scope, project_file=None,
            board_path=None, schematic_path=None, boards=(), schematics=(),
            schematic_files=(),
        ):
            self.target = target
            self.project_dir = project_dir
            self.scope = scope
            self.project_file = project_file
            self.board_path = board_path
            self.schematic_path = schematic_path
            self.boards = tuple(boards)
            self.schematics = tuple(schematics)
            self.schematic_files = tuple(schematic_files)

        board_filename = property(lambda self: os.path.basename(self.board_path) if self.board_path else None)
        schematic_filename = property(lambda self: os.path.basename(self.schematic_path) if self.schematic_path else None)
        has_board = property(lambda self: bool(self.board_path))
        has_schematic = property(lambda self: bool(self.schematic_path))
        include_board = property(lambda self: self.has_board)
        include_schematic = property(lambda self: self.has_schematic)
        history_filename = property(lambda self: self.board_filename or self.schematic_filename)
        summary_filename = property(lambda self: self.board_filename or self.schematic_filename)
        default_output_dir = property(lambda self: os.path.join(self.project_dir, ".kidiff"))
        output_dir = property(lambda self: self.default_output_dir)
        board = property(lambda self: self.board_path)
        schematic = property(lambda self: self.schematic_path)
        project_path = property(lambda self: self.project_dir)
        kicad_project_path = property(lambda self: self.project_dir)
        kicad_pcb_path = property(lambda self: self.board_path)
        kicad_sch_path = property(lambda self: self.schematic_path)
        page_filename = property(lambda self: self.schematic_filename)

        def __getitem__(self, key):
            try:
                return getattr(self, key)
            except AttributeError:
                raise KeyError(key)

        def get(self, key, default=None):
            return getattr(self, key, default)


def _choose_candidate(candidates, choose, kind, project_dir):
    """Select one candidate, prompting via ``choose`` when ambiguous."""

    if len(candidates) == 1:
        return candidates[0]

    names = [os.path.basename(path) for path in candidates]

    if choose is not None:
        picked = choose(kind, names, project_dir)
        if picked is None:
            raise ProjectError("No KiCad {} selected.".format(kind))
        if isinstance(picked, int):
            if 0 <= picked < len(candidates):
                return candidates[picked]
            raise ProjectError("Invalid {} selection: {}".format(kind, picked))
        picked = os.fspath(picked)
        if picked in candidates:
            return picked
        for candidate in candidates:
            if os.path.basename(candidate) == picked or os.path.basename(candidate) == os.path.basename(picked):
                return candidate
        raise ProjectError("Unknown KiCad {} selection: {}".format(kind, picked))

    raise ProjectError(
        "Multiple KiCad {} files found in {}: {}. "
        "Specify one explicitly or pass the .kicad_pro file.".format(
            kind, project_dir, ", ".join(names)
        )
    )


def _top_level_project_files(project_dir):
    try:
        names = os.listdir(project_dir)
    except OSError:
        return []

    return sorted(
        os.path.join(project_dir, name)
        for name in names
        if _is_suffix(name, PROJECT_EXTENSION)
        and os.path.isfile(os.path.join(project_dir, name))
    )


def _stem(path):
    return os.path.splitext(os.path.basename(path))[0]


def _matching_path(paths, stem):
    for path in paths:
        if _stem(path) == stem:
            return path
    return None


def _resolve_project_dir(project_dir, target, choose=None, project_file=None):
    project_dir = _normalise(project_dir)
    boards = discover_boards(project_dir)
    schematics = discover_schematics(project_dir)

    if project_file is None:
        project_files = _top_level_project_files(project_dir)
        if len(project_files) == 1:
            project_file = project_files[0]

    stem = _stem(project_file) if project_file is not None else None

    board_path = _matching_path(boards, stem) if stem else None
    schematic_path = _matching_path(schematics, stem) if stem else None

    # Prefer a unique same-stem board/schematic pair when neither side has been
    # pinned down yet. This lets a project directory hold extra unrelated
    # boards or schematics without making the matching pair ambiguous.
    if board_path is None and schematic_path is None and boards and schematics:
        board_by_stem = {_stem(path): path for path in boards}
        schematic_by_stem = {_stem(path): path for path in schematics}
        common = sorted(set(board_by_stem) & set(schematic_by_stem))
        if len(common) == 1:
            board_path = board_by_stem[common[0]]
            schematic_path = schematic_by_stem[common[0]]

    if board_path is not None and schematic_path is None:
        schematic_path = _matching_path(schematics, _stem(board_path))

    if schematic_path is not None and board_path is None:
        board_path = _matching_path(boards, _stem(schematic_path))

    if board_path is None and boards:
        if len(boards) == 1:
            board_path = boards[0]
        else:
            board_path = _choose_candidate(boards, choose, "board", project_dir)

    if board_path is not None and schematic_path is None:
        schematic_path = _matching_path(schematics, _stem(board_path))

    if schematic_path is None and schematics:
        if len(schematics) == 1:
            schematic_path = schematics[0]
        else:
            schematic_path = _choose_candidate(schematics, choose, "schematic", project_dir)

    if board_path is None and schematic_path is None:
        raise ProjectError(
            "No KiCad board (.kicad_pcb) or schematic (.kicad_sch) found in {}".format(
                project_dir
            )
        )

    schematic_files = tuple(collect_schematic_files(schematic_path)) if schematic_path else ()

    return ProjectContext(
        target=target,
        project_dir=project_dir,
        scope=SCOPE_PROJECT,
        project_file=project_file,
        board_path=board_path,
        schematic_path=schematic_path,
        boards=tuple(boards),
        schematics=tuple(schematics),
        schematic_files=schematic_files,
    )


def resolve_target(target, choose=None):
    """Resolve a project directory, .kicad_pro, .kicad_pcb or .kicad_sch path.

    ``choose`` is an optional callback ``choose(kind, candidate_names,
    project_dir)`` returning a candidate name or index.  It is used only when
    project discovery finds several boards or several top-level schematics.
    Without it an ambiguous project raises :class:`ProjectError` listing the
    candidates.
    """

    if target is None:
        raise ProjectError("No KiCad project or file target specified.")

    original = os.fspath(target)
    path = _normalise(original)

    if not os.path.exists(path):
        raise ProjectError("Kicad file {} does not exist".format(original))

    if os.path.isdir(path):
        return _resolve_project_dir(path, path, choose=choose)

    extension = os.path.splitext(path)[1].lower()

    if extension == PROJECT_EXTENSION:
        return _resolve_project_dir(
            os.path.dirname(path), path, choose=choose, project_file=path
        )

    if extension == BOARD_EXTENSION:
        return ProjectContext(
            target=path,
            project_dir=os.path.dirname(path),
            scope=SCOPE_BOARD,
            board_path=path,
            boards=(path,),
        )

    if extension == SCHEMATIC_EXTENSION:
        return ProjectContext(
            target=path,
            project_dir=os.path.dirname(path),
            scope=SCOPE_SCHEMATIC,
            schematic_path=path,
            schematics=(path,),
            schematic_files=tuple(collect_schematic_files(path)),
        )

    raise ProjectError(
        "Unsupported target {}. Specify a KiCad project directory, "
        ".kicad_pro, .kicad_pcb or .kicad_sch file.".format(original)
    )


# Short aliases for callers that prefer a different verb.
resolve = resolve_target
resolve_project = resolve_target
resolve_project_target = resolve_target
