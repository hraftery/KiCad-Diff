import json
import os
import sys
import time
import settings


# Each revision folder gets one manifest per extraction stage, written only
# after the stage finished, so a half-written folder is never treated as cached.
CACHE_MANIFEST_TEMPLATE = ".kidiff-{}-cache.json"


class scm:

    # The extraction stages that keep their own manifest in a revision folder.
    PCB_CACHE = "pcb"
    SCH_CACHE = "sch"

    # History-list entry that names the working copy, and the output folder that
    # holds its files. The folder keeps a URL-safe spelling (no spaces) because
    # it appears in the generated page URLs.
    WORKING_COPY = "Working copy"
    WORKING_COPY_DIR = "working_copy"

    # Short spelling accepted for the -a/-b command line options.
    WORKING_COPY_ALIAS = "wc"

    @staticmethod
    def revision_dir(output_dir, artifact):
        """Returns the output folder that holds one revision's files."""

        return os.path.join(output_dir, artifact)

    @staticmethod
    def is_working_copy(commit, filename):
        """Returns True when an artifact names the working copy.

        The history lists label the working copy with ``Working copy``; the
        ``-a``/``-b`` options also accept the short ``wc``, and a user may name
        the board file directly. All spellings must select the files on disk.
        """

        return (
            commit == scm.WORKING_COPY
            or commit == scm.WORKING_COPY_ALIAS
            or commit == filename
        )

    @staticmethod
    def is_working_copy_page(commit, page_filename):
        """Returns True when an artifact selects the working copy for a page.

        ``get_pages`` is handed the schematic page name, but a user may name the
        board file directly for the working copy. A board file name without
        change-log separators is therefore also the working copy, even when the
        board and page have different base names.
        """

        return (
            scm.is_working_copy(commit, page_filename)
            or (commit.endswith(".kicad_pcb") and "|" not in commit)
        )

    @staticmethod
    def cache_manifest_path(output_dir, artifact, kind):
        return os.path.join(
            scm.revision_dir(output_dir, artifact),
            CACHE_MANIFEST_TEMPLATE.format(kind),
        )

    @staticmethod
    def read_revision_cache(output_dir, artifact, kind, scm_name, repo_path, revision, project_path, required_file):
        """Returns a revision's cache manifest when its folder can be reused.

        A folder is reused when --no-cache was not passed, it holds a manifest
        from an earlier extraction of the same repository/revision/path, and
        the extracted file the caller is about to read is still there. Returns
        None whenever the files must be fetched again.
        """

        if settings.no_cache or artifact == scm.WORKING_COPY_DIR:
            return None

        manifest_path = scm.cache_manifest_path(output_dir, artifact, kind)

        try:
            with open(manifest_path, "r", encoding="utf-8") as handle:
                manifest = json.load(handle)
        except (OSError, ValueError):
            return None

        expected = {
            "scm": scm_name,
            "repo": os.path.realpath(repo_path),
            "revision": revision,
            "path": project_path,
        }

        for key, value in expected.items():
            if manifest.get(key) != value:
                return None

        if "datetime" not in manifest:
            return None

        if not os.path.exists(
            os.path.join(scm.revision_dir(output_dir, artifact), required_file)
        ):
            return None

        if settings.verbose > 0:
            print("Using cached {} files for {}".format(kind, artifact))

        return manifest

    @staticmethod
    def write_revision_cache(output_dir, artifact, kind, scm_name, repo_path, revision, project_path, datetime_text):
        """Records a finished extraction so later runs can skip re-fetching it."""

        if artifact == scm.WORKING_COPY_DIR:
            return

        directory = scm.revision_dir(output_dir, artifact)
        os.makedirs(directory, exist_ok=True)

        manifest = {
            "scm": scm_name,
            "repo": os.path.realpath(repo_path),
            "revision": revision,
            "path": project_path,
            "datetime": datetime_text,
        }

        with open(scm.cache_manifest_path(output_dir, artifact, kind), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=2, sort_keys=True)

    @staticmethod
    def local_file_datetime(path):
        """Return a local file's mtime as 'YYYY-MM-DD HH:MM:SS'."""

        mtime = os.path.getmtime(path)
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime))

    @staticmethod
    def working_copy_datetime(repo_path, kicad_project_dir, filename):
        local = os.path.join(repo_path, kicad_project_dir, filename)

        if not os.path.exists(local):
            local = os.path.join(repo_path, kicad_project_dir)

        return scm.local_file_datetime(local)

    @staticmethod
    def get_boards(kicad_pcb_path, repo_path, kicad_project_dir, board_filename, commit_a, commit_b):
        pass

    @staticmethod
    def get_pages(kicad_sch_path, repo_path, kicad_project_dir, page_filename, commit_a, commit_b):
        pass

    @staticmethod
    def get_revision_info(repo_path, kicad_project_dir, filename, commit_a, commit_b, page=False):
        """Normalise commits to revision folder names and their datetimes.

        Returns ``(artifact_a, artifact_b, "date1 time1 date2 time2")`` without
        extracting files.  Used by schematic-only runs, which have no board
        file for ``get_boards`` to report the commit datetimes.
        """

        raise NotImplementedError

    @staticmethod
    def get_artefacts(repo_path, board_filename):
        pass

    @staticmethod
    def split_repo_path(kicad_project_path):
        pass
