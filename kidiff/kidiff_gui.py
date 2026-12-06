#!/usr/bin/env python3

import wx
from kidiff_wxglade import CommitsDialog

import os
import sys


def bring_app_to_front():
    """Best-effort: make this process the frontmost application on macOS.

    wxWidgets cannot reliably focus an application that is not built as a .app
    bundle (see the wxWidgets macOS FAQ), and kidiff runs as a plain script,
    so a parentless dialog can open behind the terminal. PyObjC is not
    guaranteed to be installed (it is absent from KiCad's bundled Python), so
    call NSApplication.activateIgnoringOtherApps: directly through ctypes.
    Silent no-op off macOS or if the call is unavailable.
    """

    if sys.platform != "darwin":
        return

    try:
        import ctypes
        import ctypes.util

        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        # Loading AppKit makes NSApplication findable via objc_getClass.
        ctypes.cdll.LoadLibrary(ctypes.util.find_library("AppKit"))

        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]

        objc.objc_msgSend.restype = ctypes.c_void_p
        objc.objc_msgSend.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        shared_app = objc.objc_msgSend(
            objc.objc_getClass(b"NSApplication"),
            objc.sel_registerName(b"sharedApplication"),
        )

        objc.objc_msgSend.restype = None
        objc.objc_msgSend.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool]
        objc.objc_msgSend(
            shared_app,
            objc.sel_registerName(b"activateIgnoringOtherApps:"),
            True,
        )
    except Exception:
        # Activation is a nicety; never let it stop the tool from running.
        pass


class commits_dialog(object):
    """Show the commit picker and record the two chosen artifacts.

    This is deliberately not a wx.Frame. A frame used only as the dialog's
    parent still materialises an empty top-level window on macOS once the
    modal loop ends. The dialog is the only top-level window, and it is
    Hide()n before Destroy() so nothing is left on screen.

    A cancelled dialog sets ``cancelled`` instead of ending the process, so
    the caller can decide what to do once the dialog has closed.
    """

    def __init__(self, icon_path=None, repo_path=None, kicad_project_dir=None, board_filename=None, scm_name=None, scm_artifacts=None):

        dialog = CommitsDialog(None)

        _icon = wx.NullIcon
        _icon.CopyFromBitmap(wx.Bitmap(icon_path, wx.BITMAP_TYPE_ANY))
        dialog.SetIcon(_icon)

        dialog.main_group.StaticBox.SetLabel(scm_name + " Repository")
        if kicad_project_dir == ".":
            kicad_project_dir=""
        dialog.board_path.SetLabel(os.path.join(repo_path, kicad_project_dir, board_filename))

        for i, artifact in enumerate(scm_artifacts):
            dialog.commits_list_1.InsertItem(i, str(i))
            dialog.commits_list_1.SetItem(i, 1, artifact)
            dialog.commits_list_2.InsertItem(i, str(i))
            dialog.commits_list_2.SetItem(i, 1, artifact)

        # Index 0 is the working copy (the most recent state), so Commit 2 is
        # the newer side of the comparison by default and Commit 1 is the
        # previous commit.
        dialog.commits_list_1.Focus(1)
        dialog.commits_list_1.Select(1)

        dialog.commits_list_2.Focus(0)
        dialog.commits_list_2.Select(0)

        self.cancelled = False

        res = dialog.ShowModal()

        if res == wx.ID_OK:
            selected_commit_1 = dialog.commits_list_1.GetFirstSelected()
            selected_commit_2 = dialog.commits_list_2.GetFirstSelected()
            self.commit1 = scm_artifacts[selected_commit_1]
            self.commit2 = scm_artifacts[selected_commit_2]
        else:
            self.cancelled = True

        # Hide explicitly before destroying: on macOS EndModal does not always
        # hide the window, and Destroy() is only processed by an idle handler.
        dialog.Hide()
        dialog.Destroy()


def run_with_gui(callback):
    """Run ``callback`` using a single shared wx.App.

    The callback shows the pickers, each with ShowModal(), which runs its own
    nested event loop. A top-level MainLoop is deliberately not used: kidiff
    runs as a plain script rather than an application bundle, and on macOS a
    MainLoop started before any window exists can return immediately, before
    the queued callback runs — the pickers then never appear. Sharing one App
    here still means the file picker and the commit picker no longer each
    create their own wx.App.

    Returns the callback's return value.
    """

    app = wx.App(False)

    # A plain script is not an app bundle, so macOS may keep it (and the first
    # dialog) behind the terminal until it is explicitly activated.
    bring_app_to_front()

    return callback()


if __name__ == '__main__':

    script_path = os.path.abspath(os.path.dirname(__file__))
    icon_path = os.path.join(script_path, "assets/favicon.ico")

    def pick():
        return commits_dialog(icon_path, "repo_path/", ".", "board.kicad_pcb", "SCM", ["Commit 1", "Commit 2", "Commit 3"])

    run_with_gui(pick)
