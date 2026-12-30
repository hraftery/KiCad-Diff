#!/usr/bin/env python3
"""Build the KiCad Plugin and Content Manager (PCM) package for KiCad-Diff.

The builder uses only the Python standard library and is cross-platform.  It
stages a clean package tree under ``build/pcm/``, embeds ``metadata.json``
without repository-only download fields, creates a versioned ZIP archive, and
writes the separate repository metadata files that carry the archive's
download URL, SHA-256, download size and install size.  It also writes the
``repository.json`` descriptor that KiCad's PCM fetches from the repository
URL and which points at the generated ``packages.json``.

Usage:
    python3 kicad/pcm/build_pcm.py
    python3 kicad/pcm/build_pcm.py --output-dir /tmp/kidiff-build
    python3 kicad/pcm/build_pcm.py --download-url https://example.com/pkg.zip
"""

import argparse
import copy
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import zipfile


SCHEMA_V2 = "https://go.kicad.org/pcm/schemas/v2"
SCHEMA_V2_REPOSITORY = SCHEMA_V2 + "#/definitions/Repository"
PACKAGE_IDENTIFIER = "com.github.hraftery.KiCad-Diff2"
GITHUB_REPO = "hraftery/KiCad-Diff"
REPOSITORY_NAME = "KiCad-Diff"
DEFAULT_PACKAGES_URL = (
    "https://raw.githubusercontent.com/{}/master/docs/pcm/packages.json".format(GITHUB_REPO)
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT_DIR = REPO_ROOT / "build"
PACKAGE_STAGING_NAME = "pcm"
VERSION_FILE = Path("kidiff") / "__init__.py"
PLUGIN_SOURCE_DIR = Path("kicad") / "plugin"
PACKAGE_SOURCE_DIR = Path("kidiff")
METADATA_TEMPLATE = Path("kicad") / "pcm" / "metadata.json"
CATALOG_ICON = Path("kicad") / "pcm" / "icon.png"

REQUIRED_PLUGIN_FILES = (
    Path("__init__.py"),
    Path("kidiff_plugin.py"),
    Path("kidiff.png"),
)
REQUIRED_STAGED_FILES = (
    Path("metadata.json"),
    Path("plugins") / "__init__.py",
    Path("plugins") / "kidiff_plugin.py",
    Path("plugins") / "kidiff.png",
    Path("plugins") / "kidiff" / "__init__.py",
    Path("plugins") / "kidiff" / "kidiff.py",
    Path("plugins") / "kidiff" / "launcher.py",
    Path("resources") / "icon.png",
)

# Repository-only fields belong in the repository metadata, never in the
# metadata.json embedded in the package archive.
REPOSITORY_ONLY_VERSION_KEYS = (
    "download_url",
    "download_sha256",
    "download_size",
    "install_size",
)

EXCLUDED_DIR_NAMES = frozenset((
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".git",
    ".kidiff",
    ".tox",
    "node_modules",
))
EXCLUDED_FILE_NAMES = frozenset((
    ".DS_Store",
    "Thumbs.db",
))
EXCLUDED_FILE_SUFFIXES = (
    ".pyc",
    ".pyo",
    ".tmp",
    ".swp",
)

_VERSION_PATTERN = re.compile(
    r"""^\s*__version__\s*=\s*(['"])(?P<version>[^'"]+)\1""",
    re.MULTILINE,
)


class BuildError(RuntimeError):
    """Raised when the PCM package cannot be built."""


def read_version(repo_root=REPO_ROOT):
    """Return the package version from ``kidiff/__init__.py`` without a leading ``v``."""

    version_file = Path(repo_root) / VERSION_FILE
    try:
        text = version_file.read_text(encoding="utf-8")
    except OSError as error:
        raise BuildError("Cannot read version file {}: {}".format(version_file, error))

    match = _VERSION_PATTERN.search(text)
    if not match:
        raise BuildError("No __version__ assignment found in {}".format(version_file))

    version = match.group("version").strip()
    if version.startswith("v"):
        version = version[1:]
    if not version:
        raise BuildError("Empty package version in {}".format(version_file))
    return version


def load_metadata_template(repo_root=REPO_ROOT):
    """Load the static schema v2 package metadata template."""

    metadata_file = Path(repo_root) / METADATA_TEMPLATE
    try:
        data = json.loads(metadata_file.read_text(encoding="utf-8"))
    except OSError as error:
        raise BuildError("Cannot read metadata template {}: {}".format(metadata_file, error))
    except ValueError as error:
        raise BuildError("Invalid JSON in {}: {}".format(metadata_file, error))

    if not isinstance(data, dict):
        raise BuildError("Metadata template {} must be a JSON object".format(metadata_file))
    if not isinstance(data.get("versions"), list) or not data["versions"]:
        raise BuildError(
            "Metadata template {} must contain at least one version entry".format(metadata_file)
        )
    return data


def _strip_repository_only_fields(version_entry):
    stripped = {}
    for key, value in version_entry.items():
        if key in REPOSITORY_ONLY_VERSION_KEYS or key.startswith("download_"):
            continue
        stripped[key] = copy.deepcopy(value)
    return stripped


def build_embedded_metadata(template, version):
    """Return archive-embedded metadata with one version entry and no download fields."""

    metadata = copy.deepcopy(template)
    metadata["$schema"] = SCHEMA_V2
    metadata["identifier"] = PACKAGE_IDENTIFIER

    version_entry = _strip_repository_only_fields(metadata["versions"][0])
    version_entry["version"] = version
    metadata["versions"] = [version_entry]

    for required in ("name", "description", "description_full", "type", "author", "license", "resources"):
        if not metadata.get(required):
            raise BuildError(
                "Metadata template is missing required PCM v2 field {!r}".format(required)
            )
    return metadata


def build_repository_metadata(
    embedded_metadata,
    download_url,
    download_sha256,
    download_size,
    install_size,
):
    """Return a copy of package metadata with repository download fields populated."""

    metadata = copy.deepcopy(embedded_metadata)
    version_entry = metadata["versions"][0]
    version_entry["download_url"] = download_url
    version_entry["download_sha256"] = download_sha256
    version_entry["download_size"] = int(download_size)
    version_entry["install_size"] = int(install_size)
    return metadata


def build_repository_descriptor(
    package_metadata,
    packages_url,
    packages_sha256,
    update_time=None,
):
    """Return the PCM repository descriptor that points at ``packages.json``.

    ``schema_version`` 2 selects the v2 schema in KiCad 10+.  KiCad 7-9 ignore
    that field and validate the same descriptor and package list against their
    bundled v1 schema, so both documents are kept valid under v1 and v2.
    """

    if update_time is None:
        update_time = datetime.datetime.now(datetime.timezone.utc)
    update_time = update_time.replace(microsecond=0)

    descriptor = {
        "$schema": SCHEMA_V2_REPOSITORY,
        "name": REPOSITORY_NAME,
        "packages": {
            "url": packages_url,
            "sha256": packages_sha256,
            "update_timestamp": int(update_time.timestamp()),
            "update_time_utc": update_time.strftime("%Y-%m-%d %H:%M:%S"),
        },
        "schema_version": 2,
    }
    if package_metadata.get("maintainer"):
        descriptor["maintainer"] = copy.deepcopy(package_metadata["maintainer"])
    return descriptor


def _should_exclude_dir(name):
    return name in EXCLUDED_DIR_NAMES


def _should_exclude_file(name):
    if name in EXCLUDED_FILE_NAMES:
        return True
    return any(name.endswith(suffix) for suffix in EXCLUDED_FILE_SUFFIXES)


def _copy_tree(source_dir, destination_dir):
    """Copy a directory tree excluding caches, bytecode and generated output."""

    source_dir = Path(source_dir)
    destination_dir = Path(destination_dir)
    if not source_dir.is_dir():
        raise BuildError("Source directory does not exist: {}".format(source_dir))

    destination_dir.mkdir(parents=True, exist_ok=True)
    for current_root, dir_names, file_names in os.walk(str(source_dir)):
        dir_names[:] = sorted(name for name in dir_names if not _should_exclude_dir(name))
        current_path = Path(current_root)
        relative = current_path.relative_to(source_dir)
        target_dir = destination_dir / relative
        target_dir.mkdir(parents=True, exist_ok=True)

        for file_name in sorted(file_names):
            if _should_exclude_file(file_name):
                continue
            source_file = current_path / file_name
            if not source_file.is_file():
                continue
            shutil.copy2(str(source_file), str(target_dir / file_name))


def png_dimensions(path):
    """Return ``(width, height)`` from a PNG file's IHDR chunk."""

    try:
        with open(str(path), "rb") as handle:
            header = handle.read(24)
    except OSError as error:
        raise BuildError("Cannot read image {}: {}".format(path, error))

    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        raise BuildError("{} is not a PNG image".format(path))
    width = int.from_bytes(header[16:20], "big")
    height = int.from_bytes(header[20:24], "big")
    return width, height


def stage_package(repo_root=REPO_ROOT, staging_dir=None, version=None):
    """Build a clean staging tree and return details about it.

    The staged tree has ``metadata.json`` at its root, plugin sources under
    ``plugins/``, the bundled ``kidiff/`` package under ``plugins/kidiff/`` and
    the 64x64 catalog icon at ``resources/icon.png``.
    """

    repo_root = Path(repo_root).resolve()
    if version is None:
        version = read_version(repo_root)
    version = version[1:] if version.startswith("v") else version

    if staging_dir is None:
        staging_dir = repo_root / "build" / PACKAGE_STAGING_NAME
    staging_dir = Path(staging_dir)
    if not staging_dir.is_absolute():
        staging_dir = (repo_root / staging_dir).resolve()

    plugin_source = repo_root / PLUGIN_SOURCE_DIR
    for required in REQUIRED_PLUGIN_FILES:
        if not (plugin_source / required).is_file():
            raise BuildError("Missing plugin source file: {}".format(plugin_source / required))

    package_source = repo_root / PACKAGE_SOURCE_DIR
    if not (package_source / "__init__.py").is_file():
        raise BuildError("Missing kidiff package at {}".format(package_source))

    icon_source = repo_root / CATALOG_ICON
    if not icon_source.is_file():
        raise BuildError("Missing PCM catalog icon: {}".format(icon_source))
    width, height = png_dimensions(icon_source)
    if (width, height) != (64, 64):
        raise BuildError(
            "PCM catalog icon {} must be 64x64 pixels (found {}x{})".format(
                icon_source, width, height
            )
        )

    template = load_metadata_template(repo_root)
    metadata = build_embedded_metadata(template, version)

    if staging_dir.exists():
        shutil.rmtree(str(staging_dir))
    staging_dir.mkdir(parents=True, exist_ok=True)

    _copy_tree(plugin_source, staging_dir / "plugins")
    _copy_tree(package_source, staging_dir / "plugins" / "kidiff")

    resources_dir = staging_dir / "resources"
    resources_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(icon_source), str(resources_dir / "icon.png"))

    metadata_path = staging_dir / "metadata.json"
    metadata_path.write_text(json.dumps(metadata, indent=4) + "\n", encoding="utf-8")

    for required in REQUIRED_STAGED_FILES:
        if not (staging_dir / required).is_file():
            raise BuildError("Staged package is missing required file: {}".format(required))

    return {
        "repo_root": repo_root,
        "staging_dir": staging_dir,
        "version": version,
        "metadata": metadata,
        "metadata_path": metadata_path,
    }


