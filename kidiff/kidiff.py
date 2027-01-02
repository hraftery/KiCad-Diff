#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# A python script to select two revisions of a Kicad pcbnew layout
# held in a suitable version control repository and produce a graphical diff
# of generated svg files in a web browser.

import argparse
import os
import io
import html
import json
import shutil
import re
import signal
import sys
import fnmatch
import platform
import errno

# kidiff.py runs either as a standalone script (with kidiff/ on sys.path) or
# as part of the kidiff package, so resolve the version from __init__.py both ways.
try:
    from . import __version__
except ImportError:
    from __init__ import __version__

import board_diff
import schematic_diff
import project
import file_cmp
import svg_view_box
import cli_prompt
from web_server import (
    ActivityTracker,
    HEARTBEAT_PATH,
    KidiffHTTPServer,
    SHUTDOWN_PATH,
    is_shutdown_request,
    start_idle_watchdog,
    trigger_server_shutdown,
)

import urllib

import wx
from kidiff_gui import commits_dialog, run_with_gui, bring_app_to_front

import webbrowser
import http.server
import socketserver

import settings

import scms.fossil as fossil
import scms.git as git
import scms.svn as svn
import scms.generic as generic

import assets.html_data as custom_page


socketserver.TCPServer.allow_reuse_address = True
script_path = os.path.dirname(os.path.realpath(__file__))
assets_folder = os.path.join(script_path, "assets")
icon_path = os.path.join(assets_folder, "favicon.ico")

default_port = 9092

# Bundled assets served from kidiff/assets/ in live_assets mode, keyed by the
# path they occupy under the output directory's web tree (POSIX separators).
live_asset_paths = {
    "web/style.css": "style.css",
    "web/favicon.ico": "favicon.ico",
    "web/shutdown.js": "shutdown.js",
    "web/triptych/triptych.css": "triptych.css",
    "web/triptych/triptych.js": "triptych.js",
}

# Page data stashed by assemble_html() so live_assets mode can re-render pages.
live_pages = None

Handler = http.server.SimpleHTTPRequestHandler


def launch_filepicker():
    """Show the project/board/schematic picker.

    Returns (path, dir, filename) or None if cancelled.  The path may be a
    .kicad_pro, .kicad_pcb or .kicad_sch file; project directories remain
    available by passing them on the command line.

    Must run inside run_with_gui(); it does not create its own wx.App so both
    pickers share one application instance.
    """

    if platform.system() == 'Darwin':
        wx.SystemOptions.SetOption(u"osx.openfiledialog.always-show-types","1")

    # No parent frame: a frame used only to parent the dialog leaves an empty
    # top-level window on macOS after the picker closes.
    openFileDialog = wx.FileDialog(
            None, message="Select Kicad project, board or schematic",
            defaultDir=os.getcwd(),
            defaultFile="",
            wildcard=(
                "KiCad project (*.kicad_pro)|*.kicad_pro|"
                "KiCad PCB (*.kicad_pcb)|*.kicad_pcb|"
                "KiCad schematic (*.kicad_sch)|*.kicad_sch"
            ),
            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST)

    # This is the first window the process shows; make sure the app is active
    # so the picker opens in front rather than behind the terminal.
    bring_app_to_front()

    dialog = openFileDialog.ShowModal()

    if dialog == wx.ID_CANCEL:
        openFileDialog.Destroy()
        return None

    kicad_board_path = openFileDialog.GetPath()
    repo_path, kicad_pcb = os.path.split(kicad_board_path)

    openFileDialog.Destroy()

    return (kicad_board_path, repo_path, kicad_pcb)


def launch_commits_dialog(icon_path, repo_path, kicad_project_dir, board_filename, scm_name, scm_artifacts, path_label="Board path"):
    """Show the commit picker. Returns (commit_a, commit_b) or None if cancelled.

    Must run inside run_with_gui(); it does not create its own wx.App.
    """

    dialog = commits_dialog(
        icon_path, repo_path, kicad_project_dir, board_filename,
        scm_name, scm_artifacts, path_label=path_label,
    )

    if dialog.cancelled:
        return None

    return (dialog.commit_a, dialog.commit_b)


def select_candidate_dialog(kind, candidates, project_dir):
    """Ask the user to choose one of several boards/schematics in a project.

    Runs inside run_with_gui() when dialogs are allowed.  Returns the chosen
    candidate name, or None when cancelled.
    """

    if platform.system() == 'Darwin':
        wx.SystemOptions.SetOption(u"osx.openfiledialog.always-show-types", "1")

    bring_app_to_front()
    dialog = wx.SingleChoiceDialog(
        None,
        "Select the KiCad {} to diff in {}".format(kind, project_dir),
        "Select KiCad {}".format(kind),
        list(candidates),
    )

    try:
        if dialog.ShowModal() != wx.ID_OK:
            return None
        return dialog.GetStringSelection()
    finally:
        dialog.Destroy()


def get_project_scms(repo_path):
    """Determines which SCM is being used by the project.
    Current order of priority: Git > Fossil > SVN
    """

    scms = []

    # These probes ask "is this an X repository?". A non-zero exit (and the
    # stderr explaining it) is the normal answer for the SCMs that don't
    # match, so report_stderr=False keeps that routine output off the console.
    if is_tool_available("git"):
        cmd = ["git", "status"]
        stdout, stderr = settings.run_cmd(repo_path, cmd, report_stderr=False)
        if (stdout != "") & (stderr == ""):
            scms.append("git")

    if is_tool_available("fossil"):
        cmd = ["fossil", "status"]
        stdout, stderr = settings.run_cmd(repo_path, cmd, report_stderr=False)
        if stdout != "":
            scms.append("fossil")

    if is_tool_available("svn"):
        cmd = [
            "svn",
            "log",
        ]  # | perl -l4svn log0pe "s/^-+/\n/"'.format(repo_path=repo_path)
        stdout, stderr = settings.run_cmd(repo_path, cmd, report_stderr=False)
        if (stdout != "") & (stderr == ""):
            scms.append("svn")

    return scms

# Messages the KiCad tools print on every run, that are unimportant to the user.
#   1. a wxWidgets assertion from stdpbase.cpp, due to kicad-cli running headless
#     - KiCad bug: https://gitlab.com/kicad/code/kicad/-/work_items/13859
#   2. a flood of Fontconfig warnings on systems with newer fontconfig
#     - Same reason as this: https://github.com/FreeCAD/FreeCAD/issues/32429#issuecomment-5554420618
#
KICAD_NOISE_PATTERNS = (
    "create wxApp before calling this",
    "Fontconfig warning:",
)


def filter_kicad_stderr(stderr):
    """Drop known KiCad noise lines from stderr unless verbose mode is on."""

    if settings.verbose > 0:
        return stderr

    kept = [
        line for line in stderr.splitlines()
        if not any(pattern in line for pattern in KICAD_NOISE_PATTERNS)
    ]

    return "\n".join(kept)


def progress(message):
    """Print a stage message without verbose mode, flushing it immediately."""

    print(message, flush=True)


