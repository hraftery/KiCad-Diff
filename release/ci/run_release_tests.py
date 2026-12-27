#!/usr/bin/env python3
"""Run the KiCad-Diff release checks against one installed KiCad version.

Note this is **AI written**. It looks about 3x longer than I expected, so
if there's stuff that can be stripped out I'd be glad to see it.

For every fixture in ``KiCad-Diff_Fixtures/manifest.json`` matching the
installed KiCad major version this script:

1. builds the fixture's ``rev1`` and ``rev2`` snapshots into temporary git,
   SVN and Fossil repositories;
2. runs ``kidiff`` headless on each repository, comparing ``rev1`` with
   ``rev2`` (and for the first fixture of each version also ``rev1`` against
   the working copy);
3. checks that both PCB and schematic SVGs/pages were generated and that the
   expected differences appear in the generated HTML.

The script only uses the Python standard library. It invokes ``kidiff`` with
the same Python interpreter, so run it with the interpreter that has wxPython
and the KiCad Python tools available (on the Linux release VMs this is the
system ``python3``).

``--json-out`` writes a machine-readable summary of the run (one ``results``
entry per fixture/SCM/case) and ``--badge-out`` writes a shields.io endpoint
badge document derived from it. ``--badges-dir`` instead writes one badge
for the whole run plus one for each SCM. All are written even when the run
fails or errors, so a CI job can publish the failing result as a badge.
"""

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time


FIXED_AUTHOR = "KiCad-Diff release test"
FIXED_EMAIL = "release-test@example.invalid"
GIT_REV1_DATE = "2020-01-01T00:00:00+0000"
GIT_REV2_DATE = "2020-01-02T00:00:00+0000"
FOSSIL_KEEP = {".fslckout", "_FOSSIL_", ".fossil"}
SVN_KEEP = {".svn"}

SUMMARY_SCHEMA = "kidiff-release-summary/1"

SCM_TOOLS = {
    "git": ["git"],
    "svn": ["svn", "svnadmin"],
    "fossil": ["fossil"],
}


class ReleaseError(RuntimeError):
    pass


def utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def write_json(path, document):
    """Write a JSON document to path atomically, creating its directory."""

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(temporary, path)


def record_result(summary, fixture_id, scm, case, status, seconds=None, error=None):
    summary["results"].append({
        "fixture": fixture_id,
        "scm": scm,
        "case": case,
        "status": status,
        "seconds": None if seconds is None else round(seconds, 3),
        "error": error,
    })


def badge_document(summary, scm=None):
    """Build the shields.io endpoint badge for a run summary or one SCM."""

    major = summary.get("kicad_major")
    if scm is None:
        totals = summary.get("totals") or {}
        passed = totals.get("passed", 0)
        failed = totals.get("failed", 0)
        status = summary.get("status")
        label = "KiCad {}".format(major) if major else "release check"
    else:
        results = [
            item for item in summary.get("results") or []
            if item.get("scm") == scm
        ]
        passed = sum(1 for item in results if item.get("status") == "passed")
        failed = len(results) - passed
        if summary.get("status") == "error":
            status = "error"
        elif failed:
            status = "failed"
        else:
            status = "passed"
        label = "KiCad {} {}".format(major, scm) if major else scm
    total = passed + failed
    message = "{}/{} passed".format(passed, total)
    if status == "passed":
        color = "brightgreen"
    elif status == "failed":
        color = "red"
    else:
        message = "error"
        color = "lightgrey"
    return {
        "schemaVersion": 1,
        "label": label,
        "message": message,
        "color": color,
    }


def write_badges_dir(path, summary):
    """Write the overall and per-SCM shields.io endpoint badges to a directory."""

    major = summary.get("kicad_major")
    stem = "kicad-{}".format(major) if major else "release-check"
    write_json(os.path.join(path, stem + ".json"), badge_document(summary))
    for scm in summary.get("scms") or []:
        write_json(
            os.path.join(path, "{}-{}.json".format(stem, scm)),
            badge_document(summary, scm),
        )


def run_cmd(cmd, cwd=None, env=None, stdin=None, timeout=600):
    """Run a command and return its CompletedProcess with merged output."""

    return subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        stdin=stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=timeout,
    )


