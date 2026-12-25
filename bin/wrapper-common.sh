#!/bin/bash

# Shared implementation for the bin/kidiff and bin/plot_kicad_pcb wrappers.
#
# Both wrappers are symlinks to this file; the invoked name selects the
# target script and the Python modules it requires.
#
# On macOS this selects KiCad's bundled Python, so doesn't need a system
# Python. On Linux it selects a Python that can import KiCad's pcbnew module
# (plus wxPython for kidiff).


# Resolve the wrapper's real directory, following a chain of symlinks.
resolve_script_path()
{
	local script="$1"
	local script_dir
	
	[[ "${script}" = */* ]] || script="$(command -v -- "${script}")"
	while [[ -L "${script}" ]]; do
		script_dir="$(cd "$(dirname "${script}")" && pwd)"
		script="$(readlink "${script}")"
		[[ "${script}" = /* ]] || script="${script_dir}/${script}"
	done
	
	cd "$(dirname "${script}")" && pwd -P
}

SCRIPTPATH="$(resolve_script_path "$0")"

find_kicad_python_macos()
{
	local app
	local python
	
	if [[ -n "${KICAD_CUSTOM_PATH:-}" ]]; then
		app="${KICAD_CUSTOM_PATH%/}"
	else
		app="/Applications/KiCad/KiCad.app"
	fi
	
	python="${app}/Contents/Frameworks/Python.framework/Versions/Current/bin/python3"
	if [[ -x "${python}" ]]; then
		echo "${python}"
		return 0
	fi
	
	return 1
}

# True if $1 is an executable that can import the comma-separated modules in $2.
python_has_imports()
{
	[[ -n "$1" && -x "$1" ]] && "$1" -c "import $2" >/dev/null 2>&1
}

find_kicad_python_linux()
{
	local modules="$1"
	local env_python
	
	# Standard Linux distro packages of KiCad install the Python modules for
	# the distro's system interpreter. Check the standard location first in
	# case the user has a pyenv etc override.
	if python_has_imports /usr/bin/python3 "${modules}"; then
		echo /usr/bin/python3
		return 0
	fi
	
	# Fallback to trying the one found on PATH.
	env_python=$(command -v python3 2>/dev/null || true)
	if [[ "${env_python}" != "/usr/bin/python3" ]] && python_has_imports "${env_python}" "${modules}"; then
		echo "${env_python}"
		return 0
	fi
	
	return 1
}

# Set KIDIFF_PYTHON to an interpreter that can import the comma-separated
# modules in $1, setting up the platform-specific runtime environment first.
# Exit with a platform-specific error if none is found; $2 describes the
# requirement for the Linux error message.
select_kicad_python()
{
	local modules="$1"
	local description="$2"
	
	case "$(uname -s)" in
		Darwin)
			KIDIFF_PYTHON=$(find_kicad_python_macos)
			;;
		*)
			export LD_LIBRARY_PATH="/usr/lib/kicad/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"
			KIDIFF_PYTHON=$(find_kicad_python_linux "${modules}")
			;;
	esac
	
	if [[ -z "${KIDIFF_PYTHON}" ]]; then
		case "$(uname -s)" in
			Darwin)
				echo "KiCad's Python was not found. Install KiCad or set KICAD_CUSTOM_PATH to a KiCad .app bundle." >&2
				;;
			*)
				echo "Python 3 with ${description} was not found." >&2
				;;
		esac
		exit 1
	fi
}

# Prepend KiCad's binary directory for a macOS bundled interpreter so child
# processes can find kicad-cli and other KiCad tools.
add_kicad_bin_to_path()
{
	local kicad_app="${1%%/Contents/Frameworks/*}"
	local kicad_bin_dir="${kicad_app}/Contents/MacOS"
	
	if [[ -d "${kicad_bin_dir}" ]]; then
		export PATH="${kicad_bin_dir}:${PATH}"
	fi
}

wrapper_name="$(basename "$0")"

case "${wrapper_name}" in
	kidiff)
		modules="wx, pcbnew"
		description="wxPython and KiCad's pcbnew module"
		target="kidiff.py"
		;;
	plot_kicad_pcb)
		modules="pcbnew"
		description="KiCad's pcbnew module"
		target="plot_kicad_pcb.py"
		;;
	*)
		echo "Invoke this script as kidiff or plot_kicad_pcb." >&2
		exit 1
		;;
esac

select_kicad_python "${modules}" "${description}"

if [[ "${wrapper_name}" == "kidiff" && "$(uname -s)" == "Darwin" ]]; then
	add_kicad_bin_to_path "${KIDIFF_PYTHON}"
fi

exec "${KIDIFF_PYTHON}" "${SCRIPTPATH}/../kidiff/${target}" "$@"