def pcb_to_svg(kicad_pcb_path, repo_path, kicad_project_dir, board_filename, commit_a, commit_b, plot_page_frame, filename_with_ids_only=0, output_dir1=None, output_dir2=None):
    """Hands off required .kicad_pcb files to "plotpcb"
    and generate .svg files. Routine is quick so all
    layers are plotted to svg."""

    progress("Exporting PCBs...")

    if output_dir1 is None or output_dir2 is None:
        commit_a_hash = generic.scm.WORKING_COPY_DIR
        commit_b_hash = generic.scm.WORKING_COPY_DIR

        if not commit_a == board_filename:
            commit_a_hash = commit_a.split(" ")[0]

        if not commit_b == board_filename:
            commit_b_hash = commit_b.split(" ")[0]
    else:
        commit_a_hash = output_dir1
        commit_b_hash = output_dir2

    # Output folder
    commit_a_output_path = os.path.join(settings.output_dir, commit_a_hash)
    commit_b_output_path = os.path.join(settings.output_dir, commit_b_hash)

    if not os.path.exists(commit_a_output_path):
        os.makedirs(commit_a_output_path)

    if not os.path.exists(commit_b_output_path):
        os.makedirs(commit_b_output_path)

    # Build the commands as lists: the script path may contain spaces, so a
    # string split(" ") would break it.
    plot1_cmd = list(settings.pcb_plot_cmd) + ["-o", "pcb", board_filename]
    plot2_cmd = list(settings.pcb_plot_cmd) + ["-o", "pcb", board_filename]

    if settings.verbose > 0:
        print("cd", commit_a_output_path + ";", " ".join(map(str, plot1_cmd)))
        print("cd", commit_b_output_path + ";", " ".join(map(str, plot2_cmd)))

    if plot_page_frame:
        plot1_cmd.append("-f")
        plot2_cmd.append("-f")

    if filename_with_ids_only:
        plot1_cmd.append("-n")
        plot2_cmd.append("-n")

    stdout, stderr = settings.run_cmd(commit_a_output_path, plot1_cmd)
    plot1_stdout = stdout
    plot1_stderr = stderr

    stderr_text = filter_kicad_stderr(plot1_stderr)
    if stderr_text:
        print(stderr_text)

    stdout, stderr = settings.run_cmd(commit_b_output_path, plot2_cmd)
    plot2_stdout = stdout
    plot2_stderr = stderr

    stderr_text = filter_kicad_stderr(plot2_stderr)
    if stderr_text:
        print(stderr_text)

    if not plot1_stdout or not plot2_stdout:
        print("ERROR: Something happened with {}".format(" ".join(plot1_cmd)))
        exit(1)

    # Each revision is cropped to its own content, so a layer that grew between
    # revisions gets a different viewBox. The triptych overlays the two SVGs in
    # one image box, which would draw them at different scales; give each
    # matching layer SVG the union of the two boxes so the overlay is 1:1.
    # Frame plots keep the full-page viewBox, which already matches.
    if not plot_page_frame:
        svg_view_box.align_directories(
            os.path.join(commit_a_output_path, "pcb"),
            os.path.join(commit_b_output_path, "pcb"),
        )

    return commit_a_hash, commit_b_hash

def sch_to_svg(kicad_sch_path, repo_path, kicad_project_dir, page_filename, commit_a, commit_b, plot_page_frame, filename_with_ids_only=0, output_dir1=None, output_dir2=None):
    """Export the schematic hierarchy to SVG files for both revisions."""

    if not settings.sch_plot_prog:
        print("Skipping schematics diff")
        print("kicad-cli (Kicad >= v7) is missing".format(sch_plot_prog=settings.sch_plot_prog))
        return

    if not os.path.exists(kicad_sch_path):
        return

    progress("Exporting SCHs...")

    if output_dir1 is None or output_dir2 is None:
        commit_a_hash = generic.scm.WORKING_COPY_DIR
        commit_b_hash = generic.scm.WORKING_COPY_DIR

        if not commit_a == page_filename:
            commit_a_hash = commit_a.split(" ")[0]

        if not commit_b == page_filename:
            commit_b_hash = commit_b.split(" ")[0]
    else:
        commit_a_hash = output_dir1
        commit_b_hash = output_dir2

    # Output folder
    commit_a_output_path = os.path.join(settings.output_dir, commit_a_hash)
    commit_b_output_path = os.path.join(settings.output_dir, commit_b_hash)

    if not os.path.exists(commit_a_output_path):
        os.makedirs(commit_a_output_path)

    if not os.path.exists(commit_b_output_path):
        os.makedirs(commit_b_output_path)

    # Build the commands as lists: sch_plot_prog comes from tool_paths and
    # may contain spaces, so a string split(" ") would break the executable.
    plot1_cmd = [settings.sch_plot_prog, "sch", "export", "svg", "--black-and-white", "--no-background-color", "-o", "sch", page_filename]
    plot2_cmd = [settings.sch_plot_prog, "sch", "export", "svg", "--black-and-white", "--no-background-color", "-o", "sch", page_filename]

    if settings.verbose > 0:
        print("cd", commit_a_output_path, ";", ' '.join(map(str, plot1_cmd)))
        print("cd", commit_b_output_path, ";", ' '.join(map(str, plot2_cmd)))

    stdout, stderr = settings.run_cmd(commit_a_output_path, plot1_cmd)
    plot1_stdout = stdout
    plot1_stderr = stderr

    stderr_text = filter_kicad_stderr(plot1_stderr)
    if stderr_text:
        print(stderr_text)

    stdout, stderr = settings.run_cmd(commit_b_output_path, plot2_cmd)
    plot2_stdout = stdout
    plot2_stderr = stderr

    stderr_text = filter_kicad_stderr(plot2_stderr)
    if stderr_text:
        print(stderr_text)

    if not plot1_stdout or not plot2_stdout:
        print("ERROR: Something happened with {}".format(settings.sch_plot_prog))
        exit(1)

    # Schematic SVGs keep the drawing sheet, so they are never cropped to
    # content. Tag them so the triptych frontend knows the board bounds are
    # unknown (see the data-kidiff-view handling in triptych.js).
    for output_path in (commit_a_output_path, commit_b_output_path):
        sch_dir = os.path.join(output_path, "sch")

        if not os.path.isdir(sch_dir):
            continue

        for svg_name in fnmatch.filter(os.listdir(sch_dir), "*.svg"):
            tag_svg_view(os.path.join(sch_dir, svg_name), "page")

    return commit_a_hash, commit_b_hash


ROOT_SVG_TAG_RE = re.compile(r"<svg\b[^>]*>", re.DOTALL)
SVG_VIEW_ATTR_RE = re.compile(r'\s+data-kidiff-view="[^"]*"', re.DOTALL)


def tag_svg_view(svg_path, flag):
    """Stamp an SVG's root tag with data-kidiff-view="cropped"|"page".

    Mirrors plot_kicad_pcb.set_svg_view_flag for SVGs kidiff does not plot
    itself (the schematic SVGs come from kicad-cli).
    """

    with open(svg_path, "r", encoding="utf-8") as handle:
        content = handle.read()

    match = ROOT_SVG_TAG_RE.search(content)

    if not match:
        return False

    root = SVG_VIEW_ATTR_RE.sub("", match.group(0))
    new_root = root[:-1].rstrip() + ' data-kidiff-view="{}">'.format(flag)

    content = content[:match.start()] + new_root + content[match.end():]

    with open(svg_path, "w", encoding="utf-8") as handle:
        handle.write(content)

    return True



