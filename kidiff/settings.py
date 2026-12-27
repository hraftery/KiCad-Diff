import os
import sys

from subprocess import PIPE, Popen
from typing import List, Tuple

try:
    from . import tool_paths
except ImportError:
    import tool_paths

args = ""

global verbose

global gitProg
global fossilProg
global svnProg
global diffProg
global grepProg

global sch_plot_prog
global pcb_plot_cmd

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

sch_plot_prog = tool_paths.find_kicad_cli()

# Plot PCB layers through the script bundled next to this module, using the
# current interpreter (or the runtime Python when embedded KiCad reports its
# GUI executable) rather than relying on a plot_kicad_pcb wrapper on PATH.
pcb_plot_cmd = [
    tool_paths.resolve_python_executable(),
    os.path.join(os.path.dirname(os.path.realpath(__file__)), "plot_kicad_pcb.py"),
]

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

def run_cmd(exec_path: str, cmd: List[str], report_stderr: bool = True) -> Tuple[str, str]:

    stdout, stderr, _ret = run_cmd_status(exec_path, cmd, report_stderr=report_stderr)

    return stdout, stderr


def run_cmd_status(exec_path: str, cmd: List[str], report_stderr: bool = True) -> Tuple[str, str, int]:
    """Run a command and return ``(stdout, stderr, exit code)``.

    stdout is returned verbatim. Callers that parse text trim it themselves
    (``stdout.strip()``), and callers that save it — file extracts such as
    ``git show``, ``svn cat``, ``fossil cat`` — need the exact bytes, so a
    default trim would silently corrupt them.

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

    return stdout, stderr, ret
