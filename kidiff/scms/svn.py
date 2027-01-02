import os
import shutil
import sys
import settings
from scms.generic import scm as generic_scm
from xml.parsers.expat import ParserCreate
import xml.etree.ElementTree as et
from datetime import datetime

class scm(generic_scm):

    SCM_NAME = "svn"

    @staticmethod
    def _artifact_id(commit):
        return commit.split(" |")[0].strip()

    @staticmethod
    def _commit_datetime(repo_path, artifact):
        stdout, _stderr = settings.run_cmd(repo_path, ["svn", "log", "-r", artifact])
        lines = stdout.splitlines()
        if len(lines) >= 2:
            parts = lines[1].split("|")
            if len(parts) >= 3:
                fields = parts[2].split(" ")
                if len(fields) >= 3:
                    return fields[1] + " " + fields[2]
        return ""

    @staticmethod
    def get_boards(kicad_pcb_path, repo_path, kicad_project_dir, board_filename, artifact_a, artifact_b, datetime_a, datetime_b):
        """Write both revisions' kicad_pcb files into output/<artifact>/.

        The artifacts and datetimes are resolved by ``get_revision_info()``.
        A ``working_copy`` artifact copies the local board; any other artifact
        is fetched from that SVN revision.
        """

        # Using this to fix the path when there is no subproject
        prj_path = kicad_project_dir + "/"
        if kicad_project_dir == ".":
            prj_path = ""

        board_subpath = os.path.join(prj_path, board_filename)
        is_local1 = artifact_a == generic_scm.WORKING_COPY_DIR
        is_local2 = artifact_b == generic_scm.WORKING_COPY_DIR

        cache1 = scm.read_revision_cache(
            settings.output_dir, artifact_a, generic_scm.PCB_CACHE, scm.SCM_NAME,
            repo_path, artifact_a, board_subpath, board_filename,
        )
        cache2 = scm.read_revision_cache(
            settings.output_dir, artifact_b, generic_scm.PCB_CACHE, scm.SCM_NAME,
            repo_path, artifact_b, board_subpath, board_filename,
        )

        if (cache1 is None or cache2 is None) and not is_local1 and not is_local2:
            cmd = ["svn", "diff", "--summarize", "-r", artifact_a + ":" + artifact_b, prj_path + board_filename,]

            stdout, stderr = settings.run_cmd(repo_path, cmd)
            changed = stdout[:1]

            if changed != "M":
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
                svnArtifact1 = ["svn", "cat", "-r", artifact_a, board_subpath]
                stdout, stderr = settings.run_cmd(repo_path, svnArtifact1)
                with open(os.path.join(outputDir1, board_filename), "w") as fout1:
                    fout1.write(stdout)

                scm.write_revision_cache(
                    settings.output_dir, artifact_a, generic_scm.PCB_CACHE, scm.SCM_NAME,
                    repo_path, artifact_a, board_subpath, datetime_a,
                )

        if cache2 is None:
            if is_local2:
                shutil.copyfile(kicad_pcb_path, os.path.join(outputDir2, board_filename))
            else:
                svnArtifact2 = ["svn", "cat", "-r", artifact_b, board_subpath]
                stdout, stderr = settings.run_cmd(repo_path, svnArtifact2)
                with open(os.path.join(outputDir2, board_filename), "w") as fout2:
                    fout2.write(stdout)

                scm.write_revision_cache(
                    settings.output_dir, artifact_b, generic_scm.PCB_CACHE, scm.SCM_NAME,
                    repo_path, artifact_b, board_subpath, datetime_b,
                )

    @staticmethod
    def _get_sch_files(repo_path, kicad_project_dir, revision=None):
        """Returns the filenames of all .kicad_sch files in the `kicad_project_dir` directory."""
        
        if revision is None:
            # ls doesn't show paths, find includes current path, fixes aren't cross platform.
            # My oh my, looks like svn is the right tool even without a revision!
            cmd = ["svn", "ls", "-R", kicad_project_dir]
        else:
            cmd = ["svn", "ls", "-R", "-r", revision, kicad_project_dir]
        
        stdout, stderr = settings.run_cmd(repo_path, cmd)
        
        return [path for path in stdout.splitlines() if path.endswith(".kicad_sch")]

    @staticmethod
    def _get_project_files(repo_path, kicad_project_dir, revision=None):
        """Returns the .kicad_pro files in the kicad_project_dir directory."""

        if revision is None:
            cmd = ["svn", "ls", "-R", kicad_project_dir]
        else:
            cmd = ["svn", "ls", "-R", "-r", revision, kicad_project_dir]

        stdout, stderr = settings.run_cmd(repo_path, cmd)

        return [path for path in stdout.splitlines() if path.endswith(".kicad_pro")]

    @staticmethod
    def _write_pages(repo_path, kicad_project_dir, prj_path, output_dir, revision, is_local, page_filename):
        """Writes all .kicad_sch files for one revision into output_dir."""
        
        if is_local:
            local_root = os.path.join(repo_path, kicad_project_dir)
            sch_files = scm._get_sch_files(repo_path, kicad_project_dir)
        else:
            sch_files = scm._get_sch_files(repo_path, kicad_project_dir, revision)
        
        # Always include the top-level sheet, even if it is not versioned locally.
        if page_filename not in sch_files:
            sch_files.append(page_filename)
        
        for filename in sch_files:
            output_path = os.path.join(output_dir, filename)
            output_subdir = os.path.dirname(output_path)
            if output_subdir and not os.path.exists(output_subdir):
                os.makedirs(output_subdir)
            
            if is_local:
                input_path = os.path.join(local_root, filename)
                if not os.path.exists(input_path):
                    continue
                shutil.copyfile(input_path, output_path)
            else:
                cmd = ["svn", "cat", "-r", revision, os.path.join(prj_path, filename)]
                stdout, stderr = settings.run_cmd(repo_path, cmd)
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
                input_path = os.path.join(local_root, filename)
                if not os.path.exists(input_path):
                    continue
                shutil.copyfile(input_path, output_path)
            else:
                cmd = ["svn", "cat", "-r", revision, os.path.join(prj_path, filename)]
                stdout, stderr = settings.run_cmd(repo_path, cmd)
                with open(output_path, "w") as fout:
                    fout.write(stdout)

    @staticmethod
    def get_pages(kicad_sch_path, repo_path, kicad_project_dir, page_filename, artifact_a, artifact_b, datetime_a, datetime_b):
        """Write all kicad_sch files for each resolved revision folder."""
        
        # Fix the path when there is no subproject
        prj_path = kicad_project_dir + "/"
        if kicad_project_dir == ".":
            prj_path = ""

        isLocal1 = artifact_a == generic_scm.WORKING_COPY_DIR
        isLocal2 = artifact_b == generic_scm.WORKING_COPY_DIR

        cache1 = scm.read_revision_cache(
            settings.output_dir, artifact_a, generic_scm.SCH_CACHE, scm.SCM_NAME,
            repo_path, artifact_a, kicad_project_dir, page_filename,
        )
        cache2 = scm.read_revision_cache(
            settings.output_dir, artifact_b, generic_scm.SCH_CACHE, scm.SCM_NAME,
            repo_path, artifact_b, kicad_project_dir, page_filename,
        )

        if (cache1 is None or cache2 is None) and (not isLocal1) and (not isLocal2):
            cmd = ["svn", "diff", "--summarize", "-r", artifact_a + ":" + artifact_b, kicad_project_dir]
            stdout, stderr = settings.run_cmd(repo_path, cmd)
            changed = any(path.endswith(".kicad_sch") for path in stdout.splitlines())
            
            if not changed: # just show a message, but then carry on so the files still get written
                print("\nThere is no difference in .kicad_sch file in selected commits")
        
        outputDir1 = os.path.join(settings.output_dir, artifact_a)
        outputDir2 = os.path.join(settings.output_dir, artifact_b)
        if not os.path.exists(outputDir1):
            os.makedirs(outputDir1)
        if not os.path.exists(outputDir2):
            os.makedirs(outputDir2)
        
        if cache1 is None:
            scm._write_pages(repo_path, kicad_project_dir, prj_path, outputDir1, artifact_a, isLocal1, page_filename)
            scm.write_revision_cache(
                settings.output_dir, artifact_a, generic_scm.SCH_CACHE, scm.SCM_NAME,
                repo_path, artifact_a, kicad_project_dir, datetime_a,
            )

        if cache2 is None:
            scm._write_pages(repo_path, kicad_project_dir, prj_path, outputDir2, artifact_b, isLocal2, page_filename)
            scm.write_revision_cache(
                settings.output_dir, artifact_b, generic_scm.SCH_CACHE, scm.SCM_NAME,
                repo_path, artifact_b, kicad_project_dir, datetime_b,
            )

    @staticmethod
    def get_artefacts(repo_path, kicad_project_dir, board_filename):
        """Returns list of commits from a directory"""

        cmd = ["svn", "log", "--xml", "-r", "HEAD:0", os.path.join(kicad_project_dir, board_filename)]
        stdout, _stderr, ret = settings.run_cmd_status(repo_path, cmd)

        if ret != 0:
            print("\nERROR: Could not read the SVN log for {}.".format(board_filename))
            print("       Check the repository URL and your network connection.")
            sys.exit(1)

        try:
            root = et.fromstring(stdout)
        except et.ParseError:
            print("\nERROR: The SVN log for {} was not valid XML.".format(board_filename))
            sys.exit(1)

        commits = []

        for entry in root.findall('./logentry'):
            rev = entry.attrib['revision']
            try:
                author_str = entry.find('author').text
            except:
                author_str = "[author]"
            date_str = entry.find('date').text
            date_obj = datetime.strptime(date_str, '%Y-%m-%dT%H:%M:%S.%fZ')
            date = date_obj.strftime("%Y-%m-%d %H:%M")
            msg_str = entry.find('msg').text if entry.find('msg').text else "[Message]"
            artifact = "{} | {} | {} | {}".format(rev, date, author_str, msg_str)
            commits.append(artifact)

        artifacts = [generic_scm.WORKING_COPY] + commits

        return artifacts

    @staticmethod
    def split_repo_path(kicad_project_path):
        """Returns the root folder of the repository"""

        cmd = ["svn", "info", "--show-item", "wc-root"]
        stdout, _ = settings.run_cmd(kicad_project_path, cmd)
        repo_path = stdout.strip()

        kicad_project_dir = os.path.relpath(kicad_project_path, repo_path)

        return repo_path, kicad_project_dir
