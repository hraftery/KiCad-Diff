"""Tests for the KiCad PCM package builder (kicad/pcm/build_pcm.py).

Covers the staged package tree, clean exclusions, embedded and repository
metadata, ZIP layout/hash/sizes and the command-line entry point.
"""

import datetime
import hashlib
import importlib.util
import json
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import zipfile

import pytest

from pcm_schema import SCHEMAS, SchemaError, validate


REPO_ROOT = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = REPO_ROOT / "kicad" / "pcm" / "build_pcm.py"
IDENTIFIER = "com.github.hraftery.KiCad-Diff2"
DEFAULT_PACKAGES_URL = (
    "https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/"
    "docs/pcm/packages.json"
)
DEFAULT_REPOSITORY_URL = (
    "https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/"
    "docs/pcm/repository.json"
)


def _assert_v1_and_v2_compatible(repository, packages):
    for schema_name in sorted(SCHEMAS):
        validate(repository, schema_name, "Repository")
        validate(packages, schema_name, "PackageArray")


def _load_builder():
    spec = importlib.util.spec_from_file_location("kidiff_pcm_build", str(BUILD_SCRIPT))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = _load_builder()


def _package_version():
    init_path = str(REPO_ROOT / "kidiff" / "__init__.py")
    version = runpy.run_path(init_path)["__version__"]
    return version[1:] if version.startswith("v") else version


def _assert_png_dimensions(path, expected):
    data = Path(path).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert data[12:16] == b"IHDR"
    width, height = struct.unpack(">II", data[16:24])
    assert (width, height) == expected


def test_read_version_strips_leading_v(tmp_path):
    repo = tmp_path / "repo"
    package = repo / "kidiff"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text('__version__ = "v1.2.3"\n', encoding="utf-8")

    assert builder.read_version(repo) == "1.2.3"


def test_build_package_stages_clean_tree_and_versioned_zip(tmp_path):
    output_dir = tmp_path / "build"
    result = builder.build_package(repo_root=REPO_ROOT, output_dir=output_dir)
    version = _package_version()

    assert result["version"] == version
    assert result["identifier"] == IDENTIFIER

    staging = output_dir / "pcm"
    assert result["staging_dir"] == staging
    expected_files = (
        "metadata.json",
        "plugins/__init__.py",
        "plugins/kidiff_plugin.py",
        "plugins/kidiff.png",
        "plugins/kidiff/__init__.py",
        "plugins/kidiff/kidiff.py",
        "plugins/kidiff/project.py",
        "plugins/kidiff/launcher.py",
        "plugins/kidiff/settings.py",
        "plugins/kidiff/assets/triptych.js",
        "plugins/kidiff/assets/shutdown.js",
        "plugins/kidiff/assets/index_header.html",
        "resources/icon.png",
    )
    for relative in expected_files:
        assert (staging / relative).is_file(), relative

    _assert_png_dimensions(staging / "resources" / "icon.png", (64, 64))
    _assert_png_dimensions(staging / "plugins" / "kidiff.png", (24, 24))

    staged_entries = [p.relative_to(staging).as_posix() for p in staging.rglob("*")]
    for entry in staged_entries:
        assert "__pycache__" not in entry
        assert not entry.endswith(".pyc")
        assert not entry.endswith(".DS_Store")
        assert ".pytest_cache" not in entry
        assert ".kidiff" not in entry

    zip_path = output_dir / "{}_v{}.zip".format(IDENTIFIER, version)
    assert result["zip_path"] == zip_path
    assert zip_path.is_file()
    assert version in zip_path.name

    with zipfile.ZipFile(str(zip_path)) as archive:
        names = archive.namelist()
        assert "metadata.json" in names
        assert "plugins/__init__.py" in names
        assert "plugins/kidiff_plugin.py" in names
        assert "plugins/kidiff.png" in names
        assert "plugins/kidiff/__init__.py" in names
        assert "plugins/kidiff/kidiff.py" in names
        assert "resources/icon.png" in names
        assert all("\\" not in name for name in names)
        assert not any(name.startswith("pcm/") for name in names)
        assert not any("__pycache__" in name or name.endswith(".pyc") for name in names)
        assert not any(name.endswith(".DS_Store") for name in names)

        embedded = json.loads(archive.read("metadata.json").decode("utf-8"))
        archived_icon = archive.read("resources/icon.png")
        staged_icon = (staging / "resources" / "icon.png").read_bytes()
        assert archived_icon == staged_icon

    staged_metadata = json.loads((staging / "metadata.json").read_text(encoding="utf-8"))
    assert embedded == staged_metadata

    assert embedded["$schema"] == "https://go.kicad.org/pcm/schemas/v2"
    assert embedded["identifier"] == IDENTIFIER
    assert embedded["name"] == "KiCad Diff 2"
    assert embedded["type"] == "plugin"
    assert embedded["license"] == "MIT"
    assert embedded["author"]["name"]
    assert embedded["resources"]["homepage"] == "https://github.com/hraftery/KiCad-Diff"
    assert len(embedded["versions"]) == 1

    version_entry = embedded["versions"][0]
    assert version_entry["version"] == version
    assert version_entry["status"] == "development"
    assert version_entry["kicad_version"] == "7.0"
    assert version_entry["kicad_version_max"] == "10.0"
    assert version_entry["runtime"] == "swig"
    assert "platforms" in version_entry
    assert not any(
        key == "install_size" or key.startswith("download_")
        for key in version_entry
    )