def generate_assets(repo_path, kicad_project_dir, board_filename, output_dir1, output_dir2):
    """
    Setup web directories for output
    """

    web_dir = os.path.join(settings.output_dir, settings.web_dir)
    triptych_dir = os.path.join(settings.output_dir, settings.web_dir + "/triptych/")

    web_index = os.path.join(web_dir + "/index.html")
    web_style = os.path.join(web_dir + "/style.css")
    web_shutdown_script = os.path.join(web_dir + "/shutdown.js")
    triptych_style = os.path.join(triptych_dir + "triptych.css")
    triptych_script = os.path.join(triptych_dir + "triptych.js")
    web_favicon = os.path.join(web_dir + "/favicon.ico")
    blank_svg = os.path.join(assets_folder + "/blank.svg")

    if not os.path.exists(web_dir):
        os.makedirs(web_dir)

    if not os.path.exists(triptych_dir):
        os.makedirs(triptych_dir)

    mainpage_css = os.path.join(assets_folder, "style.css")
    shutil.copyfile(mainpage_css, web_style)

    shutdown_script = os.path.join(assets_folder, "shutdown.js")
    shutil.copyfile(shutdown_script, web_shutdown_script)

    triptych_css = os.path.join(assets_folder, "triptych.css")
    shutil.copyfile(triptych_css, triptych_style)

    triptych_js = os.path.join(assets_folder, "triptych.js")
    shutil.copyfile(triptych_js, triptych_script)

    favicon = os.path.join(assets_folder, "favicon.ico")
    shutil.copyfile(favicon, web_favicon)

    if os.path.exists(web_index):
        os.remove(web_index)

    return


def getBoardData(board):
    """Return the basic parameters of a .kicad_pcb file.

    Header fields (title, company, ...) are read from the top-level token, and
    the counts are whole-file matches of each primitive's opening token.
    """

    prms = {
        "title": "",
        "rev": "",
        "company": "",
        "date": "",
        "page": "",
        "thickness": 0,
        "drawings": 0,
        "tracks": 0,
        "zones": 0,
        "modules": 0,
        "nets": 0,
    }

    with open(board, "r") as f:
        text = f.read()

    for key in ("title", "rev", "company", "date", "page"):
        match = re.search(
            r"(?m)^\s*\(" + key + r'\s+"([^"]*)"', text
        )
        if match:
            prms[key] = match.group(1)

    thickness = re.search(r"(?m)^\s*\(thickness\s+([0-9.]+)\)", text)
    if thickness:
        prms["thickness"] = thickness.group(1)

    def count(keyword):
        return len(re.findall(r"(?m)^\s*\(" + keyword + r"\b", text))

    prms["modules"] = count("footprint") + count("module")
    prms["drawings"] = (
        count("gr_line") + count("gr_circle") + count("gr_arc")
        + count("gr_rect") + count("gr_poly") + count("gr_text")
    )
    prms["nets"] = len(re.findall(r"(?m)^\s*\(net\s+\d+\s+\"[^\"]*\"", text))
    prms["tracks"] = count("segment")
    prms["zones"] = count("zone")

    return prms


def html_class_from_layer_id(layer_id):
    # KEEP THIS LIST ORDERED
    # Use this to select the right class (color) on css
    # https://docs.kicad.org/doxygen/layers__id__colors__and__visibility_8h_source.html

    # Cycle layer colors in inner layers
    if (layer_id >= 8) and (layer_id <= 30):
        layer_id = layer_id % 8

    layer_name = [
        "F_Cu",
        "In1_Cu",
        "In2_Cu",
        "In3_Cu",
        "In4_Cu",
        "In5_Cu",
        "In6_Cu",
        "In7_Cu",
        "In8_Cu",
        "In9_Cu",
        "In10_Cu",
        "In11_Cu",
        "In12_Cu",
        "In13_Cu",
        "In14_Cu",
        "In15_Cu",
        "In16_Cu",
        "In17_Cu",
        "In18_Cu",
        "In19_Cu",
        "In20_Cu",
        "In21_Cu",
        "In22_Cu",
        "In23_Cu",
        "In24_Cu",
        "In25_Cu",
        "In26_Cu",
        "In27_Cu",
        "In28_Cu",
        "In29_Cu",
        "In30_Cu",
        "B_Cu",  # 31
        "B_Adhes",
        "F_Adhes",
        "B_Paste",
        "F_Paste",
        "B_SilkS",
        "F_SilkS",
        "B_Mask",
        "F_Mask",  # 39
        "Dwgs_User",
        "Cmts_User",
        "Eco1_User",
        "Eco2_User",
        "Edge_Cuts",
        "Margin",
        "B_CrtYd",
        "F_CrtYd",
        "B_Fab",
        "F_Fab",  # 49
        "User_1",
        "User_2",
        "User_3",
        "User_4",
        "User_5",
        "User_6",
        "User_7",
        "User_8",
        "User_9",
        "Rescue",  # 59
    ]

    # Reuse some colors
    if (layer_id >= 50):
        class_name = "User"
    else:
        class_name = layer_name[layer_id]

    # Schematic pages have id < 0, and the same color
    if (layer_id <= -1):
        class_name = "F_Fab"

    return class_name


def index_page_values(output_dir1, output_dir2, commit_datetimes, board1_info, board2_info, board_filename, graphical_title="Board - Graphical", graphical_hidden=False):
    """Collect the placeholder values used by index_header.html and index_gallery_item.html."""

    date1, time1, date2, time2 = commit_datetimes.replace('"', "").split(" ")

    display_filename = board_filename or ""
    version1 = generic.scm.display_revision(output_dir1)
    version2 = generic.scm.display_revision(output_dir2)

    def label(name, value1, value2):
        return name + equality_marker(value1, value2)

    graphical_class = "hidden" if graphical_hidden else ""

    def graphical_row(value1, value2):
        return row_classes(graphical_class, equality_class(value1, value2))

    return {
        "board_title": board1_info.get("title"),
        "board_company": board1_info.get("company"),
        "board_basename": os.path.splitext(display_filename)[0],
        "graphical_section_title": graphical_title,
        "graphical_row_class": graphical_class,
        "metadata_title": "Board - Configuration",
        "version_label": label("Version", version1, version2),
        "date_label": label("Date", date1, date2),
        "time_label": label("Time", time1, time2),
        "version_row_class": equality_class(version1, version2),
        "date_row_class": equality_class(date1, date2),
        "time_row_class": equality_class(time1, time2),
        "modules_row_class": graphical_row(
            board1_info.get("modules"), board2_info.get("modules")
        ),
        "drawings_row_class": graphical_row(
            board1_info.get("drawings"), board2_info.get("drawings")
        ),
        "nets_row_class": graphical_row(
            board1_info.get("nets"), board2_info.get("nets")
        ),
        "tracks_row_class": graphical_row(
            board1_info.get("tracks"), board2_info.get("tracks")
        ),
        "zones_row_class": graphical_row(
            board1_info.get("zones"), board2_info.get("zones")
        ),
        "modules_label": label(
            "Modules", board1_info.get("modules"), board2_info.get("modules")
        ),
        "drawings_label": label(
            "Drawings", board1_info.get("drawings"), board2_info.get("drawings")
        ),
        "nets_label": label("Nets", board1_info.get("nets"), board2_info.get("nets")),
        "tracks_label": label(
            "Tracks", board1_info.get("tracks"), board2_info.get("tracks")
        ),
        "zones_label": label(
            "Zones", board1_info.get("zones"), board2_info.get("zones")
        ),
        "date1": date1,
        "date2": date2,
        "time1": time1,
        "time2": time2,
        "hash1": version1,
        "hash2": version2,
        "thickness1": board1_info.get("thickness"),
        "thickness2": board2_info.get("thickness"),
        "drawings1": board1_info.get("drawings"),
        "drawings2": board2_info.get("drawings"),
        "tracks1": board1_info.get("tracks"),
        "tracks2": board2_info.get("tracks"),
        "zones1": board1_info.get("zones"),
        "zones2": board2_info.get("zones"),
        "modules1": board1_info.get("modules"),
        "modules2": board2_info.get("modules"),
        "nets1": board1_info.get("nets"),
        "nets2": board2_info.get("nets"),
    }