def run_checked(cmd, cwd=None, env=None, timeout=600):
    result = run_cmd(cmd, cwd=cwd, env=env, timeout=timeout)
    if result.returncode != 0:
        raise ReleaseError(
            "command failed ({}): {}\n{}".format(
                result.returncode,
                " ".join(shlex.quote(str(part)) for part in cmd),
                result.stdout,
            )
        )
    return result.stdout


def require_tools(names):
    missing = [name for name in names if shutil.which(name) is None]
    if missing:
        raise ReleaseError("missing required tool(s) on PATH: {}".format(", ".join(missing)))


def copy_contents(src, dst):
    os.makedirs(dst, exist_ok=True)
    for name in os.listdir(src):
        source = os.path.join(src, name)
        destination = os.path.join(dst, name)
        if os.path.isdir(source) and not os.path.islink(source):
            if os.path.exists(destination):
                shutil.rmtree(destination)
            shutil.copytree(source, destination, symlinks=True)
        else:
            if os.path.isdir(destination) and not os.path.islink(destination):
                shutil.rmtree(destination)
            elif os.path.lexists(destination):
                os.unlink(destination)
            shutil.copy2(source, destination, follow_symlinks=False)


def replace_contents(dst, src, keep):
    """Replace the contents of dst with src, preserving SCM metadata in keep."""

    for name in os.listdir(dst):
        if name in keep:
            continue
        path = os.path.join(dst, name)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.unlink(path)
    copy_contents(src, dst)


def git_commit(repo, message, date):
    env = os.environ.copy()
    env["GIT_AUTHOR_DATE"] = date
    env["GIT_COMMITTER_DATE"] = date
    run_checked(["git", "add", "-A"], cwd=repo, env=env)
    run_checked(["git", "commit", "-q", "-m", message], cwd=repo, env=env)
    return run_checked(["git", "rev-parse", "HEAD"], cwd=repo, env=env).strip()


def seed_git(fixture, work_dir):
    repo = os.path.join(work_dir, "repo")
    os.makedirs(repo)
    run_checked(["git", "init", "-q", "--template="], cwd=repo)
    # git init's -b/--initial-branch flag needs git 2.28; Ubuntu 20.04 ships
    # git 2.25.1, so set the unborn branch with symbolic-ref instead.
    run_checked(["git", "symbolic-ref", "HEAD", "refs/heads/main"], cwd=repo)
    run_checked(["git", "config", "user.name", FIXED_AUTHOR], cwd=repo)
    run_checked(["git", "config", "user.email", FIXED_EMAIL], cwd=repo)
    run_checked(["git", "config", "commit.gpgsign", "false"], cwd=repo)

    rev1 = os.path.join(fixture["path"], "rev1")
    rev2 = os.path.join(fixture["path"], "rev2")
    copy_contents(rev1, repo)
    rev_a = git_commit(repo, "rev1", GIT_REV1_DATE)
    replace_contents(repo, rev2, {".git"})
    rev_b = git_commit(repo, "rev2", GIT_REV2_DATE)
    return {"repo": repo, "rev_a": rev_a, "rev_b": rev_b}


def svn_head(url):
    return run_checked(["svn", "info", "--show-item", "revision", url]).strip()


def seed_svn(fixture, work_dir):
    repo = os.path.join(work_dir, "repo")
    run_checked(["svnadmin", "create", repo])
    url = "file://" + repo
    rev1 = os.path.join(fixture["path"], "rev1")
    rev2 = os.path.join(fixture["path"], "rev2")

    run_checked(
        ["svn", "import", "--non-interactive", "-q", "-m", "rev1",
         "--username", "release-test", rev1, url]
    )
    first_revision = svn_head(url)

    wc = os.path.join(work_dir, "wc")
    run_checked(["svn", "checkout", "--non-interactive", "-q", url, wc])
    replace_contents(wc, rev2, SVN_KEEP)

    status = run_checked(["svn", "status"], cwd=wc)
    for line in status.splitlines():
        if not line:
            continue
        marker = line[0]
        path = line[8:]
        if marker == "?":
            run_checked(
                ["svn", "add", "--parents", "--non-interactive", path], cwd=wc
            )
        elif marker == "!":
            run_checked(
                ["svn", "delete", "--force", "--non-interactive", path], cwd=wc
            )

    run_checked(
        ["svn", "commit", "--non-interactive", "-q", "-m", "rev2",
         "--username", "release-test", wc]
    )
    return {"repo": wc, "rev_a": first_revision, "rev_b": svn_head(url)}