def test_repository_metadata_has_valid_hash_url_and_sizes(tmp_path):
    output_dir = tmp_path / "build"
    result = builder.build_package(
        repo_root=REPO_ROOT,
        output_dir=output_dir,
        download_url="https://example.com/releases/kidiff.zip",
    )
    version = result["version"]
    zip_path = result["zip_path"]

    actual_sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    actual_download_size = zip_path.stat().st_size
    with zipfile.ZipFile(str(zip_path)) as archive:
        actual_install_size = sum(info.file_size for info in archive.infolist())

    assert result["download_sha256"] == actual_sha
    assert len(actual_sha) == 64
    assert all(character in "0123456789abcdef" for character in actual_sha)
    assert result["download_size"] == actual_download_size
    assert result["install_size"] == actual_install_size

    packages_path = output_dir / "packages.json"
    repository_path = output_dir / "repository.json"
    metadata_path = output_dir / IDENTIFIER / "metadata.json"
    assert result["packages_path"] == packages_path
    assert result["repository_path"] == repository_path
    assert result["repository_metadata_path"] == metadata_path

    packages_data = json.loads(packages_path.read_text(encoding="utf-8"))
    repository_data = json.loads(repository_path.read_text(encoding="utf-8"))
    assert repository_data["packages"]["sha256"] == hashlib.sha256(
        packages_path.read_bytes()
    ).hexdigest()
    assert repository_data["packages"]["url"] == DEFAULT_PACKAGES_URL
    assert len(packages_data["packages"]) == 1
    package_from_list = packages_data["packages"][0]
    package_from_file = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert package_from_list == package_from_file
    assert package_from_list == result["repository_metadata"]

    repo_entry = package_from_list["versions"][0]
    assert package_from_list["identifier"] == IDENTIFIER
    assert repo_entry["version"] == version
    assert repo_entry["download_url"] == "https://example.com/releases/kidiff.zip"
    assert repo_entry["download_sha256"] == actual_sha
    assert repo_entry["download_size"] == actual_download_size
    assert repo_entry["install_size"] == actual_install_size

    # Default URL points at the GitHub release asset for this version and name.
    default_result = builder.build_package(repo_root=REPO_ROOT, output_dir=tmp_path / "default")
    default_entry = default_result["repository_metadata"]["versions"][0]
    assert default_entry["download_url"] == (
        "https://github.com/hraftery/KiCad-Diff/releases/download/v{version}/{name}".format(
            version=version, name=zip_path.name
        )
    )


def test_repository_descriptor_is_compatible_with_kicad_7_through_10(tmp_path):
    output_dir = tmp_path / "build"
    update_time = datetime.datetime(
        2026, 12, 30, 11, 1, 55, tzinfo=datetime.timezone.utc
    )
    result = builder.build_package(
        repo_root=REPO_ROOT,
        output_dir=output_dir,
        packages_url="https://example.com/docs/pcm/packages.json",
        update_time=update_time,
    )

    repository_path = output_dir / "repository.json"
    packages_path = output_dir / "packages.json"
    assert result["repository_path"] == repository_path
    repository_data = json.loads(repository_path.read_text(encoding="utf-8"))
    packages_data = json.loads(packages_path.read_text(encoding="utf-8"))

    assert repository_data == result["repository_descriptor"]
    assert repository_data["$schema"] == (
        "https://go.kicad.org/pcm/schemas/v2#/definitions/Repository"
    )
    assert repository_data["schema_version"] == 2
    assert repository_data["name"] == "KiCad-Diff"
    assert repository_data["maintainer"] == packages_data["packages"][0]["maintainer"]
    assert repository_data["packages"] == {
        "url": "https://example.com/docs/pcm/packages.json",
        "sha256": hashlib.sha256(packages_path.read_bytes()).hexdigest(),
        "update_timestamp": 1798628515,
        "update_time_utc": "2026-12-30 11:01:55",
    }
    assert packages_data["packages"][0]["type"] == "plugin"
    assert packages_data["packages"][0]["license"] == "MIT"

    _assert_v1_and_v2_compatible(repository_data, packages_data)


