import time
import os
import shutil
import sys
import settings
from scms.generic import scm as generic_scm
from xml.parsers.expat import ParserCreate
import xml.etree.ElementTree as et
from datetime import datetime

class scm(generic_scm):

    @staticmethod
    def get_boards(kicad_pcb_path, repo_path, kicad_project_dir, board_filename, commit_a, commit_b):
        """Given two SVN revisions, write out two kicad_pcb files to their respective
        directories (named after the revision number). Returns the date and time of both commits"""

        if scm.is_working_copy(commit_a, board_filename):
            commit_a = board_filename

        if scm.is_working_copy(commit_b, board_filename):
            commit_b = board_filename

        if not commit_a == board_filename:
            artifact1, *tail = commit_a.split(" |")
        else:
            artifact1 = generic_scm.WORKING_COPY_DIR

        if not commit_b == board_filename:
            artifact2, *tail = commit_b.split(" |")
        else:
            artifact2 = generic_scm.WORKING_COPY_DIR

        # Using this to fix the path when there is no subproject
        prj_path = kicad_project_dir + "/"
        if kicad_project_dir == ".":
            prj_path = ""

        board_subpath = os.path.join(prj_path, board_filename)

        cache1 = scm.read_revision_cache(
            settings.output_dir, artifact1, generic_scm.PCB_CACHE, "svn",
            repo_path, artifact1, board_subpath, board_filename,
        )
        cache2 = scm.read_revision_cache(
            settings.output_dir, artifact2, generic_scm.PCB_CACHE, "svn",
            repo_path, artifact2, board_subpath, board_filename,
        )

        if (cache1 is None or cache2 is None) and (not commit_a == board_filename) and (not commit_b == board_filename):
            cmd = ["svn", "diff", "--summarize", "-r", artifact1 + ":" + artifact2, prj_path + board_filename,]

            stdout, stderr = settings.run_cmd(repo_path, cmd)
            changed, *boardName = stdout

            if changed != "M":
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
                time1 = cache1["datetime"]
            else:
                svnArtifact1 = ["svn", "cat", "-r", artifact1, board_subpath]
                stdout, stderr = settings.run_cmd(repo_path, svnArtifact1)
                with open(os.path.join(outputDir1, board_filename), "w") as fout1:
                    fout1.write(stdout)

                svnDateTime1 = ["svn", "log", "-r", artifact1]
                stdout, stderr = settings.run_cmd(repo_path, svnDateTime1)
                cmt = (stdout.splitlines()[1]).split("|")
                _, SVNdate1, SVNtime1, SVNutc, *_ = cmt[2].split(" ")
                time1 = SVNdate1 + " " + SVNtime1

                scm.write_revision_cache(
                    settings.output_dir, artifact1, generic_scm.PCB_CACHE, "svn",
                    repo_path, artifact1, board_subpath, time1,
                )
        else:
            artifact1 = board_filename
            shutil.copyfile(kicad_pcb_path, os.path.join(outputDir1, board_filename))
            modTimesinceEpoc = os.path.getmtime(kicad_pcb_path)
            SVNdate1 = time.strftime("%Y-%m-%d", time.localtime(modTimesinceEpoc))
            SVNtime1 = time.strftime("%H:%M:%S", time.localtime(modTimesinceEpoc))
            time1 = SVNdate1 + " " + SVNtime1

        if not commit_b == board_filename:
            if cache2 is not None:
                time2 = cache2["datetime"]
            else:
                svnArtifact2 = ["svn", "cat", "-r", artifact2, board_subpath]
                stdout, stderr = settings.run_cmd(repo_path, svnArtifact2)
                with open(os.path.join(outputDir2, board_filename), "w") as fout2:
                    fout2.write(stdout)

                svnDateTime2 = ["svn", "log", "-r", artifact2]
                stdout, stderr = settings.run_cmd(repo_path, svnDateTime2)
                cmt = (stdout.splitlines()[1]).split("|")
                _, SVNdate2, SVNtime2, SVNutc, *_ = cmt[2].split(" ")
                time2 = SVNdate2 + " " + SVNtime2

                scm.write_revision_cache(
                    settings.output_dir, artifact2, generic_scm.PCB_CACHE, "svn",
                    repo_path, artifact2, board_subpath, time2,
                )
        else:
            artifact2 = board_filename
            shutil.copyfile(kicad_pcb_path, os.path.join(outputDir2, board_filename))
            modTimesinceEpoc = os.path.getmtime(kicad_pcb_path)
            SVNdate2 = time.strftime("%Y-%m-%d", time.localtime(modTimesinceEpoc))
            SVNtime2 = time.strftime("%H:%M:%S", time.localtime(modTimesinceEpoc))
            time2 = SVNdate2 + " " + SVNtime2

        return artifact1, artifact2, time1 + " " + time2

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
    
    @staticmethod
    def get_pages(kicad_sch_path, repo_path, kicad_project_dir, page_filename, commit_a, commit_b):
        """Given two svn commits (in the format returned by the oddly named `get_artefacts`),
        write out two sets of kicad_sch files to their respective directories (named after the
        artifact). Returns the date and time of both commits"""
        
        if scm.is_working_copy_page(commit_a, page_filename):
            commit_a = page_filename
        
        if scm.is_working_copy_page(commit_b, page_filename):
            commit_b = page_filename
        
        isLocal1 = scm.is_working_copy_page(commit_a, page_filename)
        isLocal2 = scm.is_working_copy_page(commit_b, page_filename)
        
        rev1 = generic_scm.WORKING_COPY_DIR if isLocal1 else commit_a.split(" ")[0]
        rev2 = generic_scm.WORKING_COPY_DIR if isLocal2 else commit_b.split(" ")[0]
        
        # Fix the path when there is no subproject
        prj_path = kicad_project_dir + "/"
        if kicad_project_dir == ".":
            prj_path = ""

        cache1 = scm.read_revision_cache(
            settings.output_dir, rev1, generic_scm.SCH_CACHE, "svn",
            repo_path, rev1, kicad_project_dir, page_filename,
        )
        cache2 = scm.read_revision_cache(
            settings.output_dir, rev2, generic_scm.SCH_CACHE, "svn",
            repo_path, rev2, kicad_project_dir, page_filename,
        )

        if (cache1 is None or cache2 is None) and (not isLocal1) and (not isLocal2):
            cmd = ["svn", "diff", "--summarize", "-r", rev1 + ":" + rev2, kicad_project_dir]
            stdout, stderr = settings.run_cmd(repo_path, cmd)
            changed = any(path.endswith(".kicad_sch") for path in stdout.splitlines())
            
            if not changed: # just show a message, but then carry on so the files still get written
                print("\nThere is no difference in .kicad_sch file in selected commits")
        
        outputDir1 = os.path.join(settings.output_dir, rev1)
        outputDir2 = os.path.join(settings.output_dir, rev2)
        if not os.path.exists(outputDir1):
            os.makedirs(outputDir1)
        if not os.path.exists(outputDir2):
            os.makedirs(outputDir2)
        
        if cache1 is None:
            scm._write_pages(repo_path, kicad_project_dir, prj_path, outputDir1, rev1, isLocal1, page_filename)
            scm.write_revision_cache(
                settings.output_dir, rev1, generic_scm.SCH_CACHE, "svn",
                repo_path, rev1, kicad_project_dir, None,
            )

        if cache2 is None:
            scm._write_pages(repo_path, kicad_project_dir, prj_path, outputDir2, rev2, isLocal2, page_filename)
            scm.write_revision_cache(
                settings.output_dir, rev2, generic_scm.SCH_CACHE, "svn",
                repo_path, rev2, kicad_project_dir, None,
            )
    
    @staticmethod
    def get_revision_info(repo_path, kicad_project_dir, filename, commit_a, commit_b, page=False):
        """Normalise SVN revisions to revision folders and return their datetimes."""

        def normalise(commit):
            is_wc = (
                scm.is_working_copy_page(commit, filename)
                if page
                else scm.is_working_copy(commit, filename)
            )
            if is_wc:
                return generic_scm.WORKING_COPY_DIR, True
            return commit.split(" |")[0].strip(), False

        def datetime_for(artifact, is_wc):
            if is_wc:
                return generic_scm.working_copy_datetime(repo_path, kicad_project_dir, filename)

            stdout, _stderr = settings.run_cmd(repo_path, ["svn", "log", "-r", artifact])
            lines = stdout.splitlines()
            if len(lines) >= 2:
                parts = lines[1].split("|")
                if len(parts) >= 3:
                    fields = parts[2].split(" ")
                    if len(fields) >= 3:
                        return fields[1] + " " + fields[2]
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