def fossil_hash(wc):
    output = run_checked(["fossil", "status"], cwd=wc)
    for line in output.splitlines():
        if line.startswith("checkout:"):
            return line.split()[1]
    raise ReleaseError("could not find checkout hash in fossil status:\n{}".format(output))


def seed_fossil(fixture, work_dir):
    repo_file = os.path.join(work_dir, "fixture.fossil")
    wc = os.path.join(work_dir, "wc")
    os.makedirs(wc)
    run_checked(["fossil", "init", repo_file])
    users = run_checked(["fossil", "user", "list", "-R", repo_file])
    if not any(line.split() and line.split()[0] == "release-test" for line in users.splitlines()):
        run_checked([
            "fossil", "user", "new", "release-test", FIXED_EMAIL, "",
            "-R", repo_file,
        ])
    run_checked(["fossil", "open", repo_file], cwd=wc)

    rev1 = os.path.join(fixture["path"], "rev1")
    rev2 = os.path.join(fixture["path"], "rev2")
    copy_contents(rev1, wc)
    run_checked(["fossil", "add", "."], cwd=wc)
    run_checked(
        ["fossil", "commit", "--no-warnings", "-m", "rev1",
         "--user", "release-test"],
        cwd=wc,
    )
    rev_a = fossil_hash(wc)

    replace_contents(wc, rev2, FOSSIL_KEEP)
    run_checked(["fossil", "add", "."], cwd=wc)
    run_checked(
        ["fossil", "commit", "--no-warnings", "-m", "rev2",
         "--user", "release-test"],
        cwd=wc,
    )
    rev_b = fossil_hash(wc)
    return {"repo": wc, "rev_a": rev_a, "rev_b": rev_b}


SEEDERS = {
    "git": seed_git,
    "svn": seed_svn,
    "fossil": seed_fossil,
}


def detect_kicad_major(kicad_cli):
    output = run_checked([kicad_cli, "version"], timeout=60).strip()
    match = re.search(r"(\d+)\.\d+", output)
    if not match:
        raise ReleaseError("could not parse KiCad version from {!r}".format(output))
    return int(match.group(1)), output


def kidiff_environment(repo_root):
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    # Keep SCM output parsing independent of the runner's locale.
    env["LC_ALL"] = "C"
    return env