def test_pcm_schema_validation_rejects_broken_metadata(tmp_path):
    result = builder.build_package(repo_root=REPO_ROOT, output_dir=tmp_path / "build")
    repository_data = json.loads(result["repository_path"].read_text(encoding="utf-8"))
    packages_data = json.loads(result["packages_path"].read_text(encoding="utf-8"))
    _assert_v1_and_v2_compatible(repository_data, packages_data)

    # The original broken README URL served packages.json as the repository
    # descriptor; every KiCad release rejects that shape.
    for schema_name in sorted(SCHEMAS):
        with pytest.raises(SchemaError, match="required property 'name'"):
            validate(packages_data, schema_name, "Repository")

    broken_repository = json.loads(json.dumps(repository_data))
    del broken_repository["name"]
    with pytest.raises(SchemaError, match="required property 'name'"):
        validate(broken_repository, "v2", "Repository")

    broken_packages = json.loads(json.dumps(packages_data))
    broken_packages["packages"][0]["versions"][0]["kicad_version"] = "banana"
    with pytest.raises(SchemaError, match="kicad_version"):
        validate(broken_packages, "v1-legacy", "PackageArray")
    with pytest.raises(SchemaError, match="kicad_version"):
        validate(broken_packages, "v2", "PackageArray")

    wrong_type = json.loads(json.dumps(packages_data))
    wrong_type["packages"][0]["type"] = "fab"
    with pytest.raises(SchemaError, match="type"):
        validate(wrong_type, "v1-legacy", "PackageArray")


def test_committed_pcm_metadata_and_plugin_instructions_are_consistent():
    repository_dir = REPO_ROOT / "docs" / "pcm"
    repository_path = repository_dir / "repository.json"
    packages_path = repository_dir / "packages.json"
    repository = json.loads(repository_path.read_text(encoding="utf-8"))
    packages = json.loads(packages_path.read_text(encoding="utf-8"))

    assert repository["schema_version"] == 2
    assert repository["packages"]["url"] == DEFAULT_PACKAGES_URL
    assert repository["packages"]["sha256"] == hashlib.sha256(
        packages_path.read_bytes()
    ).hexdigest()
    _assert_v1_and_v2_compatible(repository, packages)

    for relative in ("README.md", "docs/plugin.md"):
        instructions = (REPO_ROOT / relative).read_text(encoding="utf-8")
        assert DEFAULT_REPOSITORY_URL in instructions
        assert DEFAULT_PACKAGES_URL not in instructions


def test_rebuild_is_deterministic_and_removes_stale_staged_files(tmp_path):
    output_dir = tmp_path / "build"
    staging = output_dir / "pcm"
    stale = staging / "plugins" / "stale.py"
    stale.parent.mkdir(parents=True)
    stale.write_text("stale", encoding="utf-8")

    first = builder.build_package(repo_root=REPO_ROOT, output_dir=output_dir)
    assert not stale.exists()

    second = builder.build_package(repo_root=REPO_ROOT, output_dir=output_dir)
    assert first["download_sha256"] == second["download_sha256"]
    assert first["download_size"] == second["download_size"]
    assert first["install_size"] == second["install_size"]


