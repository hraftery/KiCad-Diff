import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import zipfile

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO_ROOT, "release", "ci", "run_release_tests.py")
PUBLISH_BADGES = os.path.join(REPO_ROOT, "release", "ci", "publish_badges.sh")
RELEASE_BADGE = os.path.join(REPO_ROOT, "release", "helpers", "write_release_badge.py")
RELEASE = os.path.join(REPO_ROOT, "release", "release.sh")


def load_script():
    spec = importlib.util.spec_from_file_location("run_release_tests", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_badge_document():
    module = load_script()
    passed = module.badge_document({
        "kicad_major": 9,
        "status": "passed",
        "totals": {"passed": 12, "failed": 0},
    })
    assert passed == {
        "schemaVersion": 1,
        "label": "KiCad 9",
        "message": "12/12 passed",
        "color": "brightgreen",
    }
    failed = module.badge_document({
        "kicad_major": 9,
        "status": "failed",
        "totals": {"passed": 10, "failed": 2},
    })
    assert failed["message"] == "10/12 passed"
    assert failed["color"] == "red"
    all_failed = module.badge_document({
        "kicad_major": 9,
        "status": "failed",
        "totals": {"passed": 0, "failed": 2},
    })
    assert all_failed["message"] == "0/2 passed"
    errored = module.badge_document(
        {"kicad_major": None, "status": "error", "totals": {}}
    )
    assert errored == {
        "schemaVersion": 1,
        "label": "release check",
        "message": "error",
        "color": "lightgrey",
    }

    scm_summary = {
        "kicad_major": 9,
        "status": "failed",
        "totals": {"passed": 2, "failed": 1},
        "results": [
            {"scm": "git", "status": "passed"},
            {"scm": "svn", "status": "failed"},
            {"scm": "fossil", "status": "passed"},
        ],
    }
    assert module.badge_document(scm_summary, "git") == {
        "schemaVersion": 1,
        "label": "KiCad 9 git",
        "message": "1/1 passed",
        "color": "brightgreen",
    }
    assert module.badge_document(scm_summary, "svn") == {
        "schemaVersion": 1,
        "label": "KiCad 9 svn",
        "message": "0/1 passed",
        "color": "red",
    }
    assert module.badge_document(scm_summary, "fossil") == {
        "schemaVersion": 1,
        "label": "KiCad 9 fossil",
        "message": "1/1 passed",
        "color": "brightgreen",
    }
    assert module.badge_document(
        {"kicad_major": 9, "status": "error", "results": []}, "git"
    ) == {
        "schemaVersion": 1,
        "label": "KiCad 9 git",
        "message": "error",
        "color": "lightgrey",
    }


def test_reports_written_when_run_errors(tmp_path):
    summary_path = tmp_path / "out" / "summary.json"
    badge_path = tmp_path / "out" / "badge.json"
    badges_dir = tmp_path / "out" / "badges"
    result = subprocess.run(
        [
            sys.executable, SCRIPT,
            "--fixtures", str(tmp_path),
            "--kicad-major", "9",
            "--json-out", str(summary_path),
            "--badge-out", str(badge_path),
            "--badges-dir", str(badges_dir),
        ],
        env=dict(os.environ, PATH="/nonexistent"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert result.returncode == 1
    assert "missing required tool" in result.stderr

    summary = json.loads(summary_path.read_text())
    assert summary["schema"] == "kidiff-release-summary/1"
    assert summary["status"] == "error"
    assert summary["kicad_major"] == 9
    assert summary["scms"] == ["git", "svn", "fossil"]
    assert summary["results"] == []
    assert summary["totals"] == {"passed": 0, "failed": 0}
    assert "kicad-cli" in summary["error"]

    badge = json.loads(badge_path.read_text())
    assert badge["schemaVersion"] == 1
    assert badge["label"] == "KiCad 9"
    assert badge["message"] == "error"
    assert badge["color"] == "lightgrey"

    assert json.loads((badges_dir / "kicad-9.json").read_text()) == badge
    for scm in ("git", "svn", "fossil"):
        scm_badge = json.loads(
            (badges_dir / "kicad-9-{}.json".format(scm)).read_text()
        )
        assert scm_badge == {
            "schemaVersion": 1,
            "label": "KiCad 9 {}".format(scm),
            "message": "error",
            "color": "lightgrey",
        }


def run_publish(badge_path, bare, major="9", badge_dir=None):
    env = dict(
        os.environ,
        KICAD_MAJOR=major,
        BADGE_REMOTE=str(bare),
    )
    if badge_dir is None:
        env["BADGE_FILE"] = str(badge_path)
    else:
        env["BADGE_DIR"] = str(badge_dir)
    env.pop("GITHUB_REPOSITORY", None)
    return subprocess.run(
        ["bash", PUBLISH_BADGES], env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )


def git_bare(bare, *args):
    return subprocess.run(
        ["git", "--git-dir", str(bare)] + list(args),
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    ).stdout


# Drives publish_badges.sh against a real bare git remote: --slow only.
@pytest.mark.slow
def test_publish_badges_creates_and_updates_branch(tmp_path):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    badge = tmp_path / "badge.json"
    badge.write_text(
        '{"schemaVersion": 1, "label": "KiCad 9", "message": "2/2 passed", '
        '"color": "brightgreen"}\n'
    )
    first = run_publish(badge, bare)
    assert first.returncode == 0, first.stderr
    assert git_bare(bare, "ls-tree", "-r", "--name-only", "badges").split() == [
        "kicad-9.json"
    ]
    stored = json.loads(git_bare(bare, "show", "badges:kicad-9.json"))
    assert stored["message"] == "2/2 passed"

    rerun = run_publish(badge, bare)
    assert rerun.returncode == 0, rerun.stderr
    assert "unchanged" in rerun.stdout
    assert git_bare(bare, "rev-list", "--count", "badges").strip() == "1"

    badge.write_text(
        '{"schemaVersion": 1, "label": "KiCad 9", "message": "1 failed", '
        '"color": "red"}\n'
    )
    changed = run_publish(badge, bare)
    assert changed.returncode == 0, changed.stderr
    assert git_bare(bare, "rev-list", "--count", "badges").strip() == "2"
    assert json.loads(git_bare(bare, "show", "badges:kicad-9.json"))["color"] == "red"

    other = tmp_path / "badge-7.json"
    other.write_text(
        '{"schemaVersion": 1, "label": "KiCad 7", "message": "5/5 passed", '
        '"color": "brightgreen"}\n'
    )
    added = run_publish(other, bare, major="7")
    assert added.returncode == 0, added.stderr
    assert sorted(
        git_bare(bare, "ls-tree", "-r", "--name-only", "badges").split()
    ) == ["kicad-7.json", "kicad-9.json"]


@pytest.mark.slow
def test_publish_badges_dir_publishes_all_badges(tmp_path):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    badges_dir = tmp_path / "badges"
    badges_dir.mkdir()
    overall = {
        "schemaVersion": 1,
        "label": "KiCad 9",
        "message": "12/12 passed",
        "color": "brightgreen",
    }
    git_badge = {
        "schemaVersion": 1,
        "label": "KiCad 9 git",
        "message": "4/4 passed",
        "color": "brightgreen",
    }
    (badges_dir / "kicad-9.json").write_text(json.dumps(overall) + "\n")
    (badges_dir / "kicad-9-git.json").write_text(json.dumps(git_badge) + "\n")

    result = run_publish(None, bare, badge_dir=badges_dir)
    assert result.returncode == 0, result.stderr
    assert sorted(
        git_bare(bare, "ls-tree", "-r", "--name-only", "badges").split()
    ) == ["kicad-9-git.json", "kicad-9.json"]
    stored = json.loads(git_bare(bare, "show", "badges:kicad-9-git.json"))
    assert stored == git_badge

    rerun = run_publish(None, bare, badge_dir=badges_dir)
    assert rerun.returncode == 0, rerun.stderr
    assert "unchanged" in rerun.stdout
    assert git_bare(bare, "rev-list", "--count", "badges").strip() == "1"


def test_release_badge_script_writes_release_badge(tmp_path):
    release_dest = tmp_path / "release.json"
    release_result = subprocess.run(
        [sys.executable, RELEASE_BADGE, "v1.2.3", str(release_dest)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    assert release_result.returncode == 0, release_result.stderr
    assert json.loads(release_dest.read_text()) == {
        "schemaVersion": 1,
        "label": "release",
        "message": "v1.2.3",
        "color": "blue",
    }

    bad_result = subprocess.run(
        [sys.executable, RELEASE_BADGE, "--release", "v1.2.3", str(release_dest)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    assert bad_result.returncode == 2
    assert "usage:" in bad_result.stderr


def release_env():
    return dict(
        os.environ,
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_AUTHOR_NAME="Test",
        GIT_AUTHOR_EMAIL="test@example.com",
        GIT_COMMITTER_NAME="Test",
        GIT_COMMITTER_EMAIL="test@example.com",
    )


def git_repo(repo, *args, input=None):
    return subprocess.run(
        ["git"] + list(args),
        cwd=str(repo), input=input, env=release_env(),
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    ).stdout


def prepare_release_repo(tmp_path, badges):
    bare = tmp_path / "remote.git"
    repo = tmp_path / "repo"
    subprocess.run(
        ["git", "init", "-q", "--bare", "-b", "master", str(bare)],
        check=True, env=release_env(),
    )
    subprocess.run(
        ["git", "init", "-q", "-b", "master", str(repo)],
        check=True, env=release_env(),
    )
    (repo / "release" / "ci").mkdir(parents=True)
    (repo / "release" / "helpers").mkdir(parents=True)
    shutil.copy2(RELEASE, repo / "release" / "release.sh")
    shutil.copy2(RELEASE_BADGE, repo / "release" / "helpers" / "write_release_badge.py")
    shutil.copy2(
        os.path.join(REPO_ROOT, "release", "helpers", "stage_release_pcm.py"),
        repo / "release" / "helpers" / "stage_release_pcm.py",
    )
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store", ".pytest_cache")
    shutil.copytree(
        os.path.join(REPO_ROOT, "kicad"), repo / "kicad", ignore=ignore
    )
    shutil.copytree(
        os.path.join(REPO_ROOT, "kidiff"), repo / "kidiff", ignore=ignore
    )
    # Start below the version release.sh computes for the first release so the
    # test does not depend on the version currently checked out.
    (repo / "kidiff" / "__init__.py").write_text('__version__ = "v0.0.0"\n')
    (repo / "README.md").write_text("title\n")
    git_repo(repo, "config", "user.name", "Test")
    git_repo(repo, "config", "user.email", "test@example.com")
    git_repo(repo, "add", ".")
    git_repo(repo, "commit", "-q", "-m", "Initial")
    git_repo(repo, "remote", "add", "origin", str(bare))
    git_repo(repo, "push", "-q", "-u", "origin", "master")
    if badges:
        entries = ""
        for name, badge in badges.items():
            blob = git_repo(
                repo, "hash-object", "-w", "--stdin",
                input=json.dumps(badge) + "\n",
            ).strip()
            entries += "100644 blob {}\t{}\n".format(blob, name)
        tree = git_repo(repo, "mktree", input=entries).strip()
        commit = git_repo(repo, "commit-tree", tree, "-m", "Badges").strip()
        git_repo(repo, "push", "-q", "origin", "{}:refs/heads/badges".format(commit))
    return repo, bare


def release_test_env(repo, gh_available=True):
    env = release_env()
    if not gh_available:
        # Build a PATH containing the tools release.sh needs but no gh.
        fake_bin = repo.parent / "no-gh-bin"
        fake_bin.mkdir(exist_ok=True)
        for name in (
            "bash",
            "git",
            "python3",
            "mktemp",
            "rm",
            "mkdir",
            "cp",
            "grep",
            "basename",
            "dirname",
            "cat",
            "mv",
        ):
            target = sys.executable if name == "python3" else shutil.which(name)
            assert target, name
            link = fake_bin / name
            if not link.exists():
                link.symlink_to(target)
        env["PATH"] = str(fake_bin)
        return env

    fake_bin = repo.parent / "fake-bin"
    fake_bin.mkdir(exist_ok=True)
    gh_calls = repo.parent / "gh-calls.log"
    gh = fake_bin / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        "if [ \"$1\" = \"run\" ]; then\n"
        "  echo 'gh unavailable' >&2\n"
        "  exit 1\n"
        "fi\n"
        "if [ \"$1\" = \"release\" ] && [ \"$2\" = \"create\" ]; then\n"
        "  : > \"$GH_CALL_LOG\"\n"
        "  for arg in \"$@\"; do printf '%s\\n' \"$arg\" >> \"$GH_CALL_LOG\"; done\n"
        "  if [ -n \"${GH_RELEASE_FAIL:-}\" ]; then\n"
        "    echo 'gh release failed' >&2\n"
        "    exit 1\n"
        "  fi\n"
        "  exit 0\n"
        "fi\n"
        "echo \"unexpected gh invocation: $*\" >&2\n"
        "exit 1\n"
    )
    gh.chmod(0o755)
    env["PATH"] = str(fake_bin) + os.pathsep + env.get("PATH", "")
    env["GH_CALL_LOG"] = str(gh_calls)
    return env


def run_release(repo, input_text="y\npatch\nTest notes\n\n"):
    return subprocess.run(
        ["bash", str(repo / "release" / "release.sh")],
        cwd=str(repo), input=input_text,
        env=release_test_env(repo), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True,
    )


# Each release.sh test copies the whole source tree into a scratch git repo
# and drives the full release flow (bump, PCM build, tag, push): --slow only.
@pytest.mark.slow
def test_release_copies_badges_and_writes_version_badge(tmp_path):
    repo, bare = prepare_release_repo(tmp_path, {
        "kicad-7.json": {
            "schemaVersion": 1, "label": "KiCad 7",
            "message": "5/5 passed", "color": "brightgreen",
        },
        "kicad-9.json": {
            "schemaVersion": 1, "label": "KiCad 9",
            "message": "2/3 passed", "color": "red",
        },
        "kicad-9-git.json": {
            "schemaVersion": 1, "label": "KiCad 9 git",
            "message": "1/1 passed", "color": "brightgreen",
        },
    })
    result = run_release(repo)
    assert result.returncode == 0, result.stderr
    changed = git_bare(bare, "diff", "--name-only", "v0.0.1~1", "v0.0.1").split()
    assert sorted(changed) == [
        "RELEASE_NOTES.md",
        "docs/badges/kicad-7.json",
        "docs/badges/kicad-9-git.json",
        "docs/badges/kicad-9.json",
        "docs/badges/release.json",
        "kicad/pcm/repository/packages.json",
        "kicad/pcm/repository/repository.json",
        "kidiff/__init__.py",
    ]
    assert git_bare(bare, "show", "v0.0.1:kidiff/__init__.py") == (
        '__version__ = "v0.0.1"\n'
    )
    commit_message = git_bare(bare, "log", "-1", "--format=%B", "v0.0.1").strip()
    assert commit_message == "Release v0.0.1\n\n- Test notes"
    packages_text = git_bare(bare, "show", "v0.0.1:kicad/pcm/repository/packages.json")
    packages = json.loads(packages_text)
    repository = json.loads(
        git_bare(bare, "show", "v0.0.1:kicad/pcm/repository/repository.json")
    )
    assert repository["schema_version"] == 2
    assert repository["packages"]["url"] == (
        "https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/"
        "kicad/pcm/repository/packages.json"
    )
    assert repository["packages"]["sha256"] == hashlib.sha256(
        packages_text.encode("utf-8")
    ).hexdigest()
    pcm_entry = packages["packages"][0]["versions"][0]
    pcm_zip = repo / "build" / "com.github.hraftery.KiCad-Diff2_v0.0.1.zip"
    assert pcm_zip.is_file()
    assert pcm_entry["version"] == "0.0.1"
    assert pcm_entry["download_url"] == (
        "https://github.com/hraftery/KiCad-Diff/releases/download/"
        "v0.0.1/com.github.hraftery.KiCad-Diff2_v0.0.1.zip"
    )
    assert pcm_entry["download_sha256"] == hashlib.sha256(
        pcm_zip.read_bytes()
    ).hexdigest()
    assert pcm_entry["download_size"] == pcm_zip.stat().st_size
    with zipfile.ZipFile(str(pcm_zip)) as archive:
        assert pcm_entry["install_size"] == sum(
            info.file_size for info in archive.infolist()
        )
    assert not (
        repo / "kicad" / "pcm" / "repository" / "com.github.hraftery.KiCad-Diff2"
    ).exists()
    gh_calls = (repo.parent / "gh-calls.log").read_text().splitlines()
    assert gh_calls[:4] == [
        "release",
        "create",
        "v0.0.1",
        str(pcm_zip),
    ]
    assert "--title" in gh_calls
    assert "--notes-file" in gh_calls
    assert gh_calls[-1] == "--verify-tag"
    released = json.loads(git_bare(bare, "show", "v0.0.1:docs/badges/kicad-9.json"))
    assert released == {
        "schemaVersion": 1,
        "label": "KiCad 9",
        "message": "2/3 passed",
        "color": "red",
    }
    older = json.loads(git_bare(bare, "show", "v0.0.1:docs/badges/kicad-7.json"))
    assert older["message"] == "5/5 passed"
    scm_badge = json.loads(
        git_bare(bare, "show", "v0.0.1:docs/badges/kicad-9-git.json")
    )
    assert scm_badge == {
        "schemaVersion": 1,
        "label": "KiCad 9 git",
        "message": "1/1 passed",
        "color": "brightgreen",
    }
    release_badge = json.loads(
        git_bare(bare, "show", "v0.0.1:docs/badges/release.json")
    )
    assert release_badge == {
        "schemaVersion": 1,
        "label": "release",
        "message": "v0.0.1",
        "color": "blue",
    }
    raw = json.loads(git_bare(bare, "show", "badges:kicad-9.json"))
    assert raw["message"] == "2/3 passed"


@pytest.mark.slow
def test_release_checks_workflow_before_release_notes(tmp_path):
    repo, bare = prepare_release_repo(tmp_path, {})
    result = run_release(repo, input_text="n\n")
    assert result.returncode == 1
    assert "Aborted." in result.stderr
    assert "Version bump" not in result.stdout
    assert "Release note dot points" not in result.stdout
    assert not (repo / "RELEASE_NOTES.md").exists()
    assert git_bare(bare, "tag").split() == []


@pytest.mark.slow
def test_release_without_badges_branch_still_releases(tmp_path):
    repo, bare = prepare_release_repo(tmp_path, {})
    result = run_release(repo)
    assert result.returncode == 0, result.stderr
    assert "docs/badges will not be updated" in result.stderr
    changed = git_bare(bare, "diff", "--name-only", "v0.0.1~1", "v0.0.1").split()
    assert changed == [
        "RELEASE_NOTES.md",
        "kicad/pcm/repository/packages.json",
        "kicad/pcm/repository/repository.json",
        "kidiff/__init__.py",
    ]


@pytest.mark.slow
def test_release_fails_if_github_release_cannot_be_created(tmp_path):
    repo, bare = prepare_release_repo(tmp_path, {})
    env = release_test_env(repo)
    env["GH_RELEASE_FAIL"] = "1"
    result = subprocess.run(
        ["bash", str(repo / "release" / "release.sh")],
        cwd=str(repo),
        input="y\npatch\nTest notes\n\n",
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert result.returncode != 0
    assert "gh release failed" in result.stderr
    # The tag was pushed before the release asset upload failed.
    assert git_bare(bare, "tag").split() == ["v0.0.1"]


@pytest.mark.slow
def test_release_without_gh_prompts_and_prints_manual_commands(tmp_path):
    repo, bare = prepare_release_repo(tmp_path, {})
    env = release_test_env(repo, gh_available=False)
    result = subprocess.run(
        ["bash", str(repo / "release" / "release.sh")],
        cwd=str(repo),
        input="y\npatch\nTest notes\n\n",
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "gh is not available" in result.stderr
    assert "Continue release anyway?" in result.stderr
    assert "Published GitHub release" not in result.stdout
    assert "gh run list" in result.stdout
    assert "gh release create" in result.stdout
    pcm_zip = repo / "build" / "com.github.hraftery.KiCad-Diff2_v0.0.1.zip"
    assert str(pcm_zip) in result.stdout
    manual_notes = repo / "build" / "release-notes-v0.0.1.md"
    assert manual_notes.is_file()
    assert manual_notes.read_text() == "- Test notes\n"
    assert str(manual_notes) in result.stdout
    assert git_bare(bare, "tag").split() == ["v0.0.1"]
    changed = git_bare(bare, "diff", "--name-only", "v0.0.1~1", "v0.0.1").split()
    assert changed == [
        "RELEASE_NOTES.md",
        "kicad/pcm/repository/packages.json",
        "kicad/pcm/repository/repository.json",
        "kidiff/__init__.py",
    ]


@pytest.mark.slow
def test_release_without_gh_can_abort(tmp_path):
    repo, bare = prepare_release_repo(tmp_path, {})
    env = release_test_env(repo, gh_available=False)
    result = subprocess.run(
        ["bash", str(repo / "release" / "release.sh")],
        cwd=str(repo),
        input="n\n",
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert result.returncode == 1
    assert "Aborted." in result.stderr
    assert "Continue release anyway?" in (result.stdout + result.stderr)
    assert "Version bump" not in result.stdout
    assert "Release note dot points" not in result.stdout
    assert not (repo / "RELEASE_NOTES.md").exists()
    assert git_bare(bare, "tag").split() == []