def equality_marker(value1, value2):
    """Return `` (=)`` when two summary values match, else an empty string."""

    return " (=)" if value1 == value2 else ""


def equality_class(value1, value2):
    """Return the ``unchanged`` class when two values match, else empty."""

    return "unchanged" if value1 == value2 else ""


def row_classes(*classes):
    """Join non-empty CSS class names for a table row."""

    return " ".join(name for name in classes if name)


def render_index_header(values):
    values = dict(values)
    values.setdefault("graphical_section_title", "Board - Graphical")
    values.setdefault("graphical_row_class", "")
    values.setdefault("metadata_title", "Board - Configuration")
    values.setdefault("schematic_graphical", "")
    return custom_page.index_header.format(**values)


def render_page_layout_panel(rows, title="Board - Configuration"):
    """Return the page-layout table shown to the right of the board summary.

    Every field present in either revision is listed so the panel describes
    the sheet configuration, not only the lines that changed. A field whose
    values match in both revisions keeps its row but is labelled " (=)",
    matching the per-layer tile captions and diff-tab labels.
    """

    table_rows = []

    for label, value1, value2 in rows:
        unchanged = equality_class(value1, value2)
        label += equality_marker(value1, value2)
        row_open = "<tr class=\"{}\">".format(unchanged) if unchanged else "<tr>"

        table_rows.append(
            "{}<td>{}</td><td class=\"red\">{}</td><td class=\"green\">{}</td></tr>\n".format(
                row_open,
                html.escape(label),
                html.escape(value1),
                html.escape(value2),
            )
        )

    values = {
        "rows": "".join(table_rows),
        "metadata_title": title,
    }
    return custom_page.index_metadata.format(**values)


def render_graphical_section(rows, title):
    """Return summary rows for a graphical stats section.

    Each row is ``(label, value1, value2)`` with an optional fourth item of
    hover text. Rows whose values match are muted and labelled with " (=)",
    matching the board summary and configuration panels.
    """

    table_rows = [
        "<table class=\"board-summary-table\">\n",
        "    <colgroup>\n",
        "        <col class=\"board-summary-label\" />\n",
        "        <col class=\"board-summary-value\" />\n",
        "        <col class=\"board-summary-value\" />\n",
        "    </colgroup>\n",
        "    <tbody>\n",
        "        <tr class=\"section-row\"><td colspan=\"3\">{}</td></tr>\n".format(
            html.escape(title)
        ),
    ]

    for row in rows:
        label, value1, value2 = row[:3]
        tooltip = row[3] if len(row) > 3 else ""
        unchanged = equality_class(value1, value2)
        label += equality_marker(value1, value2)

        attributes = ""
        if unchanged:
            attributes += " class=\"{}\"".format(unchanged)
        if tooltip:
            attributes += " title=\"{}\"".format(html.escape(tooltip, quote=True))

        table_rows.append(
            "<tr{}><td>{}</td><td class=\"red\">{}</td>"
            "<td class=\"green\">{}</td></tr>\n".format(
                attributes,
                html.escape(label),
                html.escape(value1),
                html.escape(value2),
            )
        )

    table_rows.append("    </tbody>\n</table>\n")
    return "".join(table_rows)


def format_symbols_count(stats):
    """Symbol total followed by the DNP count in parentheses."""

    return "{} ({})".format(stats.get("symbols", 0), stats.get("dnp", 0))


def format_labels_count(stats):
    """Local/global/hierarchical label counts separated by slashes."""

    return "{}/{}/{}".format(
        stats.get("labels_local", 0),
        stats.get("labels_global", 0),
        stats.get("labels_hierarchical", 0),
    )


def schematic_project_file(rev_dir, schematic_filename):
    """Return a revision's .kicad_pro path matching the schematic stem."""

    preferred = os.path.join(
        rev_dir, os.path.splitext(schematic_filename)[0] + ".kicad_pro"
    )
    if os.path.isfile(preferred):
        return preferred

    try:
        names = sorted(os.listdir(rev_dir))
    except OSError:
        return preferred

    for name in names:
        if name.endswith(".kicad_pro"):
            return os.path.join(rev_dir, name)

    return preferred


def schematic_summary_rows(output_dir1, output_dir2, schematic_filename):
    """Build the schematic graphical and configuration summary rows."""

    top1 = os.path.join(settings.output_dir, output_dir1, schematic_filename)
    top2 = os.path.join(settings.output_dir, output_dir2, schematic_filename)

    stats1 = schematic_diff.schematic_graphical_stats(top1)
    stats2 = schematic_diff.schematic_graphical_stats(top2)

    graphical_rows = [
        (
            "Symbols",
            format_symbols_count(stats1),
            format_symbols_count(stats2),
            "Total symbols (DNP count in parentheses)",
        ),
        (
            "Labels",
            format_labels_count(stats1),
            format_labels_count(stats2),
            "Local / Global / Hierarchical label counts",
        ),
        (
            "Drawings",
            str(stats1.get("drawings", 0)),
            str(stats2.get("drawings", 0)),
        ),
    ]

    config1 = schematic_diff.parse_schematic_configuration(top1)
    config2 = schematic_diff.parse_schematic_configuration(top2)

    project1 = schematic_project_file(
        os.path.join(settings.output_dir, output_dir1), schematic_filename
    )
    project2 = schematic_project_file(
        os.path.join(settings.output_dir, output_dir2), schematic_filename
    )

    configuration_rows = [
        ("Sheet count", str(stats1.get("sheets", 0)), str(stats2.get("sheets", 0))),
        ("Title", config1.get("Title", ""), config2.get("Title", "")),
        ("Date", config1.get("Date", ""), config2.get("Date", "")),
        ("Revision", config1.get("Revision", ""), config2.get("Revision", "")),
        ("Paper", config1.get("Paper", ""), config2.get("Paper", "")),
        (
            "Drawing sheet",
            schematic_diff.parse_drawing_sheet(project1),
            schematic_diff.parse_drawing_sheet(project2),
        ),
    ]

    return graphical_rows, configuration_rows


