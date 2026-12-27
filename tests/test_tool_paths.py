"""Unit tests for shared KiCad tool discovery, settings and launch env.

These run without wxPython or pcbnew so they stay in the fast suite.
"""

import os
import shutil
import stat
import subprocess
import sys
import time

import settings
import tool_paths
import system_helpers as helpers


def test_test_helpers_share_the_production_discovery(monkeypatch):
    """The test oracle and production code must resolve KiCad the same way."""

    monkeypatch.setattr(tool_paths, "_captured_shell_path", lambda env=None: ())
    assert helpers.find_kicad_cli is tool_paths.find_kicad_cli
    assert helpers.find_kicad_python is tool_paths.find_kicad_python
    assert helpers.build_kidiff_env(kicad_cli="/x/bin/kicad-cli")["PATH"].split(
        os.pathsep
    )[0] == "/x/bin"


def test_find_kicad_cli_uses_path_first(tmp_path, monkeypatch):
    binary_name = "kicad-cli.exe" if os.name == "nt" else "kicad-cli"
    fake_cli = tmp_path / binary_name
    fake_cli.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    if os.name != "nt":
        fake_cli.chmod(fake_cli.stat().st_mode | stat.S_IXUSR)

    monkeypatch.setenv("PATH", str(tmp_path))

    assert tool_paths.find_kicad_cli() == str(fake_cli)


def test_settings_uses_tool_paths_and_bundled_plot_script():
    assert settings.sch_plot_prog == tool_paths.find_kicad_cli()

    plot_script = os.path.join(
        os.path.dirname(os.path.realpath(settings.__file__)), "plot_kicad_pcb.py"
    )
    assert settings.pcb_plot_cmd == [sys.executable, plot_script]
    assert os.path.isfile(settings.pcb_plot_cmd[1])
    assert not hasattr(settings, "pcb_plot_prog")


def test_build_kidiff_env_prepends_kicad_bin_and_preserves_environment(monkeypatch):
    monkeypatch.setattr(tool_paths, "_captured_shell_path", lambda env=None: ())
    original = {
        "PATH": "/usr/bin:/bin",
        "KIPRJMOD": "/work/project",
        "KICAD9_3DMODEL_DIR": "/models",
    }

    child = tool_paths.build_kidiff_env(
        kicad_cli="/opt/kicad/bin/kicad-cli",
        helper_dir="/plugin/helpers",
        env=original,
    )

    assert child["PATH"] == os.pathsep.join(
        ["/opt/kicad/bin", "/plugin/helpers", "/usr/bin:/bin"]
    )
    assert child["KIPRJMOD"] == "/work/project"
    assert child["KICAD9_3DMODEL_DIR"] == "/models"
    # The caller's environment mapping is not mutated.
    assert original["PATH"] == "/usr/bin:/bin"


def test_build_kidiff_env_without_kicad_keeps_existing_path(monkeypatch):
    monkeypatch.setattr(tool_paths, "find_kicad_cli", lambda: None)
    monkeypatch.setattr(tool_paths, "_captured_shell_path", lambda env=None: ())

    child = tool_paths.build_kidiff_env(env={"PATH": "/usr/bin", "KIPRJMOD": "/p"})

    assert child == {"PATH": "/usr/bin", "KIPRJMOD": "/p"}


def test_build_kidiff_env_sets_path_when_missing(monkeypatch):
    monkeypatch.setattr(tool_paths, "_captured_shell_path", lambda env=None: ())
    child = tool_paths.build_kidiff_env(
        kicad_cli="/opt/kicad/bin/kicad-cli", env={}
    )

    assert child["PATH"] == "/opt/kicad/bin"


def test_build_kidiff_env_strips_macos_pyvenv_launcher(monkeypatch):
    monkeypatch.setattr(tool_paths, "_captured_shell_path", lambda env=None: ())
    child = tool_paths.build_kidiff_env(
        kicad_cli="/opt/kicad/bin/kicad-cli",
        env={
            "PATH": "/usr/bin",
            "__PYVENV_LAUNCHER__": "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad",
        },
    )

    assert "__PYVENV_LAUNCHER__" not in child
    assert child["PATH"].split(os.pathsep)[0] == "/opt/kicad/bin"


def _make_fake_tool_dir(tmp_path):
    tool_dir = tmp_path / "homebrew-bin"
    tool_dir.mkdir()
    tool = tool_dir / ("svn.exe" if os.name == "nt" else "svn")
    tool.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    if os.name != "nt":
        tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
    return tool_dir, tool


def test_build_kidiff_env_adds_captured_shell_path_for_gui_launches(
    tmp_path, monkeypatch
):
    tool_dir, tool = _make_fake_tool_dir(tmp_path)
    monkeypatch.setattr(
        tool_paths, "_captured_shell_path", lambda env=None: (str(tool_dir),)
    )

    child = tool_paths.build_kidiff_env(
        kicad_cli="/opt/kicad/bin/kicad-cli",
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
    )

    entries = child["PATH"].split(os.pathsep)
    assert entries == [
        "/opt/kicad/bin",
        str(tool_dir),
        "/usr/bin",
        "/bin",
    ]
    assert shutil.which("svn", path=child["PATH"]) == str(tool)


