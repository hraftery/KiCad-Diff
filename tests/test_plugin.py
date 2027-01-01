"""Tests for the KiCad editor plugin context adapter and launcher delegation."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap

import pytest

import system_helpers as helpers


REPO_ROOT = Path(__file__).resolve().parents[1]
CONTEXT_MODULE = REPO_ROOT / "kicad" / "plugin" / "kicad_context.py"
BUILD_SCRIPT = REPO_ROOT / "kicad" / "pcm" / "build_pcm.py"


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


context = _load_module("kidiff_kicad_context", CONTEXT_MODULE)
builder = _load_module("kidiff_pcm_build_for_plugin", BUILD_SCRIPT)


@pytest.fixture
def staged_plugin(tmp_path):
    staging = builder.stage_package(
        repo_root=REPO_ROOT, staging_dir=tmp_path / "pcm"
    )["staging_dir"]
    plugin_root = tmp_path / "plugin_root"
    destination = plugin_root / "kidiff_test_plugin"
    shutil.copytree(str(Path(staging) / "plugins"), str(destination))
    return plugin_root, destination


def _run_plugin_script(tmp_path, script, *args, extra_env=None):
    script_path = tmp_path / "check_plugin.py"
    script_path.write_text(textwrap.dedent(script), encoding="utf-8")
    env = os.environ.copy()
    env.pop("KIPRJMOD", None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, str(script_path)] + [str(arg) for arg in args],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
    )


def test_editor_context_prefers_project_target_over_board_path(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    board = project / "demo.kicad_pcb"
    board.write_text("(kicad_pcb)", encoding="utf-8")

    resolved = context.build_editor_context(
        project_dir=str(project),
        board_path="demo.kicad_pcb",
        board_modified=False,
    )

    assert resolved.project_dir == str(project)
    assert resolved.board_path == str(board)
    assert resolved.board_saved is True
    assert resolved.board_modified is False
    assert resolved.unsaved_changes is False
    assert resolved.unsaved_warning is None
    # Passing the bare .kicad_pcb would narrow kidiff to board-only scope.
    assert resolved.target == str(project)

    project_file = project / "demo.kicad_pro"
    project_file.write_text("{}", encoding="utf-8")
    with_project_file = context.build_editor_context(
        project_dir=str(project),
        board_path=str(board),
        board_modified=False,
    )
    assert with_project_file.target == str(project_file)


def test_editor_context_falls_back_to_project_or_picker(tmp_path):
    project = tmp_path / "project"
    project.mkdir()

    project_only = context.build_editor_context(
        project_dir=str(project), board_path="", board_modified=True
    )
    assert project_only.project_dir == str(project)
    assert project_only.board_saved is False
    assert project_only.board_modified is False
    assert project_only.target == str(project)

    picker = context.build_editor_context(
        project_dir=None, board_path=None, board_modified=False
    )
    assert picker.target is None

    invalid_project = context.build_editor_context(
        project_dir=str(tmp_path / "does-not-exist"), board_path="", board_modified=False
    )
    assert invalid_project.project_dir is None
    assert invalid_project.target is None

    relative_without_project = context.build_editor_context(
        project_dir=str(tmp_path / "does-not-exist"),
        board_path="relative.kicad_pcb",
        board_modified=False,
    )
    assert relative_without_project.target is None

    board = project / "standalone.kicad_pcb"
    board.write_text("(kicad_pcb)", encoding="utf-8")
    board_only = context.build_editor_context(
        project_dir=str(tmp_path / "does-not-exist"),
        board_path=str(board),
        board_modified=False,
    )
    assert board_only.project_dir == str(project)
    assert board_only.target == str(project)


def test_editor_context_warns_when_saved_board_has_unsaved_edits(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    board = project / "demo.kicad_pcb"
    board.write_text("(kicad_pcb)", encoding="utf-8")

    modified = context.build_editor_context(
        project_dir=str(project),
        board_path=str(board),
        board_modified=True,
    )
    assert modified.board_saved is True
    assert modified.board_modified is True
    assert modified.unsaved_changes is True
    assert "unsaved changes" in modified.unsaved_warning
    assert "on disk" in modified.unsaved_warning

    unsaved_new_board = context.build_editor_context(
        project_dir=str(project),
        board_path="",
        board_modified=True,
    )
    assert unsaved_new_board.board_saved is False
    assert unsaved_new_board.board_modified is False
    assert unsaved_new_board.unsaved_changes is False


def test_collect_editor_context_reads_pcbnew_and_environment(tmp_path):
    project = tmp_path / "project"
    project.mkdir()

    class FakeBoard:
        def GetFileName(self):
            return "demo.kicad_pcb"

        def IsModified(self):
            return True

    class FakePcbnew:
        @staticmethod
        def GetBoard():
            return FakeBoard()

    resolved = context.collect_editor_context(
        FakePcbnew, env={"KIPRJMOD": str(project)}
    )
    assert resolved.target == str(project)
    assert resolved.board_path == str(project / "demo.kicad_pcb")
    assert resolved.unsaved_changes is True

    class NoBoardPcbnew:
        @staticmethod
        def GetBoard():
            return None

    no_board = context.collect_editor_context(
        NoBoardPcbnew, env={"KIPRJMOD": str(project)}
    )
    assert no_board.target == str(project)
    assert no_board.board_saved is False

    class BrokenPcbnew:
        @staticmethod
        def GetBoard():
            raise RuntimeError("no active board")

    broken = context.collect_editor_context(
        BrokenPcbnew, env={"KIPRJMOD": str(project)}
    )
    assert broken.target == str(project)


def test_context_module_imports_without_pcbnew_or_wx():
    code = (
        "import importlib.util, sys; "
        "spec = importlib.util.spec_from_file_location('kc', {!r}); "
        "module = importlib.util.module_from_spec(spec); "
        "spec.loader.exec_module(module); "
        "assert 'pcbnew' not in sys.modules; "
        "assert 'wx' not in sys.modules; "
        "print('ok')"
    ).format(str(CONTEXT_MODULE))
    completed = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
    )
    assert completed.stdout.strip() == "ok"


def test_bundled_script_path_is_relative_to_plugin_module(tmp_path):
    plugin_file = tmp_path / "plugins" / "kidiff_plugin.py"
    assert context.bundled_kidiff_script(str(plugin_file)) == str(
        tmp_path / "plugins" / "kidiff" / "kidiff.py"
    )


def test_plugin_package_registers_and_delegates_to_shared_launcher(
    tmp_path, staged_plugin
):
    plugin_root, _ = staged_plugin
    project = tmp_path / "project"
    project.mkdir()
    (project / "demo.kicad_pcb").write_text("(kicad_pcb)", encoding="utf-8")

    script = """\
        import importlib
        import json
        import os
        import sys
        import types

        pkg_root, pkg_name, project_dir = sys.argv[1:4]
        sys.path.insert(0, pkg_root)

        registered = []

        class FakeActionPlugin:
            def register(self):
                registered.append(self)

        fake_pcbnew = types.ModuleType("pcbnew")
        fake_pcbnew.ActionPlugin = FakeActionPlugin

        class FakeBoard:
            def GetFileName(self):
                return "demo.kicad_pcb"

            def IsModified(self):
                return False

        fake_pcbnew.GetBoard = lambda: FakeBoard()
        sys.modules["pcbnew"] = fake_pcbnew

        package = importlib.import_module(pkg_name)
        assert len(registered) == 1
        assert "wx" not in sys.modules, "plugin imported wx at module load time"

        launcher = importlib.import_module(pkg_name + ".kidiff.launcher")
        calls = []

        class Result:
            pid = 4321
            log_file = os.path.join(project_dir, ".kidiff", "kidiff.log")
            state_file = os.path.join(project_dir, ".kidiff", "launcher.json")

        def fake_launch(**kwargs):
            calls.append(kwargs)
            return Result()

        launcher.launch = fake_launch

        # Simulate the KiCad runtime the prerequisite check expects: inside
        # KiCad, wx is importable and kicad-cli is bundled.  Faking wx only
        # now keeps the module-load assertion above meaningful.
        sys.modules["wx"] = types.ModuleType("wx")
        launcher.tool_paths.find_kicad_cli = lambda: "kicad-cli"

        result = registered[0].Run()

        assert len(calls) == 1
        call = calls[0]
        assert call["target"] == project_dir
        assert call["python_executable"] == sys.executable
        assert call["kidiff_script"] == os.path.join(
            pkg_root, pkg_name, "kidiff", "kidiff.py"
        )
        assert os.path.isfile(call["kidiff_script"])
        assert call["register_exit_cleanup"] is True
        assert call["watch_parent"] is True
        assert call["startup_timeout"] > 0
        assert call["extra_args"][0] == "--shutdown-when-idle"
        assert float(call["extra_args"][1]) > 0
        assert "-a" not in call["extra_args"]
        assert "-b" not in call["extra_args"]
        assert result.pid == 4321
        print(json.dumps({"target": call["target"], "pid": result.pid}))
    """

    completed = _run_plugin_script(
        tmp_path,
        script,
        plugin_root,
        "kidiff_test_plugin",
        project,
        extra_env={"KIPRJMOD": str(project)},
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout.strip().splitlines()[-1]) == {
        "target": str(project),
        "pid": 4321,
    }


def test_staged_plugin_resolves_python_when_kicad_exposes_host_executable(
    tmp_path, staged_plugin
):
    plugin_root, _ = staged_plugin
    project = tmp_path / "project"
    project.mkdir()

    script = """\
        import importlib
        import os
        import sys

        pkg_root, pkg_name, work_dir = sys.argv[1:4]
        prefix = os.path.join(work_dir, "runtime")
        bindir = os.path.join(prefix, "bin")
        os.makedirs(bindir)
        python_exe = os.path.join(
            bindir, "python.exe" if os.name == "nt" else "python3"
        )
        with open(python_exe, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\\nexit 0\\n")
        if os.name != "nt":
            os.chmod(python_exe, 0o755)

        fake_kicad = os.path.join(
            work_dir, "KiCad.app", "Contents", "MacOS", "kicad"
        )
        os.makedirs(os.path.dirname(fake_kicad))
        with open(fake_kicad, "w", encoding="utf-8") as handle:
            handle.write("")

        # Inside KiCad's embedded Python runtime, sys.executable is the GUI
        # executable, not Python. The launcher must derive the runtime Python
        # or KiCad gets invoked with kidiff.py and reports it as a bad project.
        sys.executable = fake_kicad
        for attr in ("exec_prefix", "prefix", "base_exec_prefix", "base_prefix"):
            setattr(sys, attr, prefix)
        sys._base_executable = fake_kicad

        sys.path.insert(0, pkg_root)
        import types

        class FakeActionPlugin:
            def register(self):
                pass

        fake_pcbnew = types.ModuleType("pcbnew")
        fake_pcbnew.ActionPlugin = FakeActionPlugin
        sys.modules["pcbnew"] = fake_pcbnew
        importlib.import_module(pkg_name)

        launcher = importlib.import_module(pkg_name + ".kidiff.launcher")
        command = launcher.build_command(
            target=work_dir,
            python_executable=sys.executable,
        )
        assert command[0] == python_exe, command
        assert command[1] == os.path.join(
            pkg_root, pkg_name, "kidiff", "kidiff.py"
        ), command
        assert command[-1] == work_dir, command
        print("ok")
    """

    completed = _run_plugin_script(
        tmp_path, script, plugin_root, "kidiff_test_plugin", project
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip().splitlines()[-1] == "ok"


def test_plugin_warns_on_unsaved_board_and_honours_cancel_or_continue(
    tmp_path, staged_plugin
):
    plugin_root, _ = staged_plugin
    project = tmp_path / "project"
    project.mkdir()
    (project / "demo.kicad_pcb").write_text("(kicad_pcb)", encoding="utf-8")

    script = """\
        import importlib
        import os
        import sys
        import types

        pkg_root, pkg_name, project_dir = sys.argv[1:4]
        sys.path.insert(0, pkg_root)

        registered = []

        class FakeActionPlugin:
            def register(self):
                registered.append(self)

        fake_pcbnew = types.ModuleType("pcbnew")
        fake_pcbnew.ActionPlugin = FakeActionPlugin

        class FakeBoard:
            def GetFileName(self):
                return os.path.join(project_dir, "demo.kicad_pcb")

            def IsModified(self):
                return True

        fake_pcbnew.GetBoard = lambda: FakeBoard()
        sys.modules["pcbnew"] = fake_pcbnew

        package = importlib.import_module(pkg_name)
        launcher = importlib.import_module(pkg_name + ".kidiff.launcher")
        calls = []

        class Result:
            pid = 99
            log_file = None
            state_file = "/tmp/launcher.json"

        launcher.launch = lambda **kwargs: calls.append(kwargs) or Result()
        # Satisfy the prerequisite check without a host KiCad install.
        launcher.tool_paths.find_kicad_cli = lambda: "kicad-cli"

        fake_wx = types.ModuleType("wx")
        fake_wx.OK = 1
        fake_wx.CANCEL = 2
        fake_wx.ICON_WARNING = 4
        fake_wx.ICON_ERROR = 8
        events = []
        decision = {"value": fake_wx.CANCEL}

        def message_box(message, title, style):
            events.append({
                "message": message,
                "title": title,
                "style": style,
            })
            return decision["value"]

        fake_wx.MessageBox = message_box
        sys.modules["wx"] = fake_wx

        assert registered[0].Run() is None
        assert calls == []
        assert len(events) == 1
        assert "unsaved changes" in events[0]["message"]
        assert "on disk" in events[0]["message"]

        decision["value"] = fake_wx.OK
        result = registered[0].Run()
        assert result.pid == 99
        assert len(calls) == 1
        assert calls[0]["target"] == project_dir
        assert len(events) == 2
        print("ok")
    """

    completed = _run_plugin_script(
        tmp_path,
        script,
        plugin_root,
        "kidiff_test_plugin",
        project,
        extra_env={"KIPRJMOD": str(project)},
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip().splitlines()[-1] == "ok"


def test_plugin_reports_port_conflict_and_launch_errors(tmp_path, staged_plugin):
    plugin_root, _ = staged_plugin
    project = tmp_path / "project"
    project.mkdir()
    (project / "demo.kicad_pcb").write_text("(kicad_pcb)", encoding="utf-8")

    script = """\
        import importlib
        import sys
        import types

        pkg_root, pkg_name, project_dir = sys.argv[1:4]
        sys.path.insert(0, pkg_root)

        registered = []

        class FakeActionPlugin:
            def register(self):
                registered.append(self)

        fake_pcbnew = types.ModuleType("pcbnew")
        fake_pcbnew.ActionPlugin = FakeActionPlugin
        fake_pcbnew.GetBoard = lambda: None
        sys.modules["pcbnew"] = fake_pcbnew

        package = importlib.import_module(pkg_name)
        launcher = importlib.import_module(pkg_name + ".kidiff.launcher")
        # Satisfy the prerequisite check without a host KiCad install.
        launcher.tool_paths.find_kicad_cli = lambda: "kicad-cli"

        fake_wx = types.ModuleType("wx")
        fake_wx.OK = 1
        fake_wx.CANCEL = 2
        fake_wx.ICON_WARNING = 4
        fake_wx.ICON_ERROR = 8
        dialogs = []

        def message_box(message, title, style):
            dialogs.append((message, title))
            return fake_wx.OK

        fake_wx.MessageBox = message_box
        sys.modules["wx"] = fake_wx

        def raise_port_conflict(**kwargs):
            raise launcher.PortInUseError(9092)

        launcher.launch = raise_port_conflict
        assert registered[0].Run() is None
        assert len(dialogs) == 1
        assert "9092" in dialogs[0][0]
        assert "Port" in dialogs[0][1]

        def raise_launch_error(**kwargs):
            raise launcher.LauncherError("cannot start child")

        launcher.launch = raise_launch_error
        assert registered[0].Run() is None
        assert len(dialogs) == 2
        assert "cannot start child" in dialogs[1][0]

        launcher.tool_paths.find_kicad_cli = lambda: None
        assert registered[0].Run() is None
        assert len(dialogs) == 3
        assert "kicad-cli" in dialogs[2][0]
        print("ok")
    """

    completed = _run_plugin_script(
        tmp_path,
        script,
        plugin_root,
        "kidiff_test_plugin",
        project,
        extra_env={"KIPRJMOD": str(project)},
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "ok"


@pytest.mark.slow
@pytest.mark.skipif(
    helpers.find_kicad_python() is None,
    reason="KiCad's bundled Python is not available",
)
def test_plugin_registers_with_kicad_bundled_python(tmp_path):
    kicad_python = helpers.find_kicad_python()
    staging = builder.stage_package(
        repo_root=REPO_ROOT, staging_dir=tmp_path / "pcm"
    )["staging_dir"]
    plugin_root = tmp_path / "plugin_root"
    shutil.copytree(str(Path(staging) / "plugins"), str(plugin_root / "kidiff"))

    script_path = tmp_path / "register_plugin.py"
    script_path.write_text(
        textwrap.dedent(
            """\
            import sys
            sys.path.insert(0, sys.argv[1])
            import kidiff
            from kidiff.kidiff_plugin import KidiffPlugin, pcbnew
            assert issubclass(KidiffPlugin, pcbnew.ActionPlugin)
            plugin = KidiffPlugin()
            plugin.defaults()
            assert plugin.name
            assert plugin.icon_file_name.endswith("kidiff.png")
            print("ok")
            """
        ),
        encoding="utf-8",
    )

    completed = subprocess.run(
        [kicad_python, str(script_path), str(plugin_root)],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "ok"