def assemble_html(kicad_pcb_path, repo_path, kicad_project_dir, board_filename, output_dir1, output_dir2, commit_datetimes, schematic_filename=None):
    """Write out HTML using template. Iterate through files in diff directories, generating
    thumbnails and three way view (triptych) page.

    Either ``board_filename`` or ``schematic_filename`` may be None: a
    board-only run renders only PCB layers, and a schematic-only run renders
    only schematic sheets without requiring a board file.

    Returns True when the generated pages show at least one difference, so the
    caller can decide whether an unchanged diff deserves a webserver.
    """

    progress("Generating HTML pages...")

    web_dir = os.path.join(settings.output_dir, settings.web_dir)
    web_index = os.path.join(web_dir, "index.html")

    include_board = bool(board_filename)
    include_schematic = bool(schematic_filename)

    index_html = open(web_index, "w")

    board_page_rows = []
    schematic_config_rows = []
    configuration_panels = []

    if include_board:
        board1_path = os.path.join(settings.output_dir, output_dir1, board_filename)
        board2_path = os.path.join(settings.output_dir, output_dir2, board_filename)

        board1_info = getBoardData(board1_path)
        board2_info = getBoardData(board2_path)

        board_title = board1_info.get("title")

        board_page_rows = board_diff.page_layout_rows(board1_path, board2_path)

        # The stackup is board configuration, not a graphical layer stat, so it
        # sits with the drawing-sheet metadata rather than in the
        # "Board - Graphical" block. Each revision lists its layer thicknesses
        # followed by the overall board thickness, all in microns. Rendering it
        # as a page-layout row also carries it through live-assets re-renders
        # with the rest of the configuration.
        board_page_rows.insert(
            0,
            (
                "Stackup (\u00b5m)",
                board_diff.stackup_summary(board1_path, board1_info.get("thickness")),
                board_diff.stackup_summary(board2_path, board2_info.get("thickness")),
            ),
        )
    else:
        board_title = os.path.splitext(schematic_filename)[0] if include_schematic else ""
        board1_info = {
            "title": "", "rev": "", "company": "", "date": "", "page": "",
            "thickness": 0, "drawings": 0, "tracks": 0, "zones": 0,
            "modules": 0, "nets": 0,
        }
        board2_info = dict(board1_info)

    index_values = index_page_values(
        output_dir1, output_dir2, commit_datetimes, board1_info, board2_info,
        board_filename if include_board else schematic_filename,
        graphical_title="Board - Graphical" if include_board else "",
        graphical_hidden=not include_board,
    )

    if include_schematic:
        schematic_graphical_rows, schematic_config_rows = schematic_summary_rows(
            output_dir1, output_dir2, schematic_filename
        )
        index_values["schematic_graphical"] = render_graphical_section(
            schematic_graphical_rows, "Schematic - Graphical"
        )
        configuration_panels.append(
            ("Schematic - Configuration", schematic_config_rows)
        )
    else:
        index_values["schematic_graphical"] = ""

    if include_board:
        configuration_panels.append(("Board - Configuration", board_page_rows))

    index_values["metadata"] = "".join(
        render_page_layout_panel(rows, title=title)
        for title, rows in configuration_panels
    )

    # "No differences" is about what the generated pages show: every tile and
    # every configuration value is unchanged. The webserver prompt uses this
    # to avoid serving an empty diff by default.
    differences_found = any(
        value1 != value2
        for _label, value1, value2 in schematic_config_rows + board_page_rows
    )

    index_html.write(render_index_header(index_values))

    # Kept alive for live_assets mode so the webserver can re-render pages from
    # the current templates without re-plotting. Filled in as the loop runs.
    live_page_data = {
        "index": index_values,
        "page_layout_rows": board_page_rows,
        "configuration_panels": configuration_panels,
        "gallery_items": [],
        "triptych": {},
    }

    source_dir = os.path.join(settings.output_dir, output_dir1)
    triptych_dir = os.path.join(settings.output_dir, "web", "triptych")

    if not os.path.exists(triptych_dir):
        os.makedirs(triptych_dir)

    if include_board:
        board_rel1 = os.path.join(output_dir1, board_filename)
        board_rel2 = os.path.join(output_dir2, board_filename)
        diff_path = os.path.join(settings.output_dir, "diff.txt")

        board1_items, board_layer_names = board_diff.parse_board_items(
            os.path.join(settings.output_dir, board_rel1)
        )
        board2_items, _ = board_diff.parse_board_items(
            os.path.join(settings.output_dir, board_rel2)
        )

        stdout, stderr = settings.run_cmd(settings.output_dir, [settings.diffProg, board_rel2, board_rel1])

        with open(diff_path, "a") as fout:
            fout.write(stdout)
    else:
        board1_items, board2_items, board_layer_names = [], [], {}

    board_stem = os.path.splitext(board_filename)[0] if include_board else ""
    schematic_stem = os.path.splitext(schematic_filename)[0] if include_schematic else ""
    page_filename = schematic_filename

    # sch
    svg_path_schs = []
    if include_schematic and os.path.exists(os.path.join(source_dir, "sch")):
        svg_schs = sorted(fnmatch.filter(os.listdir(os.path.join(source_dir, "sch")), schematic_stem + '.svg'))
        svg_schs_extra = sorted(fnmatch.filter(os.listdir(os.path.join(source_dir, "sch")), schematic_stem + '-*.svg'))
        svg_path_schs = [os.path.join("sch", svg_file) for svg_file in svg_schs + svg_schs_extra]

    # pcbs
    svg_path_pcbs = []
    if include_board and os.path.exists(os.path.join(source_dir, "pcb")):
        svg_pcbs = sorted(fnmatch.filter(os.listdir(os.path.join(source_dir, "pcb")), board_stem + '-[0-9][0-9]-*.svg'))
        svg_path_pcbs = [os.path.join("pcb", svg_file) for svg_file in svg_pcbs]

    svg_files = svg_path_schs + svg_path_pcbs
    svg_path_files = svg_path_schs + svg_path_pcbs

    triptych_htmls = [svg_file.replace('.svg', '.html').replace("pcb/", "").replace("sch/", "") for svg_file in svg_files]

    page_id = -1

    for i, f in enumerate(svg_path_files):

        file_name, _ = os.path.splitext(os.fsdecode(os.path.basename(f)))
        is_pcb = f.startswith("pcb/")

        if is_pcb:
            try:
                layer_id = int(file_name.replace(board_stem + "-", "")[0:2])
            except (ValueError, IndexError):
                layer_id = -1
            layer_name = file_name.replace(board_stem + "-", "")[3:]
            layer_name_orig = layer_name.replace("_", ".")  # not sure this is good and works all the time
        else:
            page_id = page_id -1
            layer_id = page_id
            layer_name = file_name.replace(schematic_stem + "-", "")
            layer_name_orig = "Schematic"

        triptych_html = file_name + ".html"
        triptych_html_path = os.path.join(triptych_dir, triptych_html)

        if is_pcb and layer_id >= 0:
            # The whole .kicad_pcb can change (title block, setup, another
            # layer) without changing this layer, so the caption follows this
            # layer's parsed diff rather than the board file bytes.
            canonical_layer = board_layer_names.get(layer_id, layer_name_orig)
            diff_html, diff_bbox = board_diff.process_diff(
                board1_items, board2_items, canonical_layer
            )
            files_identical = not board_diff.layer_has_diff(
                board1_items, board2_items, canonical_layer
            )
            differences_found = differences_found or not files_identical
        else:
            # Schematic pages diff the .kicad_sch sheet that drew the page.
            sch_path1 = schematic_diff.schematic_file_for_page(
                os.path.join(settings.output_dir, output_dir1), page_filename, file_name
            )
            sch_path2 = schematic_diff.schematic_file_for_page(
                os.path.join(settings.output_dir, output_dir2), page_filename, file_name
            )
            files_identical = file_cmp.files_equal(sch_path1, sch_path2)
            differences_found = differences_found or not files_identical

        # A tile with no diff entries is marked like an empty diff tab, so the
        # main page shows where nothing happened.
        caption = layer_name + (" (=)" if files_identical else "")

        gallery_values = {
            "hash1": output_dir1,
            "hash2": output_dir2,
            "layer_name": caption,
            "filename_svg": f.replace(" ", "%20"),
            "triptych_html": triptych_html,
            "layer_class": html_class_from_layer_id(layer_id),
            "gallery_class": " unchanged" if files_identical else "",
        }

        index_gallery_item = custom_page.index_gallery_item.format(**gallery_values)

        index_html.write(index_gallery_item)
        live_page_data["gallery_items"].append(gallery_values)

        with open(triptych_html_path, "w") as triptych_out_html:

            if i+1 >= len(triptych_htmls):
                n = 0
            else:
                n = i+1

            triptych_values = {
                "hash1": output_dir1,
                "hash2": output_dir2,
                "version1": generic.scm.display_revision(output_dir1),
                "version2": generic.scm.display_revision(output_dir2),
                "layer_name": layer_name,
                "filename_svg": f,
                "layer_class": html_class_from_layer_id(layer_id),
                "previous_page": triptych_htmls[i-1],
                "next_page": triptych_htmls[n],
                "index": i+1,
                "homepage": "../../../web/",
                "board_title": board_title,
            }

            if is_pcb and layer_id >= 0:
                processed = diff_html
            else:
                sch_items1 = schematic_diff.parse_schematic_items(sch_path1) if sch_path1 else []
                sch_items2 = schematic_diff.parse_schematic_items(sch_path2) if sch_path2 else []
                svg_path1 = os.path.join(settings.output_dir, output_dir1, f)
                svg_path2 = os.path.join(settings.output_dir, output_dir2, f)
                diff_html, diff_bbox = schematic_diff.process_schematic_diff(
                    sch_items1, sch_items2, svg_path1, svg_path2
                )
                processed = diff_html
                
                # A sheet added or removed in one revision is a real diff (its
                # items show as added/removed), so only warn when the page
                # cannot be resolved in either revision: without this, a broken
                # mapping would render as silently empty tables.
                if sch_path1 is None and sch_path2 is None:
                    processed = schematic_diff.schematic_diff_warning(file_name) + processed

            # Embed the diff bounding box in the page so the "Zoom to differences"
            # button can pan/zoom there in one click. The bbox is in mm, which is
            # what the SVG viewBox is in, so the coordinates line up directly.
            triptych_values["diff_bbox_json"] = json.dumps(diff_bbox)
            triptych_data = custom_page.triptych_html.format(**triptych_values)

            triptych_out_html.write(triptych_data)

            # Append the footer (script tag for triptych.js + closing tags) to
            # ``processed`` so the on-disk file and the live re-rendered page
            # both include it; render_live_triptych() emits ``diff_html`` as-is.
            processed += custom_page.triptych_footer
            triptych_out_html.write(processed)

            live_page_data["triptych"][triptych_html] = {
                "values": triptych_values,
                "diff_html": processed,
            }

    index_html.write(custom_page.index_footer)

    global live_pages
    live_pages = live_page_data

    return differences_found