def run_kidiff(repo_root, python, fixture, seeded, scm, revision_a, revision_b,
               output_dir, log_path, timeout):
    board_path = os.path.join(seeded["repo"], fixture["project"]["board"])
    # Pass the project directory, not the board file: an explicit .kicad_pcb
    # path means board-only scope, while these fixtures verify schematic output
    # too.
    project_dir = os.path.dirname(board_path)
    cmd = [
        python,
        os.path.join(repo_root, "kidiff", "kidiff.py"),
        project_dir,
        "-a", revision_a,
        "-b", revision_b,
        "-s", scm,
        "-o", output_dir,
        "-w",
        "--no-browser",
    ]
    start = time.time()
    try:
        result = run_cmd(
            cmd,
            cwd=repo_root,
            env=kidiff_environment(repo_root),
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        output = error.output or ""
        with open(log_path, "w", encoding="utf-8") as handle:
            handle.write("$ {}\n\nTIMEOUT after {}s\n{}".format(
                " ".join(shlex.quote(str(part)) for part in cmd), timeout, output
            ))
        raise ReleaseError("kidiff timed out after {}s".format(timeout))

    with open(log_path, "w", encoding="utf-8") as handle:
        handle.write("$ {}\n\n".format(
            " ".join(shlex.quote(str(part)) for part in cmd)
        ))
        handle.write(result.stdout)
        handle.write("\nexit code: {}\n".format(result.returncode))

    if result.returncode != 0:
        raise ReleaseError("kidiff exited with code {}".format(result.returncode))
    if "Traceback (most recent call last)" in result.stdout:
        raise ReleaseError("kidiff printed a Python traceback")
    if "Skipping schematics diff" in result.stdout:
        raise ReleaseError("kidiff skipped schematic export")
    return time.time() - start


def verify_output(fixture, output_dir):
    errors = []
    index_path = os.path.join(output_dir, "web", "index.html")
    triptych_dir = os.path.join(output_dir, "web", "triptych")

    if not os.path.isfile(index_path):
        return ["missing web/index.html"]
    if not os.path.isdir(triptych_dir):
        return ["missing web/triptych"]

    revision_dirs = sorted(
        name for name in os.listdir(output_dir)
        if name != "web" and os.path.isdir(os.path.join(output_dir, name))
    )
    if len(revision_dirs) != 2:
        errors.append("expected 2 revision output directories, found {}".format(
            revision_dirs
        ))

    revision_svg_counts = []
    for revision in revision_dirs:
        svg_count = 0
        pcb_dir = os.path.join(output_dir, revision, "pcb")
        pcb_files = [
            name for name in os.listdir(pcb_dir)
            if name.endswith(".svg")
        ] if os.path.isdir(pcb_dir) else []
        svg_count += len(pcb_files)
        if not pcb_files:
            errors.append("no PCB SVGs in {}".format(revision))

        sch_dir = os.path.join(output_dir, revision, "sch")
        sch_files = [
            name for name in os.listdir(sch_dir)
            if name.endswith(".svg")
        ] if os.path.isdir(sch_dir) else []
        svg_count += len(sch_files)
        if not sch_files:
            errors.append("no schematic SVGs in {}".format(revision))

        revision_svg_counts.append(svg_count)

    triptych_pages = [
        name for name in os.listdir(triptych_dir) if name.endswith(".html")
    ]
    expected_pages = max(revision_svg_counts) if revision_svg_counts else 0
    if expected_pages and len(triptych_pages) < expected_pages:
        errors.append(
            "expected at least {} triptych pages, found {}".format(
                expected_pages, len(triptych_pages)
            )
        )

    with open(index_path, "r", encoding="utf-8") as handle:
        index_html = handle.read()

    descriptions = re.findall(r'<div class="desc">(.*?)</div>', index_html, re.S)
    if not descriptions:
        errors.append("no gallery tiles in index.html")
    else:
        changed = [item for item in descriptions if " (=)" not in item]
        expected = fixture.get("expected", {})
        minimum = expected.get("changed_gallery_tiles_min", 1)
        if len(changed) < minimum:
            errors.append(
                "expected at least {} changed gallery tiles, found {}: {}".format(
                    minimum, len(changed), changed
                )
            )

    expected = fixture.get("expected", {})
    marker = expected.get("changed_marker")
    if marker:
        board_pages = []
        schematic_pages = []
        for page in triptych_pages:
            if re.search(r"-\d{2}-", page):
                board_pages.append(page)
            else:
                schematic_pages.append(page)

        def page_contains(pages):
            for page in pages:
                with open(os.path.join(triptych_dir, page), "r", encoding="utf-8") as handle:
                    if marker in handle.read():
                        return True
            return False

        if expected.get("board_diff", True) and not page_contains(board_pages):
            errors.append("no board triptych page contains {!r}".format(marker))
        if (
            expected.get("schematic_diff", True)
            and not page_contains(schematic_pages)
        ):
            errors.append("no schematic triptych page contains {!r}".format(marker))

    return errors


def load_manifest(fixtures_dir):
    manifest_path = os.path.join(fixtures_dir, "manifest.json")
    with open(manifest_path, "r", encoding="utf-8") as handle:
        manifest = json.load(handle)

    fixtures = manifest.get("fixtures", [])
    for fixture in fixtures:
        fixture["path"] = os.path.join(fixtures_dir, fixture["path"])
        for subdir in ("rev1", "rev2"):
            if not os.path.isdir(os.path.join(fixture["path"], subdir)):
                raise ReleaseError(
                    "fixture {} is missing {}".format(fixture.get("id"), subdir)
                )
        board = os.path.join(fixture["path"], "rev1", fixture["project"]["board"])
        if not os.path.isfile(board):
            raise ReleaseError("fixture {} is missing {}".format(
                fixture.get("id"), fixture["project"]["board"]
            ))
    return fixtures


def parse_args(argv=None):
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--fixtures",
        default=os.environ.get(
            "KIDIFF_FIXTURES",
            os.path.join(os.path.dirname(repo_root), "KiCad-Diff_Fixtures"),
        ),
        help="Path to the KiCad-Diff_Fixtures checkout (default: sibling repo)",
    )
    parser.add_argument(
        "--kicad-major",
        type=int,
        choices=(7, 8, 9, 10),
        help="Expected KiCad major version (default: detected from kicad-cli)",
    )
    parser.add_argument(
        "--scm",
        action="append",
        choices=("git", "svn", "fossil"),
        help="SCM to exercise (repeatable; default: all three)",
    )
    parser.add_argument(
        "--fixture",
        action="append",
        help="Only run fixtures whose id contains this substring (repeatable)",
    )
    parser.add_argument(
        "--kidiff-python",
        default=sys.executable,
        help="Python interpreter used to run kidiff (default: this interpreter)",
    )
    parser.add_argument(
        "--work-dir",
        help="Directory for repositories, outputs and logs (default: a temp dir)",
    )
    parser.add_argument(
        "--keep-work",
        action="store_true",
        help="Keep successful repositories/outputs as well as failure artifacts",
    )
    parser.add_argument(
        "--skip-working-copy",
        action="store_true",
        help="Skip the rev1-vs-working-copy case for the first fixture",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=1800,
        help="Timeout per kidiff run in seconds (default: 1800)",
    )
    parser.add_argument(
        "--json-out",
        help="Write a run summary JSON to this path (also on failure/error)",
    )
    parser.add_argument(
        "--badge-out",
        help="Write a shields.io endpoint badge JSON to this path (also on failure/error)",
    )
    parser.add_argument(
        "--badges-dir",
        help="Write shields.io endpoint badge JSON files to this directory: "
             "kicad-<major>.json and kicad-<major>-<scm>.json per SCM "
             "(also on failure/error)",
    )
    return parser.parse_args(argv), repo_root


