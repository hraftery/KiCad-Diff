import sys

from subprocess import PIPE, Popen
from typing import List, Tuple

import shutil

args = ""

global verbose

global gitProg
global fossilProg
global svnProg
global diffProg
global grepProg

global sch_plot_prog
global pcb_plot_prog

global output_dir
global web_dir
global live_assets
global no_cache

verbose = 0

# Serve assets and re-render pages from kidiff/assets/ while a webserver runs.
live_assets = False

# Fetch commit files again even when their output folders already hold them.
no_cache = False

gitProg = "git"
fossilProg = "fossil"
svnProg = "svn"
diffProg = "diff"
grepProg = "grep"

sch_plot_prog = shutil.which('kicad-cli')
pcb_plot_prog = "plot_kicad_pcb"

web_dir = "web"

class bcolors:
    HEADER = '\033[95m'
    OKBLUE = '\033[94m'
    OKCYAN = '\033[96m'
    OKGREEN = '\033[92m'
    WARNING = '\033[93m'
    FAIL = '\033[91m'
    ENDC = '\033[0m'
    BOLD = '\033[1m'
    UNDERLINE = '\033[4m'

def run_cmd(exec_path: str, cmd: List[str], strip_output: bool = True, report_stderr: bool = True) -> Tuple[str, str]:

    stdout, stderr, _ret = run_cmd_status(exec_path, cmd, strip_output=strip_output, report_stderr=report_stderr)

    return stdout, stderr


def run_cmd_status(exec_path: str, cmd: List[str], strip_output: bool = True, report_stderr: bool = True) -> Tuple[str, str, int]:
    """Run a command like run_cmd, also returning its exit code.

    Callers that parse structured output need the exit code so they can report
    a failed call instead of choking on a half-written payload.

    ``strip_output=False`` keeps the command's stdout verbatim. File extracts
    (``git show``, ``svn cat``, ``fossil cat``) need that so the saved revision
    stays byte-identical to the working copy; most callers want the default,
    which trims the surrounding whitespace from parsed command output.

    ``report_stderr=False`` suppresses the automatic failure message. Callers
    running a command whose non-zero exit is an expected answer (SCM detection
    probing for a repository) set it so normal output stays quiet. The stderr
    is still returned either way, so the caller can decide what to do with it;
    ``-vvv`` always prints it.
    """

    if verbose > 1:
        print("")
        print(bcolors.WARNING + "Path:", exec_path + bcolors.ENDC)
        print(bcolors.WARNING + " Cmd:", bcolors.OKBLUE + " ".join(cmd) + bcolors.ENDC)

    p = Popen(
        cmd,
        stdin=PIPE,
        stdout=PIPE,
        stderr=PIPE,
        close_fds=True,
        encoding="utf-8",
        cwd=exec_path,
    )

    stdout, stderr = p.communicate()
    ret = p.wait()

    if verbose > 3:
        print(bcolors.OKCYAN + stdout + bcolors.ENDC)

    if verbose > 2:
        print(bcolors.FAIL + stderr + bcolors.ENDC)
    elif report_stderr and ret != 0 and stderr.strip():
        # A failing command (e.g. an unreachable svn server) explains itself on
        # stderr. Show that even without -v, otherwise only the caller's
        # downstream exception is visible.
        print(bcolors.FAIL + stderr.strip() + bcolors.ENDC, file=sys.stderr)

    if verbose > 1:
        if ret == 0:
            print(bcolors.OKGREEN + "Code:", str(ret) + bcolors.ENDC)
        else:
            print(bcolors.FAIL + "Code:", str(ret) + bcolors.ENDC)


    if strip_output:
        stdout = stdout.strip("\n ")

    return stdout, stderr, ret