def render_live_index():
    """Rebuild index.html from the current templates using the stashed page data."""

    if live_pages is None:
        return None

    values = dict(live_pages["index"])
    values.setdefault("schematic_graphical", "")

    panels = live_pages.get("configuration_panels")
    if panels is not None:
        values["metadata"] = "".join(
            render_page_layout_panel(rows, title=title)
            for title, rows in panels
        )
    else:
        metadata_title = live_pages.get("metadata_title", "Board - Configuration")
        if metadata_title is None:
            values["metadata"] = ""
        else:
            values["metadata"] = render_page_layout_panel(
                live_pages.get("page_layout_rows", []), title=metadata_title
            )

    parts = [render_index_header(values)]

    for gallery_values in live_pages["gallery_items"]:
        parts.append(custom_page.index_gallery_item.format(**gallery_values))

    parts.append(custom_page.index_footer)

    return "".join(parts)


def render_live_triptych(page_name):
    """Rebuild one triptych page from the current templates, or None if unknown."""

    if live_pages is None:
        return None

    page = live_pages["triptych"].get(page_name)

    if page is None:
        return None

    return custom_page.triptych_html.format(**page["values"]) + page["diff_html"]


def is_tool_available(name):
    from shutil import which

    return 1 if which(name) is not None else 0


class WebServerHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(
            *args,
            directory=os.path.realpath(os.path.join(settings.output_dir)),
            **kwargs
        )

    def touch_activity(self):
        tracker = getattr(self.server, "activity", None)
        if tracker is not None:
            tracker.touch()

    def do_GET(self):
        if self.path.split("?", 1)[0] == HEARTBEAT_PATH:
            self.touch_activity()
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        super().do_GET()

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path == SHUTDOWN_PATH:
            if not is_shutdown_request(self.path, self.headers, self.client_address):
                self.send_error(403, "Forbidden")
                return

            body = b"KiCad-Diff server stopped.\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
            self.server.shutdown_requested_by_client = True
            trigger_server_shutdown(self.server)
            return

        self.send_error(404, "Not Found")

    def live_output_path(self, translated):
        """Return the path relative to the output root, using POSIX separators."""

        root = os.path.realpath(settings.output_dir)
        real_path = os.path.realpath(translated)

        if not real_path.startswith(root + os.sep):
            return None

        return os.path.relpath(real_path, root).replace(os.sep, "/")

    def translate_path(self, path):
        translated = super().translate_path(path)

        if not settings.live_assets:
            return translated

        # Pick up template edits before anything below renders a page.
        custom_page.reload_templates()

        rel_path = self.live_output_path(translated)

        if rel_path in live_asset_paths:
            asset_path = os.path.join(assets_folder, live_asset_paths[rel_path])

            if os.path.isfile(asset_path):
                return asset_path

        return translated

    def send_head(self):
        self.touch_activity()
        if settings.live_assets:
            rendered = self.live_page_body()

            if rendered is not None:
                return self.send_rendered(rendered)

        return super().send_head()

    def live_page_body(self):
        """Render index/triptych HTML from the current templates, or None."""

        rel_path = self.live_output_path(super().translate_path(self.path))

        if rel_path == "web/index.html":
            # Pick up template edits before rendering this page.
            custom_page.reload_templates()
            return render_live_index()

        if rel_path and rel_path.startswith("web/triptych/") and rel_path.endswith(".html"):
            custom_page.reload_templates()
            return render_live_triptych(os.path.basename(rel_path))

        return None

    def send_rendered(self, text):
        """Serve in-memory HTML with no caching so template edits always show."""

        body = text.encode("utf-8")

        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        # do_GET() copies this file object to the response; HEAD skips the body.
        return io.BytesIO(body)

    def log_message(self, format, *args):
        return