def sha256_file(path):
    digest = hashlib.sha256()
    with open(str(path), "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_archive(staging_dir, zip_path):
    """Create a deterministic ZIP archive of ``staging_dir`` with files at root."""

    staging_dir = Path(staging_dir)
    zip_path = Path(zip_path)
    zip_path.parent.mkdir(parents=True, exist_ok=True)

    files = sorted(
        path for path in staging_dir.rglob("*") if path.is_file()
    )
    if not files:
        raise BuildError("Nothing to archive in {}".format(staging_dir))

    install_size = 0
    with zipfile.ZipFile(str(zip_path), "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for file_path in files:
            arcname = file_path.relative_to(staging_dir).as_posix()
            data = file_path.read_bytes()
            info = zipfile.ZipInfo(arcname, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = (0o644 & 0xFFFF) << 16
            archive.writestr(info, data)
            install_size += len(data)

    return {
        "zip_path": zip_path,
        "zip_name": zip_path.name,
        "download_sha256": sha256_file(zip_path),
        "download_size": zip_path.stat().st_size,
        "install_size": install_size,
    }


def build_package(
    repo_root=REPO_ROOT,
    output_dir=None,
    download_url=None,
    version=None,
    packages_url=None,
    update_time=None,
):
    """Build the staged tree, ZIP archive and repository metadata files.

    Output layout under ``output_dir`` (default ``<repo>/build``)::

        pcm/                                  # staged package tree
        <identifier>_v<version>.zip            # installable PCM archive
        repository.json                       # PCM repository descriptor
        packages.json                         # PCM v2 repository package list
        <identifier>/metadata.json            # package metadata with download_*
    """

    repo_root = Path(repo_root).resolve()
    if output_dir is None:
        output_dir = repo_root / "build"
    output_dir = Path(output_dir)
    if not output_dir.is_absolute():
        output_dir = (repo_root / output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    staging = stage_package(
        repo_root=repo_root,
        staging_dir=output_dir / PACKAGE_STAGING_NAME,
        version=version,
    )
    version = staging["version"]
    metadata = staging["metadata"]
    identifier = metadata["identifier"]

    zip_name = "{}_v{}.zip".format(identifier, version)
    zip_path = output_dir / zip_name
    archive = create_archive(staging["staging_dir"], zip_path)

    if download_url is None:
        download_url = "https://github.com/{}/releases/download/v{}/{}".format(
            GITHUB_REPO, version, zip_name
        )

    repository_metadata = build_repository_metadata(
        metadata,
        download_url=download_url,
        download_sha256=archive["download_sha256"],
        download_size=archive["download_size"],
        install_size=archive["install_size"],
    )

    packages_path = output_dir / "packages.json"
    packages_path.write_text(
        json.dumps(
            {
                "$schema": SCHEMA_V2,
                "packages": [repository_metadata],
            },
            indent=4,
        )
        + "\n",
        encoding="utf-8",
    )

    identifier_dir = output_dir / identifier
    identifier_dir.mkdir(parents=True, exist_ok=True)
    repository_metadata_path = identifier_dir / "metadata.json"
    repository_metadata_path.write_text(
        json.dumps(repository_metadata, indent=4) + "\n",
        encoding="utf-8",
    )

    if packages_url is None:
        packages_url = DEFAULT_PACKAGES_URL
    repository_descriptor = build_repository_descriptor(
        metadata,
        packages_url=packages_url,
        packages_sha256=sha256_file(packages_path),
        update_time=update_time,
    )
    repository_path = output_dir / "repository.json"
    repository_path.write_text(
        json.dumps(repository_descriptor, indent=4) + "\n",
        encoding="utf-8",
    )

    return {
        "version": version,
        "identifier": identifier,
        "staging_dir": staging["staging_dir"],
        "metadata_path": staging["metadata_path"],
        "metadata": metadata,
        "zip_path": zip_path,
        "download_url": download_url,
        "repository_metadata": repository_metadata,
        "repository_metadata_path": repository_metadata_path,
        "packages_path": packages_path,
        "packages_url": packages_url,
        "repository_descriptor": repository_descriptor,
        "repository_path": repository_path,
        **archive,
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Build the KiCad-Diff PCM package ZIP and metadata."
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Directory for the staged tree and archives (default: <repo>/build)",
    )
    parser.add_argument(
        "--download-url",
        default=None,
        help=(
            "Download URL to record in repository metadata (default: the "
            "GitHub release asset URL for this version)"
        ),
    )
    parser.add_argument(
        "--version",
        default=None,
        help="Override the package version (default: read from kidiff/__init__.py)",
    )
    parser.add_argument(
        "--packages-url",
        default=None,
        help=(
            "URL recorded in repository.json for packages.json (default: the "
            "GitHub raw URL for docs/pcm/packages.json)"
        ),
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    try:
        result = build_package(
            repo_root=REPO_ROOT,
            output_dir=args.output_dir,
            download_url=args.download_url,
            version=args.version,
            packages_url=args.packages_url,
        )
    except BuildError as error:
        print("PCM build failed: {}".format(error), file=sys.stderr)
        return 1

    print("Staged PCM tree:        {}".format(result["staging_dir"]))
    print("Package archive:        {}".format(result["zip_path"]))
    print("Version:                {}".format(result["version"]))
    print("SHA-256:                {}".format(result["download_sha256"]))
    print("Download size (bytes):  {}".format(result["download_size"]))
    print("Install size (bytes):   {}".format(result["install_size"]))
    print("Repository descriptor:  {}".format(result["repository_path"]))
    print("Repository packages:    {}".format(result["packages_path"]))
    print("Repository metadata:    {}".format(result["repository_metadata_path"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
