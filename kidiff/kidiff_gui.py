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


# Row highlights for the two sides of the comparison, as light tints of the
# revision colours used by the web output (revision A red, revision B cyan) so
# the row text stays legible. Each entry is (background, text).
COMMIT_A_COLOURS = ((0xF6, 0xD0, 0xCE), (0x8A, 0x1F, 0x1B))
COMMIT_B_COLOURS = ((0xCF, 0xEC, 0xF0), (0x12, 0x5A, 0x63))


class commits_dialog(object):
    """Show the commit picker and record the two chosen artifacts.

    Left click marks Commit A (left) and right click marks Commit B (right).
    Each is shown in its own colour. Clicking the opposite commit swaps them.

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

        self.commits_list = dialog.commits_list
        for i, artifact in enumerate(scm_artifacts):
            self.commits_list.InsertItem(i, str(i))
            self.commits_list.SetItem(i, 1, artifact)

        # Index 0 is the working copy (the most recent state), so Commit B is
        # the newer side of the comparison by default and Commit A is the
        # previous commit.
        self.commit_a_index = 1 if len(scm_artifacts) > 1 else 0
        self.commit_b_index = 0
        self._selection_before_click = None

        # The list control's own selection highlight would hide the role
        # colours, so it only captures the click and is cleared again right
        # away. A right click also emits wxEVT_LIST_ITEM_SELECTED before
        # wxEVT_LIST_ITEM_RIGHT_CLICK, hence the saved selection.
        self.commits_list.Bind(wx.EVT_LIST_ITEM_SELECTED, self.on_item_selected)
        self.commits_list.Bind(wx.EVT_LIST_ITEM_RIGHT_CLICK, self.on_item_right_click)

        self.paint_row(self.commit_a_index)
        self.paint_row(self.commit_b_index)

        self.cancelled = False

        res = dialog.ShowModal()

        if res == wx.ID_OK:
            self.commit_a = scm_artifacts[self.commit_a_index]
            self.commit_b = scm_artifacts[self.commit_b_index]
        else:
            self.cancelled = True

        # Hide explicitly before destroying: on macOS EndModal does not always
        # hide the window, and Destroy() is only processed by an idle handler.
        dialog.Hide()
        dialog.Destroy()

    def on_item_selected(self, event):
        """Mark the clicked commit as Commit A (left).

        A right click also emits this event first, so the selection is saved
        for on_item_right_click to undo before it marks Commit B (right).
        """

        self._selection_before_click = (self.commit_a_index, self.commit_b_index)
        self.choose_commit(1, event.GetIndex())

    def on_item_right_click(self, event):
        """Mark the clicked commit as Commit B (right)."""

        if self._selection_before_click is not None:
            # Undo the Commit A choice made by the SELECTED event that a right
            # click emits just before this one.
            self.commit_a_index, self.commit_b_index = self._selection_before_click
            self._selection_before_click = None

        self.choose_commit(2, event.GetIndex())

    def choose_commit(self, role, index):
        """Record ``index`` for Commit A or Commit B and repaint the rows.

        Choosing the commit that already holds the other role swaps the two,
        so the before and after sides of the comparison stay distinct.
        """

        affected = {self.commit_a_index, self.commit_b_index, index}

        if role == 1:
            if index == self.commit_b_index:
                self.commit_b_index = self.commit_a_index
            self.commit_a_index = index
        else:
            if index == self.commit_a_index:
                self.commit_a_index = self.commit_b_index
            self.commit_b_index = index

        affected.update((self.commit_a_index, self.commit_b_index))

        # The list control highlights the clicked row itself, which would hide
        # its tint, so drop that highlight again.
        self.commits_list.Select(index, False)

        for row in affected:
            self.paint_row(row)

    def paint_row(self, index):
        """Give one row its Commit A / Commit B colour, or the default."""

        if index < 0:
            return

        if index == self.commit_a_index:
            background, foreground = COMMIT_A_COLOURS
            background = wx.Colour(*background)
            foreground = wx.Colour(*foreground)
        elif index == self.commit_b_index:
            background, foreground = COMMIT_B_COLOURS
            background = wx.Colour(*background)
            foreground = wx.Colour(*foreground)
        else:
            # wxItemAttr::AssignFrom() only copies fields that are set, so
            # passing wx.NullColour would leave the old tint in place. The
            # list's own colours are the only way to restore a row's default
            # look.
            background = self.commits_list.GetBackgroundColour()
            foreground = self.commits_list.GetForegroundColour()

        self.commits_list.SetItemBackgroundColour(index, background)
        self.commits_list.SetItemTextColour(index, foreground)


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
        return commits_dialog(icon_path, "repo_path/", ".", "board.kicad_pcb", "SCM", ["Commit A", "Commit B", "Commit 3"])

    run_with_gui(pick)