def _make_minimal_repo(root, version="v9.8.7"):
    (root / "kidiff").mkdir(parents=True)
    (root / "kidiff" / "__init__.py").write_text(
        '__version__ = "{}"\n'.format(version), encoding="utf-8"
    )
    (root / "kidiff" / "kidiff.py").write_text("# cli\n", encoding="utf-8")
    (root / "kidiff" / "launcher.py").write_text("# launcher\n", encoding="utf-8")
    (root / "kidiff" / "assets").mkdir()
    (root / "kidiff" / "assets" / "__init__.py").write_text("", encoding="utf-8")
    (root / "kidiff" / "assets" / "keep.js").write_text("var keep = 1;\n", encoding="utf-8")

    # Cache, bytecode and generated output that must not be staged.
    (root / "kidiff" / "__pycache__").mkdir()
    (root / "kidiff" / "__pycache__" / "kidiff.cpython-313.pyc").write_bytes(b"cache")
    (root / "kidiff" / "assets" / "__pycache__").mkdir()
    (root / "kidiff" / "assets" / "__pycache__" / "html_data.cpython-313.pyc").write_bytes(b"cache")
    (root / "kidiff" / "assets" / "drop.pyc").write_bytes(b"bytecode")
    (root / "kidiff" / "assets" / ".DS_Store").write_bytes(b"mac")
    (root / "kidiff" / ".pytest_cache" / "v").mkdir(parents=True)
    (root / "kidiff" / ".pytest_cache" / "v" / "nodeids").write_text("[]", encoding="utf-8")
    (root / "kidiff" / ".kidiff" / "web").mkdir(parents=True)
    (root / "kidiff" / ".kidiff" / "web" / "index.html").write_text("old", encoding="utf-8")

    plugin = root / "kicad" / "plugin"
    plugin.mkdir(parents=True)
    (plugin / "__init__.py").write_text("", encoding="utf-8")
    (plugin / "kidiff_plugin.py").write_text("", encoding="utf-8")
    shutil.copy2(
        str(REPO_ROOT / "kicad" / "plugin" / "kidiff.png"),
        str(plugin / "kidiff.png"),
    )

    pcm = root / "kicad" / "pcm"
    pcm.mkdir(parents=True)
    shutil.copy2(
        str(REPO_ROOT / "kicad" / "pcm" / "metadata.json"),
        str(pcm / "metadata.json"),
    )
    shutil.copy2(
        str(REPO_ROOT / "kicad" / "pcm" / "icon.png"),
        str(pcm / "icon.png"),
    )


def test_staging_excludes_caches_bytecode_and_generated_output(tmp_path):
    repo = tmp_path / "repo"
    _make_minimal_repo(repo)
    output_dir = repo / "build"

    result = builder.build_package(repo_root=repo, output_dir=output_dir)

    assert result["version"] == "9.8.7"
    staging = output_dir / "pcm"
    staged = [p.relative_to(staging).as_posix() for p in staging.rglob("*") if p.is_file()]
    assert "plugins/kidiff/assets/keep.js" in staged
    assert "plugins/kidiff/kidiff.py" in staged
    assert "plugins/kidiff/launcher.py" in staged
    for entry in staged:
        assert "__pycache__" not in entry
        assert ".pytest_cache" not in entry
        assert ".kidiff" not in entry
        assert not entry.endswith(".pyc")
        assert not entry.endswith(".DS_Store")

    assert result["zip_path"].name == "{}_v9.8.7.zip".format(IDENTIFIER)
    with zipfile.ZipFile(str(result["zip_path"])) as archive:
        names = archive.namelist()
        assert "plugins/kidiff/assets/keep.js" in names
        assert not any("__pycache__" in name or name.endswith(".pyc") for name in names)


def test_builder_rejects_non_64x64_catalog_icon(tmp_path):
    repo = tmp_path / "repo"
    _make_minimal_repo(repo)
    shutil.copy2(
        str(REPO_ROOT / "kicad" / "plugin" / "kidiff.png"),
        str(repo / "kicad" / "pcm" / "icon.png"),
    )

    with pytest.raises(builder.BuildError, match="64x64"):
        builder.build_package(repo_root=repo, output_dir=repo / "build")


def test_cli_entry_point_builds_requested_output_dir(tmp_path):
    output_dir = tmp_path / "out"
    version = _package_version()

    completed = subprocess.run(
        [
            sys.executable,
            str(BUILD_SCRIPT),
            "--output-dir",
            str(output_dir),
            "--download-url",
            "https://example.com/kidiff.zip",
            "--packages-url",
            "https://example.com/packages.json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    assert "PCM build failed" not in completed.stderr
    assert (output_dir / "pcm" / "metadata.json").is_file()
    assert (output_dir / "{}_v{}.zip".format(IDENTIFIER, version)).is_file()
    repo_meta = json.loads(
        (output_dir / IDENTIFIER / "metadata.json").read_text(encoding="utf-8")
    )
    assert repo_meta["versions"][0]["download_url"] == "https://example.com/kidiff.zip"
    assert repo_meta["versions"][0]["version"] == version
    repository = json.loads(
        (output_dir / "repository.json").read_text(encoding="utf-8")
    )
    assert repository["packages"]["url"] == "https://example.com/packages.json"
