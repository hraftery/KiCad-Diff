#!/bin/bash

# Shared implementation for the bin/kidiff and bin/plot_kicad_pcb wrappers.
#
# Both wrappers are symlinks to this file; the invoked name selects the
# target script and the Python modules it requires.
#
# On macOS this selects KiCad's bundled Python, so doesn't need a system
# Python. On Linux it selects a Python that can import KiCad's pcbnew module
# (plus wxPython for kidiff). On Windows it looks for KiCad's installed Python
# under the Program Files locations.
#
# Keep the macOS app bundle path and Windows KiCad version list in sync with
# kidiff/tool_paths.py.

windows_kicad_versions=(10.0 9.0 8.0 7.0)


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

windows_env_value()
{
	printenv "$1" 2>/dev/null || true
}

windows_to_unix_path()
{
	local path="$1"
	local drive
	local rest
	
	if command -v cygpath >/dev/null 2>&1; then
		cygpath -u "${path}"
		return
	fi
	
	case "${path}" in
		[A-Za-z]:\\*|[A-Za-z]:/*)
			drive="$(printf '%s' "${path%%:*}" | tr '[:upper:]' '[:lower:]')"
			rest="${path#?:}"
			rest="${rest//\\//}"
			printf '/%s%s\n' "${drive}" "${rest}"
			;;
		*)
			printf '%s\n' "${path}"
			;;
	esac
}

find_kicad_python_windows()
{
	local program_files
	local program_files_x86
	local local_app_data
	local root
	local kicad_root
	local version
	local candidate
	local roots=()
	
	program_files="$(windows_env_value ProgramFiles)"
	[[ -n "${program_files}" ]] || program_files='C:\Program Files'
	program_files_x86="$(windows_env_value 'ProgramFiles(x86)')"
	[[ -n "${program_files_x86}" ]] || program_files_x86='C:\Program Files (x86)'
	
	roots=(
		"$(windows_to_unix_path "${program_files}")"
		"$(windows_to_unix_path "${program_files_x86}")"
	)
	
	local_app_data="$(windows_env_value LOCALAPPDATA)"
	if [[ -n "${local_app_data}" ]]; then
		roots+=("$(windows_to_unix_path "${local_app_data}")/Programs")
	fi
	
	for root in "${roots[@]}"; do
		kicad_root="${root%/}/KiCad"
		candidate="${kicad_root}/bin/python.exe"
		if [[ -f "${candidate}" ]]; then
			echo "${candidate}"
			return 0
		fi
		for version in "${windows_kicad_versions[@]}"; do
			candidate="${kicad_root}/${version}/bin/python.exe"
			if [[ -f "${candidate}" ]]; then
				echo "${candidate}"
				return 0
			fi
		done
	done
	
	return 1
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
		MINGW*|MSYS*|CYGWIN*)
			KIDIFF_PYTHON=$(find_kicad_python_windows)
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
			MINGW*|MSYS*|CYGWIN*)
				echo "KiCad's Python was not found under the Program Files KiCad locations." >&2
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