def start_web_server(port, kicad_project_path, open_browser=True, idle_timeout=0.0):
    with KidiffHTTPServer(("", port), WebServerHandler) as httpd:
        httpd.activity = ActivityTracker(timeout=idle_timeout)
        stop_watchdog = start_idle_watchdog(httpd, httpd.activity)
        url = "http://127.0.0.1:{port}/web/index.html".format(port=str(port))
        live_note = ""
        if settings.live_assets:
            live_note = " (live assets: {assets})".format(assets=assets_folder)
        print("")
        print("Starting webserver at {url}{note}".format(url=url, note=live_note))
        if httpd.activity.timeout > 0:
            print(
                "(Stops after {seconds:g}s without a browser page; Ctrl+C to exit now)".format(
                    seconds=httpd.activity.timeout
                )
            )
        else:
            print("(Hit Ctrl+C to exit)")
        try:
            if open_browser:
                webbrowser.open(url)
            httpd.serve_forever()
            if getattr(httpd, "shutdown_requested_by_client", False):
                print("Received stop signal from web client, exiting...", flush=True)
        finally:
            if stop_watchdog is not None:
                stop_watchdog.set()


def signal_handler(sig, frame):
    sys.exit(0)


def options_summary(args):
    """Return short labels for the non-default CLI options in effect.

    Printed once in the run header so enabled flags describe themselves in
    one place instead of scattering messages through the plotting code.
    """

    options = []

    if args.port != default_port:
        options.append("port {}".format(args.port))

    if args.webserver_disable:
        options.append("no webserver")

    if args.frame:
        options.append("plot whole page frame")

    if args.remove:
        options.append("remove output dir first")

    if args.numbers:
        options.append("layer ids only in filenames")

    if args.live_assets:
        options.append("live assets (dev)")

    if args.no_browser:
        options.append("no browser")

    if args.no_cache:
        options.append("no cache")

    if getattr(args, "shutdown_when_idle", 0):
        options.append("shutdown when idle {:g}s".format(args.shutdown_when_idle))

    return options


def parse_cli_args():
    parser = argparse.ArgumentParser(description="KiCad project visual diffs.")
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version="kidiff {}".format(__version__),
    )
    parser.add_argument("-a", metavar="COMMIT_A", type=str, help="Commit A hash/revision, or 'wc' for the local working copy")
    parser.add_argument("-b", metavar="COMMIT_B", type=str, help="Commit B hash/revision, or 'wc' for the local working copy")
    parser.add_argument("-s", "--scm", type=str, help="Select SCM (git, svn, fossil)")
    parser.add_argument(
        "-p", "--port", type=int, help="Set webserver port", default=default_port
    )
    parser.add_argument(
        "-w",
        "--webserver-disable",
        action="store_true",
        help="Does not execute webserver (just generate images)",
    )
    parser.add_argument(
        "-v", "--verbose", action="count", default=0, help="Increase verbosity (-vvv)"
    )
    parser.add_argument(
        "kicad_pcb", metavar="TARGET", nargs="?",
        help="KiCad project directory, .kicad_pro, .kicad_pcb or .kicad_sch path",
    )
    parser.add_argument(
        "-o", "--output-dir", type=str, default=".kidiff", help="Set output directory. Default is '.kidiff'.")
    parser.add_argument(
        "-l", "--list-commits", action="store_true", help="List commits and exit"
    )
    parser.add_argument(
        "-f", "--frame", action="store_true", help="Plot whole page frame"
    )
    parser.add_argument(
        "-r", "--remove", action="store_true", help="Delete previews created folder"
    )
    parser.add_argument(
        "-n", "--numbers", action="store_true", help="Remove layer names from files, use the id only."
    )
    parser.add_argument(
        "--live-assets",
        "--dev",
        action="store_true",
        dest="live_assets",
        help="Serve assets and re-render pages from kidiff/assets/ while the webserver runs",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        dest="no_browser",
        help="Do not open a browser window for the webserver (useful for tests and headless runs)",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        dest="no_cache",
        help="Fetch commit files again even when their output folders already exist",
    )
    parser.add_argument(
        "--shutdown-when-idle",
        metavar="SECONDS",
        type=float,
        default=0.0,
        help="Stop the webserver after SECONDS with no browser page activity (0 disables)",
    )
    parser.add_argument(
        "--stop",
        action="store_true",
        help="Stop a running KiCad-Diff server for the target and exit",
    )
    args = parser.parse_args()

    if args.verbose >= 3:
        print("")
        print("Command Line Arguments")
        print(args)

    return args


def collect_inputs(args, icon_path, allow_prompt=False):
    """Resolve the project target, the SCM and the two commits to compare.

    This is the part of the run that can need dialogs, so it is expected to be
    called from run_with_gui() whenever the file picker, project choice or
    commit picker is required. It never calls exit(): problems and
    cancellations are reported through the returned dict so the caller can
    handle them once the dialogs have closed.

    Returns a dict. ``error`` holds a message to print; ``list_only`` marks the
    ``-l`` early exit; ``cancelled`` is ``"board"`` or ``"commits"`` when a
    dialog was dismissed. Otherwise the resolved context/SCM/commit values are
    present.
    """

    if args.kicad_pcb is None:
        picked = launch_filepicker()
        if picked is None:
            return {"cancelled": "board"}
        target = picked[0] if isinstance(picked, tuple) else picked
    else:
        target = args.kicad_pcb

    choose = select_candidate_dialog if allow_prompt else None
    try:
        context = project.resolve_target(target, choose=choose)
    except project.ProjectError as error:
        return {"error": str(error)}

    kicad_project_path = context.project_dir

    if args.scm:
        # An explicit SCM needs no detection, and detection itself runs SCM
        # commands (e.g. svn log) that may need the network.
        project_scms = []
        scm_name = args.scm.lower()
    else:
        project_scms = get_project_scms(kicad_project_path)
        if not project_scms:
            return {
                "error": "This project is either not under version control "
                "or no SCM tool was found in the PATH"
            }
        scm_name = project_scms[0]
    scm = generic.scm()
    if scm_name == "fossil":
        scm = fossil.scm()
    elif scm_name == "svn":
        scm = svn.scm()
    elif scm_name == "git":
        scm = git.scm()
    else:
        return {
            "error": "Unknown SCM '{}'. Choose one of: git, svn, fossil.".format(scm_name)
        }

    repo_path, kicad_project_dir = scm.split_repo_path(kicad_project_path)

    avaialble_scms = (
        ""
        if len(project_scms) <= 1
        else "(available: {})".format(", ".join(map(str, project_scms)))
    )

    if args.output_dir == ".kidiff":
        settings.output_dir = context.default_output_dir
    else:
        settings.output_dir = os.path.realpath(args.output_dir)

    if args.remove:
        try:
            shutil.rmtree(settings.output_dir)
        except OSError as e:
            pass

    print("")
    print("      SCM Selected:", scm_name, avaialble_scms)
    if context.board_path:
        print("  Kicad Board Path:", context.board_path)
    if context.schematic_path:
        print("Kicad Schematic Path:", context.schematic_path)
    print("Kicad Project Path:", context.project_dir)
    print("   Repository Path:", repo_path)
    if settings.verbose > 0:
        print(" Kicad Project Dir:", kicad_project_dir)
        if context.board_filename:
            print("   Board File Name:", context.board_filename)
        if context.schematic_filename:
            print(" Schematic File Name:", context.schematic_filename)
        print("             Scope:", context.scope)
    print("        Output Dir:", settings.output_dir)

    options = options_summary(args)
    if options:
        print("           Options:", ", ".join(options))

    history_filename = context.history_filename

    # The commit list is only needed to print it or to pick from it. With both
    # hashes on the command line, skip the SCM query so an offline run can use
    # the cached revision folders without contacting the server.
    needs_artifacts = (
        args.list_commits
        or args.a is None
        or args.b is None
    )

    scm_artifacts = []
    if needs_artifacts:
        if not args.list_commits:
            progress("Reading commit history...")
        scm_artifacts = scm.get_artefacts(repo_path, kicad_project_dir, history_filename)

    if args.list_commits or (args.verbose >= 1 and scm_artifacts):
        print("")
        print("COMMITS LIST")
        for artifact in scm_artifacts:
            if artifact != " ":
                print(artifact)

    if args.list_commits:
        return {"list_only": True}

    if args.a is None or args.b is None:
        print("Displaying commit selection dialog. Awaiting your selection...")
        path_label = "Board path" if context.board_filename else "Schematic path"
        chosen = launch_commits_dialog(
            icon_path, repo_path, kicad_project_dir, history_filename,
            scm_name, scm_artifacts, path_label=path_label,
        )

        if chosen is None or not chosen[0] or not chosen[1]:
            return {"cancelled": "commits"}

        commit_a, commit_b = chosen

    if args.a is not None:
        commit_a = args.a

    if args.b is not None:
        commit_b = args.b

    print("")
    print("Commit A (left):", commit_a)
    print("Commit B (right):", commit_b)

    return {
        "context": context,
        "kicad_pcb_path": context.board_path,
        "board_filename": context.board_filename,
        "kicad_sch_path": context.schematic_path,
        "schematic_filename": context.schematic_filename,
        "scm": scm,
        "repo_path": repo_path,
        "kicad_project_dir": kicad_project_dir,
        "commit_a": commit_a,
        "commit_b": commit_b,
    }


