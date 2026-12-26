import datetime
import os
import settings
import shutil
import sys
import time
from scms.generic import scm as generic_scm


class scm(generic_scm):

    @staticmethod
    def get_boards(kicad_pcb_path, repo_path, kicad_project_dir, board_filename, commit_a, commit_b):
        """Given two Fossil artifacts, write out two kicad_pcb files to their respective
        directories (named after the artifacts). Returns the date and time of both commits"""

        if scm.is_working_copy(commit_a, board_filename):
            commit_a = board_filename

        if scm.is_working_copy(commit_b, board_filename):
            commit_b = board_filename

        if not commit_a == board_filename:
            artifact1 = commit_a[:6]
        else:
            artifact1 = generic_scm.WORKING_COPY_DIR

        if not commit_b == board_filename:
            artifact2 = commit_b[:6]
        else:
            artifact2 = generic_scm.WORKING_COPY_DIR

        # Using this to fix the path when there is no subproject
        prj_path = kicad_project_dir + "/"
        if kicad_project_dir == ".":
            prj_path = ""

        fossilPath = os.path.join(prj_path, board_filename)

        cache1 = scm.read_revision_cache(
            settings.output_dir, artifact1, generic_scm.PCB_CACHE, "fossil",
            repo_path, artifact1, fossilPath, board_filename,
        )
        cache2 = scm.read_revision_cache(
            settings.output_dir, artifact2, generic_scm.PCB_CACHE, "fossil",
            repo_path, artifact2, fossilPath, board_filename,
        )

        if (cache1 is None or cache2 is None) and (not commit_a == board_filename) and (not commit_b == board_filename):

            cmd = ["fossil", "diff", "--brief", "-r", artifact1, "--to", artifact2]

            stdout, stderr = settings.run_cmd(repo_path, cmd)
            changed = ".kicad_pcb" in stdout

            if not changed:
                print("\nThere is no difference in .kicad_pcb file in selected commits")

        outputDir1 = os.path.join(
            settings.output_dir, artifact1
        )
        if not os.path.exists(outputDir1):
            os.makedirs(outputDir1)

        outputDir2 = os.path.join(
            settings.output_dir, artifact2
        )
        if not os.path.exists(outputDir2):
            os.makedirs(outputDir2)

        if not commit_a == board_filename:
            if cache1 is not None:
                dateDiff1, timeDiff1 = cache1["datetime"].split(" ")
            else:
                fossilArtifact1 = [
                    "fossil",
                    "cat",
                    repo_path + fossilPath,
                    "-r",
                    artifact1,
                ]
                stdout, stderr = settings.run_cmd(repo_path, fossilArtifact1)
                with open(os.path.join(outputDir1, board_filename), "w") as f:
                    f.write(stdout)

                fossilDateTime1 = ["fossil", "info", artifact1]
                dateTime, _ = settings.run_cmd(repo_path, fossilDateTime1)
                (
                    uuid,
                    _,
                    _,
                    _,
                    _,
                    _,
                    _,
                    _,
                    _,
                    artifactRef,
                    dateDiff1,
                    timeDiff1,
                    *junk1,
                ) = dateTime.strip().split(" ")

                scm.write_revision_cache(
                    settings.output_dir, artifact1, generic_scm.PCB_CACHE, "fossil",
                    repo_path, artifact1, fossilPath, dateDiff1 + " " + timeDiff1,
                )
        else:
            artifact1 = board_filename
            shutil.copyfile(kicad_pcb_path, os.path.join(outputDir1, board_filename))
            modTimesinceEpoc = os.path.getmtime(kicad_pcb_path)
            dateDiff1 = time.strftime("%Y-%m-%d", time.localtime(modTimesinceEpoc))
            timeDiff1 = time.strftime("%H:%M:%S", time.localtime(modTimesinceEpoc))

        if not commit_b == board_filename:
            if cache2 is not None:
                dateDiff2, timeDiff2 = cache2["datetime"].split(" ")
            else:
                fossilArtifact2 = [
                    "fossil",
                    "cat",
                    repo_path + fossilPath,
                    "-r",
                    artifact2,
                ]
                stdout, stderr = settings.run_cmd(repo_path, fossilArtifact2)
                with open(os.path.join(outputDir2, board_filename), "w") as f:
                    f.write(stdout)

                fossilDateTime2 = ["fossil", "info", artifact2]
                dateTime, _ = settings.run_cmd(repo_path, fossilDateTime2)
                (
                    uuid,
                    _,
                    _,
                    _,
                    _,
                    _,
                    _,
                    _,
                    _,
                    artifactRef,
                    dateDiff2,
                    timeDiff2,
                    *junk2,
                ) = dateTime.strip().split(" ")

                scm.write_revision_cache(
                    settings.output_dir, artifact2, generic_scm.PCB_CACHE, "fossil",
                    repo_path, artifact2, fossilPath, dateDiff2 + " " + timeDiff2,
                )
        else:
            artifact2 = board_filename
            shutil.copyfile(kicad_pcb_path, os.path.join(outputDir2, board_filename))
            modTimesinceEpoc = os.path.getmtime(kicad_pcb_path)
            dateDiff2 = time.strftime("%Y-%m-%d", time.localtime(modTimesinceEpoc))
            timeDiff2 = time.strftime("%H:%M:%S", time.localtime(modTimesinceEpoc))

        dateTime = dateDiff1 + " " + timeDiff1 + " " + dateDiff2 + " " + timeDiff2

        return artifact1, artifact2, dateTime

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

    @staticmethod
    def get_pages(kicad_sch_path, repo_path, kicad_project_dir, page_filename, commit_a, commit_b):
        """Given two Fossil artifacts, write out all kicad_sch files for each
        revision to its respective directory (named after the artifact)."""

        if scm.is_working_copy_page(commit_a, page_filename):
            commit_a = page_filename

        if scm.is_working_copy_page(commit_b, page_filename):
            commit_b = page_filename

        if not commit_a == page_filename:
            artifact1 = commit_a.split(" ")[0][:6]
        else:
            artifact1 = generic_scm.WORKING_COPY_DIR

        if not commit_b == page_filename:
            artifact2 = commit_b.split(" ")[0][:6]
        else:
            artifact2 = generic_scm.WORKING_COPY_DIR

        # Using this to fix the path when there is no subproject
        prj_path = kicad_project_dir + "/"
        if kicad_project_dir == ".":
            prj_path = ""

        cache1 = scm.read_revision_cache(
            settings.output_dir, artifact1, generic_scm.SCH_CACHE, "fossil",
            repo_path, artifact1, kicad_project_dir, page_filename,
        )
        cache2 = scm.read_revision_cache(
            settings.output_dir, artifact2, generic_scm.SCH_CACHE, "fossil",
            repo_path, artifact2, kicad_project_dir, page_filename,
        )

        if (cache1 is None or cache2 is None) and (not commit_a == page_filename) and (not commit_b == page_filename):
            cmd = ["fossil", "diff", "--brief", "-r", artifact1, "--to", artifact2]

            stdout, stderr = settings.run_cmd(repo_path, cmd)
            changed = any(line.endswith(".kicad_sch") for line in stdout.splitlines())

            if not changed:
                # Just show a message, but then carry on so the files still get written.
                print("\nThere is no difference in .kicad_sch file in selected commits")

        outputDir1 = os.path.join(
            settings.output_dir, artifact1
        )
        if not os.path.exists(outputDir1):
            os.makedirs(outputDir1)

        outputDir2 = os.path.join(
            settings.output_dir, artifact2
        )
        if not os.path.exists(outputDir2):
            os.makedirs(outputDir2)

        if cache1 is None:
            scm._write_pages(repo_path, kicad_project_dir, prj_path, outputDir1, artifact1, commit_a == page_filename, page_filename)
            scm.write_revision_cache(
                settings.output_dir, artifact1, generic_scm.SCH_CACHE, "fossil",
                repo_path, artifact1, kicad_project_dir, None,
            )

        if cache2 is None:
            scm._write_pages(repo_path, kicad_project_dir, prj_path, outputDir2, artifact2, commit_b == page_filename, page_filename)
            scm.write_revision_cache(
                settings.output_dir, artifact2, generic_scm.SCH_CACHE, "fossil",
                repo_path, artifact2, kicad_project_dir, None,
            )

    @staticmethod
    def get_revision_info(repo_path, kicad_project_dir, filename, commit_a, commit_b, page=False):
        """Normalise Fossil artifacts to revision folders and return datetimes."""

        def normalise(commit):
            is_wc = (
                scm.is_working_copy_page(commit, filename)
                if page
                else scm.is_working_copy(commit, filename)
            )
            if is_wc:
                return generic_scm.WORKING_COPY_DIR, True
            return commit.split(" ")[0][:6], False

        def datetime_for(artifact, is_wc):
            if is_wc:
                return generic_scm.working_copy_datetime(repo_path, kicad_project_dir, filename)

            stdout, _stderr = settings.run_cmd(repo_path, ["fossil", "info", artifact])
            import re
            match = re.search(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})", stdout)
            if match:
                return match.group(1) + " " + match.group(2)
            try:
                fields = stdout.strip().split(" ")
                return fields[10] + " " + fields[11]
            except IndexError:
                return ""

        artifact1, is_wc1 = normalise(commit_a)
        artifact2, is_wc2 = normalise(commit_b)

        return (
            artifact1,
            artifact2,
            datetime_for(artifact1, is_wc1) + " " + datetime_for(artifact2, is_wc2),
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