def test_build_kidiff_env_does_not_duplicate_captured_shell_path(
    tmp_path, monkeypatch
):
    tool_dir, _tool = _make_fake_tool_dir(tmp_path)
    monkeypatch.setattr(
        tool_paths, "_captured_shell_path", lambda env=None: (str(tool_dir),)
    )
    existing_path = os.pathsep.join(["/usr/bin", str(tool_dir), "/bin"])

    child = tool_paths.build_kidiff_env(
        kicad_cli="/opt/kicad/bin/kicad-cli",
        env={"PATH": existing_path},
    )

    assert child["PATH"].split(os.pathsep) == [
        "/opt/kicad/bin",
        "/usr/bin",
        str(tool_dir),
        "/bin",
    ]


def _write_fake_shell(tmp_path, body):
    shell = tmp_path / "fake-shell"
    shell.write_text(body, encoding="utf-8")
    shell.chmod(shell.stat().st_mode | stat.S_IXUSR)
    return shell


def test_capture_shell_path_reads_path_from_user_shell(tmp_path):
    shell = _write_fake_shell(
        tmp_path,
        "#!/bin/sh\n"
        "echo 'profile noise'\n"
        "echo 'profile warning' >&2\n"
        "PATH=\"$KIDIFF_TEST_PATH\"\n"
        "export PATH\n"
        "/bin/sh -c \"$2\"\n"
        "echo 'trailing noise'\n",
    )

    captured = tool_paths.capture_shell_path(
        env={
            "SHELL": str(shell),
            "HOME": str(tmp_path),
            "KIDIFF_TEST_PATH": "/opt/homebrew/bin:/tmp/tool bin/bin:/usr/bin",
        },
        timeout=3.0,
    )

    assert captured == "/opt/homebrew/bin:/tmp/tool bin/bin:/usr/bin"


def test_capture_shell_path_times_out_and_kills_probe(tmp_path):
    shell = _write_fake_shell(tmp_path, "#!/bin/sh\nsleep 10\n")
    started = time.monotonic()

    captured = tool_paths.capture_shell_path(
        env={"SHELL": str(shell)}, timeout=0.1
    )

    assert captured is None
    assert time.monotonic() - started < 2.0


def test_capture_shell_path_rejects_shell_without_markers(tmp_path):
    shell = _write_fake_shell(tmp_path, "#!/bin/sh\necho 'no markers here'\n")

    assert (
        tool_paths.capture_shell_path(env={"SHELL": str(shell)}, timeout=2.0)
        is None
    )


def test_captured_shell_path_caches_result_per_session(tmp_path, monkeypatch):
    shell = _write_fake_shell(tmp_path, "#!/bin/sh\nexit 0\n")
    calls = []

    def fake_capture(env=None):
        calls.append(env.get("SHELL"))
        return "/opt/homebrew/bin:/usr/bin"

    monkeypatch.setattr(tool_paths, "_shell_path_cache", {})
    monkeypatch.setattr(tool_paths, "capture_shell_path", fake_capture)
    env = {
        "SHELL": str(shell),
        "HOME": str(tmp_path),
        "USER": "tester",
    }

    first = tool_paths._captured_shell_path(env)
    second = tool_paths._captured_shell_path(env)

    assert first == ("/opt/homebrew/bin", "/usr/bin")
    assert second == first
    assert calls == [str(shell)]


def test_user_shell_prefers_env_shell_and_fish_probe_command(tmp_path):
    shell = _write_fake_shell(tmp_path, "#!/bin/sh\nexit 0\n")

    assert tool_paths._user_shell({"SHELL": str(shell)}) == str(shell)
    assert tool_paths._shell_probe_argv("/bin/zsh") == [
        "/bin/zsh",
        "-ilc",
        "printf '%s\\n' '__KIDIFF_SHELL_PATH_BEGIN__' \"$PATH\" "
        "'__KIDIFF_SHELL_PATH_END__'",
    ]
    fish_argv = tool_paths._shell_probe_argv("/usr/local/bin/fish")
    assert fish_argv[:4] == ["/usr/local/bin/fish", "-l", "-i", "-c"]
    assert "string join : $PATH" in fish_argv[-1]


def _mock_runtime_prefix(tmp_path):
    prefix = tmp_path / "python_runtime"
    python_dir = prefix / "bin"
    python_dir.mkdir(parents=True)
    python_exe = python_dir / ("python.exe" if os.name == "nt" else "python3")
    python_exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    if os.name != "nt":
        python_exe.chmod(python_exe.stat().st_mode | stat.S_IXUSR)
    return prefix, python_exe


def _mock_embedded_runtime(monkeypatch, executable, prefix, base_executable=None):
    monkeypatch.setattr(sys, "executable", str(executable))
    for attr in ("exec_prefix", "prefix", "base_exec_prefix", "base_prefix"):
        monkeypatch.setattr(sys, attr, str(prefix))
    monkeypatch.setattr(
        sys,
        "_base_executable",
        str(base_executable if base_executable is not None else executable),
        raising=False,
    )