def run(args, repo_root, summary):
    """Run the selected fixtures, appending results to summary. Returns exit code."""

    if args.work_dir:
        work_root = os.path.abspath(args.work_dir)
        shutil.rmtree(work_root, ignore_errors=True)
        os.makedirs(work_root)
    else:
        work_root = tempfile.mkdtemp(prefix="kidiff-release-")
    logs_dir = os.path.join(work_root, "logs")
    runs_dir = os.path.join(work_root, "runs")
    os.makedirs(logs_dir)
    os.makedirs(runs_dir)

    print("work dir: {}".format(work_root), flush=True)
    print("repo:     {}".format(repo_root), flush=True)
    print("fixtures: {}".format(os.path.abspath(args.fixtures)), flush=True)

    # kidiff now invokes the bundled plot_kicad_pcb.py with its own interpreter,
    # so the wrapper does not need to be found on PATH.
    require_tools(["kicad-cli"])
    kicad_cli = shutil.which("kicad-cli")
    detected_major, version_text = detect_kicad_major(kicad_cli)
    print("kicad-cli: {} (reports {})".format(kicad_cli, version_text), flush=True)
    if args.kicad_major is not None and args.kicad_major != detected_major:
        raise ReleaseError(
            "requested KiCad {} but kicad-cli reports {}".format(
                args.kicad_major, version_text
            )
        )
    major = args.kicad_major or detected_major
    summary["kicad_major"] = major
    summary["kicad_version"] = version_text

    wx_check = run_cmd([args.kidiff_python, "-c", "import wx"], timeout=60)
    if wx_check.returncode != 0:
        raise ReleaseError(
            "{} cannot import wxPython:\n{}".format(args.kidiff_python, wx_check.stdout)
        )

    scms = args.scm or list(SCM_TOOLS)
    for scm in scms:
        require_tools(SCM_TOOLS[scm])

    fixtures = load_manifest(args.fixtures)
    fixtures = [item for item in fixtures if item.get("kicad_major") == major]
    if args.fixture:
        fixtures = [
            item for item in fixtures
            if any(needle in item["id"] for needle in args.fixture)
        ]
    if not fixtures:
        raise ReleaseError("no fixtures selected for KiCad {}".format(major))

    summary["fixtures"] = [item["id"] for item in fixtures]
    summary["scms"] = scms

    print("kiCad major: {}; fixtures: {}; SCMs: {}".format(
        major, ", ".join(item["id"] for item in fixtures), ", ".join(scms)
    ), flush=True)

    first_fixture = fixtures[0]
    failures = []
    passed = 0

    for fixture in fixtures:
        for scm in scms:
            combo_name = "{}-{}".format(fixture["id"].replace("/", "_"), scm)
            combo_dir = os.path.join(runs_dir, combo_name)
            os.makedirs(combo_dir, exist_ok=True)

            cases = [("history", "rev_a", "rev_b")]
            if fixture is first_fixture and not args.skip_working_copy:
                cases.append(("wc", "rev_a", "wc"))

            combo_failed = False
            try:
                seeded = SEEDERS[scm](fixture, combo_dir)
            except Exception as error:
                combo_failed = True
                message = "{} [{}] seeding failed: {}".format(
                    fixture["id"], scm, error
                )
                failures.append(message)
                record_result(
                    summary, fixture["id"], scm, "seed", "failed", error=str(error)
                )
                print("[FAIL] {}".format(message), flush=True)
                continue

            for case_name, key_a, key_b in cases:
                label = "{} [{}] {}".format(fixture["id"], scm, case_name)
                revision_a = seeded[key_a]
                revision_b = "wc" if key_b == "wc" else seeded[key_b]
                output_dir = os.path.join(combo_dir, "out-" + case_name)
                log_path = os.path.join(
                    logs_dir, "{}-{}.log".format(combo_name, case_name)
                )
                try:
                    elapsed = run_kidiff(
                        repo_root,
                        args.kidiff_python,
                        fixture,
                        seeded,
                        scm,
                        revision_a,
                        revision_b,
                        output_dir,
                        log_path,
                        args.timeout,
                    )
                    errors = verify_output(fixture, output_dir)
                    if errors:
                        raise ReleaseError("; ".join(errors))
                except Exception as error:
                    combo_failed = True
                    message = "{}: {} (log: {})".format(label, error, log_path)
                    failures.append(message)
                    record_result(
                        summary, fixture["id"], scm, case_name, "failed",
                        error=str(error),
                    )
                    print("[FAIL] {}: {}".format(label, error), flush=True)
                else:
                    passed += 1
                    record_result(
                        summary, fixture["id"], scm, case_name, "passed",
                        seconds=elapsed,
                    )
                    print("[PASS] {} ({:.1f}s)".format(label, elapsed), flush=True)

            if combo_failed:
                print("       kept artifacts in {}".format(combo_dir), flush=True)
            elif not args.keep_work:
                shutil.rmtree(combo_dir, ignore_errors=True)

    print("", flush=True)
    print("passed: {}, failed: {}".format(passed, len(failures)), flush=True)
    if failures:
        print("failures:", flush=True)
        for failure in failures:
            print(" - {}".format(failure), flush=True)
        return 1
    return 0