if __name__ == "__main__":

    signal.signal(signal.SIGINT, signal_handler)
    args = parse_cli_args()

    if args.stop:
        import launcher
        if launcher.stop(target=args.kicad_pcb):
            print("Stopped KiCad-Diff server.")
            exit(0)
        print("No running KiCad-Diff server found.")
        exit(1)

    # Plugin launches set KIDIFF_PARENT_PID; exit promptly if KiCad goes away
    # even when its embedded Python does not run atexit handlers.
    import launcher
    launcher.start_parent_watchdog()

    if args.verbose:
        settings.verbose = args.verbose
    
    if args.live_assets:
        settings.live_assets = True
    
        if args.webserver_disable:
            print("WARNING: --live-assets has no effect with -w (webserver disabled)")
    
    if args.no_cache:
        settings.no_cache = True
    
    # Dialogs are needed only when the board path or a commit hash is missing
    # and we will actually compare (not -l). When they are, run the whole
    # interactive prelude inside one wx.App/main loop so both pickers share a
    # single application instance and their windows tear down properly.
    needs_gui = (
        args.kicad_pcb is None
        or (
            not args.list_commits
            and (args.a is None or args.b is None)
        )
    )
    
    if needs_gui:
        inputs = run_with_gui(lambda: collect_inputs(args, icon_path, allow_prompt=True))
    else:
        inputs = collect_inputs(args, icon_path, allow_prompt=False)
    
    if inputs.get("error"):
        print(inputs["error"])
        exit(1)

    if inputs.get("list_only"):
        exit(1)

    if inputs.get("cancelled"):
        if inputs["cancelled"] == "board":
            print("\nNo board selected. Exiting.")
        elif inputs["cancelled"] == "commits":
            print("\nCommit pair not selected. Exiting.")
        exit(1)

    context = inputs["context"]
    kicad_pcb_path = context.board_path
    board_filename = context.board_filename
    kicad_sch_path = context.schematic_path
    schematic_filename = context.schematic_filename
    scm = inputs["scm"]
    repo_path = inputs["repo_path"]
    kicad_project_dir = inputs["kicad_project_dir"]
    commit_a = inputs["commit_a"]
    commit_b = inputs["commit_b"]

    include_board = context.include_board
    include_schematic = context.include_schematic

    progress("Fetching revision files...")
    # Resolve the two selected commits once for every artifact stage. The board
    # is the history/anchor file when present; schematic-only runs use the
    # schematic and accept a board filename as a working-copy alias.
    info_filename = board_filename if include_board else schematic_filename
    artifact_a, artifact_b, datetime_a, datetime_b = scm.get_revision_info(
        repo_path, kicad_project_dir, info_filename,
        commit_a, commit_b, page=not include_board,
    )
    commit_datetimes = datetime_a + " " + datetime_b
    output_dir1, output_dir2 = artifact_a, artifact_b

    if include_schematic:
        scm.get_pages(
            kicad_sch_path, repo_path, kicad_project_dir, schematic_filename,
            artifact_a, artifact_b, datetime_a, datetime_b,
        )

    if include_board:
        scm.get_boards(
            kicad_pcb_path, repo_path, kicad_project_dir, board_filename,
            artifact_a, artifact_b, datetime_a, datetime_b,
        )

    if include_board:
        pcb_to_svg(
            kicad_pcb_path, repo_path, kicad_project_dir, board_filename,
            commit_a, commit_b, args.frame, args.numbers,
            output_dir1=output_dir1, output_dir2=output_dir2,
        )
    if include_schematic:
        sch_to_svg(
            kicad_sch_path, repo_path, kicad_project_dir, schematic_filename,
            commit_a, commit_b, args.frame, args.numbers,
            output_dir1=output_dir1, output_dir2=output_dir2,
        )

    generate_assets(repo_path, kicad_project_dir, board_filename, output_dir1, output_dir2)

    differences_found = assemble_html(
        kicad_pcb_path, repo_path, kicad_project_dir, board_filename,
        output_dir1, output_dir2, commit_datetimes,
        schematic_filename=schematic_filename,
    )

    if not args.webserver_disable:
        start_server = differences_found or cli_prompt.ask_yes_no(
            "\nNo differences found. Start the webserver anyway?"
        )

        if not start_server:
            print("")
            print("No differences found; not starting the webserver.")
            print(
                "Open {path} to review the generated pages.".format(
                    path=os.path.join(settings.output_dir, settings.web_dir, "index.html")
                )
            )
        else:
            try:
                start_web_server(
                    args.port,
                    kicad_project_dir,
                    open_browser=not args.no_browser,
                    idle_timeout=args.shutdown_when_idle,
                )
            except OSError as error:
                # A bare except would also swallow the SystemExit raised by
                # signal_handler on Ctrl+C and misreport it as a port conflict.
                if error.errno == errno.EADDRINUSE:
                    print("\nPort {} already in use.".format(args.port))
                    print("Kill previews server or change the port with '-p PORT_NUMBER'")
                else:
                    raise
