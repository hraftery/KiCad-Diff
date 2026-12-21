import importlib.util
import json
import os
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO_ROOT, "release", "ci", "run_release_tests.py")
PUBLISH = os.path.join(REPO_ROOT, "release", "ci", "publish_badge.sh")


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
        "message": "12 passed",
        "color": "brightgreen",
    }
    failed = module.badge_document({
        "kicad_major": 9,
        "status": "failed",
        "totals": {"passed": 10, "failed": 2},
    })
    assert failed["message"] == "2 failed, 10 passed"
    assert failed["color"] == "red"
    errored = module.badge_document(
        {"kicad_major": None, "status": "error", "totals": {}}
    )
    assert errored == {
        "schemaVersion": 1,
        "label": "release check",
        "message": "error",
        "color": "lightgrey",
    }


def test_reports_written_when_run_errors(tmp_path):
    summary_path = tmp_path / "out" / "summary.json"
    badge_path = tmp_path / "out" / "badge.json"
    result = subprocess.run(
        [
            sys.executable, SCRIPT,
            "--fixtures", str(tmp_path),
            "--kicad-major", "9",
            "--json-out", str(summary_path),
            "--badge-out", str(badge_path),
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
    assert summary["results"] == []
    assert summary["totals"] == {"passed": 0, "failed": 0}
    assert "kicad-cli" in summary["error"]

    badge = json.loads(badge_path.read_text())
    assert badge["schemaVersion"] == 1
    assert badge["label"] == "KiCad 9"
    assert badge["message"] == "error"
    assert badge["color"] == "lightgrey"


def run_publish(badge_path, bare, major="9"):
    env = dict(
        os.environ,
        BADGE_FILE=str(badge_path),
        KICAD_MAJOR=major,
        BADGE_REMOTE=str(bare),
    )
    env.pop("GITHUB_REPOSITORY", None)
    return subprocess.run(
        ["bash", PUBLISH], env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )


def git_bare(bare, *args):
    return subprocess.run(
        ["git", "--git-dir", str(bare)] + list(args),
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    ).stdout


def test_publish_badge_creates_and_updates_branch(tmp_path):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    badge = tmp_path / "badge.json"
    badge.write_text(
        '{"schemaVersion": 1, "label": "KiCad 9", "message": "2 passed", '
        '"color": "brightgreen"}\n'
    )
    first = run_publish(badge, bare)
    assert first.returncode == 0, first.stderr
    assert git_bare(bare, "ls-tree", "-r", "--name-only", "badges").split() == [
        "kicad-9.json"
    ]
    stored = json.loads(git_bare(bare, "show", "badges:kicad-9.json"))
    assert stored["message"] == "2 passed"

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
        '{"schemaVersion": 1, "label": "KiCad 7", "message": "5 passed", '
        '"color": "brightgreen"}\n'
    )
    added = run_publish(other, bare, major="7")
    assert added.returncode == 0, added.stderr
    assert sorted(
        git_bare(bare, "ls-tree", "-r", "--name-only", "badges").split()
    ) == ["kicad-7.json", "kicad-9.json"]