def main(argv=None):
    args, repo_root = parse_args(argv)
    summary = {
        "schema": SUMMARY_SCHEMA,
        "kicad_major": args.kicad_major,
        "kicad_version": None,
        "started_at": utc_now(),
        "finished_at": None,
        "status": "error",
        "fixtures": [],
        "scms": list(args.scm) if args.scm else list(SCM_TOOLS),
        "totals": {"passed": 0, "failed": 0},
        "results": [],
        "error": None,
    }
    exit_code = 1
    try:
        exit_code = run(args, repo_root, summary)
        summary["status"] = "passed" if exit_code == 0 else "failed"
    except ReleaseError as error:
        print("ERROR: {}".format(error), file=sys.stderr, flush=True)
        summary["status"] = "error"
        summary["error"] = str(error)
        exit_code = 1
    finally:
        passed = sum(
            1 for item in summary["results"] if item["status"] == "passed"
        )
        summary["totals"] = {
            "passed": passed,
            "failed": len(summary["results"]) - passed,
        }
        summary["finished_at"] = utc_now()
        try:
            if args.json_out:
                write_json(args.json_out, summary)
            if args.badge_out:
                write_json(args.badge_out, badge_document(summary))
            if args.badges_dir:
                write_badges_dir(args.badges_dir, summary)
        except OSError as error:
            print(
                "ERROR: could not write JSON report: {}".format(error),
                file=sys.stderr,
                flush=True,
            )
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
