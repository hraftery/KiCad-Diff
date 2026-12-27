#!/usr/bin/env python

"""KiCad PCB Editor action plugin for KiCad-Diff.

This module is only the SWIG editor adapter: it reads the active project/board
context, delegates launching and process lifecycle to the bundled shared
launcher, and shows user-facing warnings/errors lazily.  It never invokes a
bare ``kidiff`` command, manages child PIDs or constructs the child
environment.
"""

from __future__ import print_function

import importlib.util
import os
import sys

import pcbnew

# Wait briefly after spawning so immediate failures (missing SCM tool, etc.)
# can be shown in a dialog instead of disappearing into the log file.
_STARTUP_FAILURE_TIMEOUT = 1.5

# Detached plugin launches stop the webserver after the browser page has been
# closed for this long (pages send a heartbeat while open).
_IDLE_SHUTDOWN_SECONDS = 8

try:
    from .kicad_context import (
        EditorContext,
        build_editor_context,
        bundled_kidiff_script,
        collect_editor_context,
        normalize_board_path,
        normalize_project_dir,
    )
except ImportError:  # loaded as a top-level module in source-checkout tests
    from kicad_context import (
        EditorContext,
        build_editor_context,
        bundled_kidiff_script,
        collect_editor_context,
        normalize_board_path,
        normalize_project_dir,
    )


def _load_launcher():
    """Import the shared launcher bundled inside this plugin package."""
    
    if __package__:
        try:
            from .kidiff import launcher as launcher_module
            return launcher_module
        except ImportError:
            # Source checkouts and standalone test imports keep the kidiff
            # package elsewhere on sys.path.
            pass
    try:
        from kidiff import launcher as launcher_module
        return launcher_module
    except ImportError:
        import launcher as launcher_module
        return launcher_module


def _show_error(message, title="KiCad Diff"):
    """Show a launch error without importing wx until a failure happens."""
    
    print(message, file=sys.stderr)
    try:
        import wx
    except Exception:
        return
    try:
        wx.MessageBox(message, title, wx.OK | wx.ICON_ERROR)
    except Exception:
        pass


def _module_available(name):
    if name in sys.modules:
        return True
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _missing_prerequisites(launcher_module):
    """Return human-readable names of missing required background tools."""
    
    missing = []
    if not _module_available("wx"):
        missing.append("wxPython (wx)")
    
    tool_paths_module = getattr(launcher_module, "tool_paths", None)
    find_kicad_cli = getattr(tool_paths_module, "find_kicad_cli", None)
    if callable(find_kicad_cli):
        try:
            kicad_cli = find_kicad_cli()
        except Exception:
            kicad_cli = None
        if not kicad_cli:
            missing.append("kicad-cli (bundled with KiCad 7 or newer)")
    return missing


def _confirm_unsaved_changes(context):
    """Warn that the diff uses the on-disk board, with an option to cancel."""
    
    warning = context.unsaved_warning
    if not warning:
        return True
    
    print(warning, file=sys.stderr)
    try:
        import wx
    except Exception:
        return True
    try:
        result = wx.MessageBox(
            warning,
            "KiCad Diff - Unsaved Board",
            wx.OK | wx.CANCEL | wx.ICON_WARNING,
        )
        return result == wx.OK
    except Exception:
        return True


class KidiffPlugin(pcbnew.ActionPlugin):
    
    def defaults(self):
        self.name = "KiCad Diff (kidiff)"
        self.category = "Revision"
        self.description = "Kicad PCB Layout Diff"
        self.show_toolbar_button = True
        self.icon_file_name = os.path.join(os.path.dirname(__file__), "./kidiff.png")
    
    def Run(self):
        context = collect_editor_context(pcbnew)
        if context.unsaved_changes and not _confirm_unsaved_changes(context):
            return None
        
        script_path = bundled_kidiff_script(__file__)
        if not os.path.isfile(script_path):
            _show_error(
                "Bundled kidiff CLI not found at {}.\n\n"
                "Reinstall the KiCad Diff plugin.".format(script_path),
                "KiCad Diff - Installation Error",
            )
            return None
        
        try:
            launcher_module = _load_launcher()
        except Exception as error:
            _show_error(
                "Could not load the bundled KiCad Diff launcher: {}".format(error),
                "KiCad Diff - Installation Error",
            )
            return None
        
        missing = _missing_prerequisites(launcher_module)
        if missing:
            _show_error(
                "KiCad Diff is missing required prerequisites: {}.\n\n"
                "Install the missing tool and try again.".format(", ".join(missing)),
                "KiCad Diff - Missing Prerequisite",
            )
            return None
        
        try:
            result = launcher_module.launch(
                target=context.target,
                python_executable=sys.executable,
                kidiff_script=script_path,
                extra_args=[
                    "--shutdown-when-idle",
                    str(_IDLE_SHUTDOWN_SECONDS),
                ],
                register_exit_cleanup=True,
                watch_parent=True,
                startup_timeout=_STARTUP_FAILURE_TIMEOUT,
            )
        except Exception as error:
            title = "KiCad Diff - Launch Error"
            port_error_type = getattr(launcher_module, "PortInUseError", None)
            if isinstance(port_error_type, type) and isinstance(error, port_error_type):
                title = "KiCad Diff - Port In Use"
                message = str(error)
            else:
                message = "Could not launch KiCad Diff: {}".format(error)
            _show_error(message, title)
            return None

        log_file = result.log_file or result.state_file
        print(
            "KiCad Diff launched (pid={}). Log: {}".format(result.pid, log_file),
            flush=True,
        )
        return result