def test_resolve_python_executable_keeps_python_and_absolute_custom_path():
    assert (
        tool_paths.resolve_python_executable("/opt/kicad/bin/python3")
        == "/opt/kicad/bin/python3"
    )
    assert tool_paths.is_python_executable("/opt/kicad/python3.9")
    assert tool_paths.is_python_executable("C:/KiCad/bin/python.exe")
    assert not tool_paths.is_python_executable("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad")


def test_resolve_python_executable_handles_kicad_host_executable(tmp_path, monkeypatch):
    prefix, expected = _mock_runtime_prefix(tmp_path)
    fake_kicad = tmp_path / "KiCad.app" / "Contents" / "MacOS" / "kicad"
    fake_kicad.parent.mkdir(parents=True)
    fake_kicad.write_text("", encoding="utf-8")

    _mock_embedded_runtime(monkeypatch, fake_kicad, prefix)

    assert tool_paths.resolve_python_executable() == str(expected)
    # An explicitly supplied KiCad executable (e.g. from plugin sys.executable)
    # is resolved the same way rather than passed to Popen.
    assert tool_paths.resolve_python_executable(str(fake_kicad)) == str(expected)


def test_resolve_python_executable_falls_back_to_find_kicad_python(
    tmp_path, monkeypatch
):
    empty_prefix = tmp_path / "empty_runtime"
    empty_prefix.mkdir()
    fake_kicad = tmp_path / "kicad"
    fake_kicad.write_text("", encoding="utf-8")

    _mock_embedded_runtime(monkeypatch, fake_kicad, empty_prefix)
    monkeypatch.setattr(tool_paths, "find_kicad_python", lambda: "/found/python3")

    assert tool_paths.resolve_python_executable() == "/found/python3"


def test_bin_wrapper_finds_windows_kicad_python(tmp_path):
    fake_bin = tmp_path / "fakebin"
    fake_bin.mkdir()
    fake_uname = fake_bin / "uname"
    fake_uname.write_text("#!/bin/sh\necho MINGW64_NT-10.0\n", encoding="utf-8")
    fake_uname.chmod(0o755)

    def make_python(install_root, version):
        python_exe = install_root / version / "bin" / "python.exe"
        python_exe.parent.mkdir(parents=True)
        python_exe.write_text('#!/bin/sh\necho "$0"\n', encoding="utf-8")
        python_exe.chmod(0o755)
        return python_exe

    program_files = tmp_path / "Program Files"
    program_files_x86 = tmp_path / "Program Files (x86)"
    make_python(program_files / "KiCad", "9.0")
    expected = make_python(program_files / "KiCad", "10.0")

    env = {
        "PATH": os.pathsep.join([str(fake_bin), "/usr/bin", "/bin"]),
        "HOME": str(tmp_path),
        "ProgramFiles": str(program_files),
        "ProgramFiles(x86)": str(program_files_x86),
        "LOCALAPPDATA": str(tmp_path / "LocalAppData"),
    }
    wrapper = os.path.join(helpers.REPO_ROOT, "bin", "kidiff")

    result = subprocess.run(
        [wrapper, "--version"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == str(expected)

    expected_x86 = make_python(program_files_x86 / "KiCad", "8.0")
    env["ProgramFiles"] = str(tmp_path / "Missing Program Files")
    result = subprocess.run(
        [wrapper, "--version"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == str(expected_x86)


def test_custom_kicad_path_selects_bundled_python_on_macos(tmp_path, monkeypatch):
    app = tmp_path / "Custom.app"
    framework_python = (
        app
        / "Contents"
        / "Frameworks"
        / "Python.framework"
        / "Versions"
        / "Current"
        / "bin"
        / "python3"
    )
    framework_python.parent.mkdir(parents=True)
    framework_python.write_text("#!/bin/sh\n", encoding="utf-8")

    monkeypatch.setattr(tool_paths.sys, "platform", "darwin")
    monkeypatch.setenv("KICAD_CUSTOM_PATH", str(app))

    assert tool_paths.find_kicad_python() == str(framework_python)


def test_custom_kicad_path_is_ignored_off_macos(tmp_path, monkeypatch):
    app = tmp_path / "Custom.app"
    framework_python = (
        app
        / "Contents"
        / "Frameworks"
        / "Python.framework"
        / "Versions"
        / "Current"
        / "bin"
        / "python3"
    )
    framework_python.parent.mkdir(parents=True)
    framework_python.write_text("#!/bin/sh\n", encoding="utf-8")

    monkeypatch.setattr(tool_paths.sys, "platform", "linux")
    monkeypatch.setenv("KICAD_CUSTOM_PATH", str(app))
    monkeypatch.setattr(tool_paths, "_system_python_has_pcbnew", lambda: False)
    monkeypatch.setattr(tool_paths, "_windows_kicad_install_dirs", lambda: ())

    assert tool_paths.find_kicad_python() is None
