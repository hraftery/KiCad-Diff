import datetime
import os
import re
import settings
import shutil
import sys
from scms.generic import scm as generic_scm


class scm(generic_scm):

    SCM_NAME = "fossil"

    @staticmethod
    def _artifact_id(commit):
        return commit.split(" ")[0][:6]

    @staticmethod
    def _commit_datetime(repo_path, artifact):
        stdout, _stderr = settings.run_cmd(repo_path, ["fossil", "info", artifact])
        match = re.search(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})", stdout)
        if match:
            return match.group(1) + " " + match.group(2)
        try:
            fields = stdout.strip().split(" ")
            return fields[10] + " " + fields[11]
        except IndexError:
            return ""

    @staticmethod
    def get_boards(kicad_pcb_path, repo_path, kicad_project_dir, board_filename, artifact_a, artifact_b, datetime_a, datetime_b):
        """Write both revisions' kicad_pcb files into output/<artifact>/.

        The artifacts and datetimes are resolved by ``get_revision_info()``.
        A ``working_copy`` artifact copies the local board; any other artifact
        is fetched from that Fossil check-in.
        """

        # Using this to fix the path when there is no subproject
        prj_path = kicad_project_dir + "/"
        if kicad_project_dir == ".":
            prj_path = ""

        fossilPath = os.path.join(prj_path, board_filename)
        is_local1 = artifact_a == generic_scm.WORKING_COPY_DIR
        is_local2 = artifact_b == generic_scm.WORKING_COPY_DIR

        cache1 = scm.read_revision_cache(
            settings.output_dir, artifact_a, generic_scm.PCB_CACHE, scm.SCM_NAME,
            repo_path, artifact_a, fossilPath, board_filename,
        )
        cache2 = scm.read_revision_cache(
            settings.output_dir, artifact_b, generic_scm.PCB_CACHE, scm.SCM_NAME,
            repo_path, artifact_b, fossilPath, board_filename,
        )

        if (cache1 is None or cache2 is None) and not is_local1 and not is_local2:

            cmd = ["fossil", "diff", "--brief", "-r", artifact_a, "--to", artifact_b]

            stdout, stderr = settings.run_cmd(repo_path, cmd)
            changed = ".kicad_pcb" in stdout

            if not changed:
                print("\nThere is no difference in .kicad_pcb file in selected commits")

        outputDir1 = os.path.join(
            settings.output_dir, artifact_a
        )
        if not os.path.exists(outputDir1):
            os.makedirs(outputDir1)

        outputDir2 = os.path.join(
            settings.output_dir, artifact_b
        )
        if not os.path.exists(outputDir2):
            os.makedirs(outputDir2)

        if cache1 is None:
            if is_local1:
                shutil.copyfile(kicad_pcb_path, os.path.join(outputDir1, board_filename))
            else:
                fossilArtifact1 = [
                    "fossil",
                    "cat",
                    repo_path + fossilPath,
                    "-r",
                    artifact_a,
                ]
                stdout, stderr = settings.run_cmd(repo_path, fossilArtifact1)
                with open(os.path.join(outputDir1, board_filename), "w") as f:
                    f.write(stdout)

                scm.write_revision_cache(
                    settings.output_dir, artifact_a, generic_scm.PCB_CACHE, scm.SCM_NAME,
                    repo_path, artifact_a, fossilPath, datetime_a,
                )

        if cache2 is None:
            if is_local2:
                shutil.copyfile(kicad_pcb_path, os.path.join(outputDir2, board_filename))
            else:
                fossilArtifact2 = [
                    "fossil",
                    "cat",
                    repo_path + fossilPath,
                    "-r",
                    artifact_b,
                ]
                stdout, stderr = settings.run_cmd(repo_path, fossilArtifact2)
                with open(os.path.join(outputDir2, board_filename), "w") as f:
                    f.write(stdout)

                scm.write_revision_cache(
                    settings.output_dir, artifact_b, generic_scm.PCB_CACHE, scm.SCM_NAME,
                    repo_path, artifact_b, fossilPath, datetime_b,
                )

    @staticmethod
    def _get_sch_files(repo_path, kicad_project_dir, revision=None):
        """Returns the paths of all .kicad_sch files under the project
        directory, relative to the project directory, for a check-in. With no
        revision, the working copy is scanned."""

        if revision is None:
            local_root = os.path.join(repo_path, kicad_project_dir)
            files = []
            for dirpath, _dirnames, filenames in os.walk(local_root):
                for filename in filenames:
                    if filename.endswith(".kicad_sch"):
                        relative = os.path.relpath(os.path.join(dirpath, filename), local_root)
                        files.append(relative.replace(os.sep, "/"))
            return sorted(files)

        cmd = ["fossil", "ls", "-r", revision]
        stdout, stderr = settings.run_cmd(repo_path, cmd)

        if kicad_project_dir == ".":
            prefix = ""
        else:
            prefix = kicad_project_dir.replace(os.sep, "/").rstrip("/") + "/"

        return sorted(
            line[len(prefix):]
            for line in stdout.splitlines()
            if line.endswith(".kicad_sch") and line.startswith(prefix)
        )

    @staticmethod
    def _get_project_files(repo_path, kicad_project_dir, revision=None):
        """Returns the .kicad_pro files under the project directory."""

        if revision is None:
            local_root = os.path.join(repo_path, kicad_project_dir)
            files = []
            for dirpath, _dirnames, filenames in os.walk(local_root):
                for filename in filenames:
                    if filename.endswith(".kicad_pro"):
                        relative = os.path.relpath(os.path.join(dirpath, filename), local_root)
                        files.append(relative.replace(os.sep, "/"))
            return sorted(files)

        cmd = ["fossil", "ls", "-r", revision]
        stdout, stderr = settings.run_cmd(repo_path, cmd)

        if kicad_project_dir == ".":
            prefix = ""
        else:
            prefix = kicad_project_dir.replace(os.sep, "/").rstrip("/") + "/"

        return sorted(
            line[len(prefix):]
            for line in stdout.splitlines()
            if line.endswith(".kicad_pro") and line.startswith(prefix)
        )

    @staticmethod
    def _write_pages(repo_path, kicad_project_dir, prj_path, output_dir, revision, is_local, page_filename):
        """Writes all .kicad_sch files for one revision into output_dir."""

        if is_local:
            sch_files = scm._get_sch_files(repo_path, kicad_project_dir)
        else:
            sch_files = scm._get_sch_files(repo_path, kicad_project_dir, revision)

        # Always include the top-level sheet, even if it is not in the revision.
        if page_filename not in sch_files:
            sch_files.append(page_filename)

        for filename in sch_files:
            output_path = os.path.join(output_dir, filename)
            output_subdir = os.path.dirname(output_path)
            if output_subdir and not os.path.exists(output_subdir):
                os.makedirs(output_subdir)

            if is_local:
                input_path = os.path.join(repo_path, kicad_project_dir, filename)
                if not os.path.exists(input_path):
                    continue
                shutil.copyfile(input_path, output_path)
            else:
                cmd = ["fossil", "cat", "-r", revision, os.path.join(prj_path, filename)]
                stdout, stderr = settings.run_cmd(repo_path, cmd)
                if not stdout:
                    continue
                with open(output_path, "w") as fout:
                    fout.write(stdout)

        # Project files carry schematic configuration such as the drawing
        # sheet; extract them beside the sheets so each revision keeps its own.
        project_files = scm._get_project_files(
            repo_path, kicad_project_dir, None if is_local else revision
        )
        for filename in project_files:
            output_path = os.path.join(output_dir, filename)
            output_subdir = os.path.dirname(output_path)
            if output_subdir and not os.path.exists(output_subdir):
                os.makedirs(output_subdir)

            if is_local:
                input_path = os.path.join(repo_path, kicad_project_dir, filename)
                if not os.path.exists(input_path):
                    continue
                shutil.copyfile(input_path, output_path)
            else:
                cmd = ["fossil", "cat", "-r", revision, os.path.join(prj_path, filename)]
                stdout, stderr = settings.run_cmd(repo_path, cmd)
                if not stdout:
                    continue
                with open(output_path, "w") as fout:
                    fout.write(stdout)

    @staticmethod
    def get_pages(kicad_sch_path, repo_path, kicad_project_dir, page_filename, artifact_a, artifact_b, datetime_a, datetime_b):
        """Write all kicad_sch files for each resolved revision folder."""

        # Using this to fix the path when there is no subproject
        prj_path = kicad_project_dir + "/"
        if kicad_project_dir == ".":
            prj_path = ""

        is_local1 = artifact_a == generic_scm.WORKING_COPY_DIR
        is_local2 = artifact_b == generic_scm.WORKING_COPY_DIR

        cache1 = scm.read_revision_cache(
            settings.output_dir, artifact_a, generic_scm.SCH_CACHE, scm.SCM_NAME,
            repo_path, artifact_a, kicad_project_dir, page_filename,
        )
        cache2 = scm.read_revision_cache(
            settings.output_dir, artifact_b, generic_scm.SCH_CACHE, scm.SCM_NAME,
            repo_path, artifact_b, kicad_project_dir, page_filename,
        )

        if (cache1 is None or cache2 is None) and not is_local1 and not is_local2:
            cmd = ["fossil", "diff", "--brief", "-r", artifact_a, "--to", artifact_b]

            stdout, stderr = settings.run_cmd(repo_path, cmd)
            changed = any(line.endswith(".kicad_sch") for line in stdout.splitlines())

            if not changed:
                # Just show a message, but then carry on so the files still get written.
                print("\nThere is no difference in .kicad_sch file in selected commits")

        outputDir1 = os.path.join(
            settings.output_dir, artifact_a
        )
        if not os.path.exists(outputDir1):
            os.makedirs(outputDir1)

        outputDir2 = os.path.join(
            settings.output_dir, artifact_b
        )
        if not os.path.exists(outputDir2):
            os.makedirs(outputDir2)

        if cache1 is None:
            scm._write_pages(repo_path, kicad_project_dir, prj_path, outputDir1, artifact_a, is_local1, page_filename)
            scm.write_revision_cache(
                settings.output_dir, artifact_a, generic_scm.SCH_CACHE, scm.SCM_NAME,
                repo_path, artifact_a, kicad_project_dir, datetime_a,
            )

        if cache2 is None:
            scm._write_pages(repo_path, kicad_project_dir, prj_path, outputDir2, artifact_b, is_local2, page_filename)
            scm.write_revision_cache(
                settings.output_dir, artifact_b, generic_scm.SCH_CACHE, scm.SCM_NAME,
                repo_path, artifact_b, kicad_project_dir, datetime_b,
            )

    @staticmethod
    def get_artefacts(repo_path, kicad_project_dir, board_filename):
        """Returns list of artifacts from a directory"""

        cmd = ["fossil", "finfo", "-b", os.path.join(kicad_project_dir, board_filename)]

        stdout, stderr = settings.run_cmd(repo_path, cmd)
        artifacts = [generic_scm.WORKING_COPY] + [
            a.replace(" ", " | ", 4) for a in stdout.splitlines()
        ]

        return artifacts

    @staticmethod
    def split_repo_path(kicad_project_path):
        """Returns the root folder of the repository"""

        cmd = ["fossil", "status"]

        stdout, _ = settings.run_cmd(kicad_project_path, cmd)
        repo_path = stdout.split()[3]

        kicad_project_dir = os.path.relpath(kicad_project_path, repo_path)

        return repo_path, kicad_project_dir
