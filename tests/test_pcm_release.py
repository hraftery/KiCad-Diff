"""Tests for the release PCM staging helper (release/helpers/stage_release_pcm.py)."""

import hashlib
import importlib.util
import json
from pathlib import Path
import runpy
import subprocess
import sys
import zipfile

from pcm_schema import SCHEMAS, validate


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "release" / "helpers" / "stage_release_pcm.py"
IDENTIFIER = "com.github.hraftery.KiCad-Diff2"


def _load_module():
    spec = importlib.util.spec_from_file_location("stage_release_pcm", str(SCRIPT))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _package_version():
    init_path = str(REPO_ROOT / "kidiff" / "__init__.py")
    version = runpy.run_path(init_path)["__version__"]
    return version[1:] if version.startswith("v") else version


def test_stage_release_pcm_builds_archive_and_publishes_metadata(tmp_path):
    helper = _load_module()
    output_dir = tmp_path / "build"
    repository_dir = tmp_path / "docs" / "pcm"

    result = helper.stage_release_pcm(
        repo_root=REPO_ROOT,
        output_dir=output_dir,
        repository_dir=repository_dir,
    )
    version = _package_version()

    assert result["version"] == version
    zip_path = output_dir / "{}_v{}.zip".format(IDENTIFIER, version)
    assert result["zip_path"] == zip_path
    assert zip_path.is_file()
    assert result["published_packages_path"] == repository_dir / "packages.json"
    assert result["published_repository_path"] == repository_dir / "repository.json"
    assert result["published_metadata_path"] == (
        repository_dir / IDENTIFIER / "metadata.json"
    )

    packages = json.loads(
        result["published_packages_path"].read_text(encoding="utf-8")
    )
    repository = json.loads(
        result["published_repository_path"].read_text(encoding="utf-8")
    )
    metadata = json.loads(
        result["published_metadata_path"].read_text(encoding="utf-8")
    )
    assert packages["packages"] == [metadata]
    assert metadata == result["repository_metadata"]
    assert repository == result["repository_descriptor"]
    assert repository["packages"]["url"] == (
        "https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/"
        "docs/pcm/packages.json"
    )
    assert repository["packages"]["sha256"] == hashlib.sha256(
        result["published_packages_path"].read_bytes()
    ).hexdigest()
    for schema_name in sorted(SCHEMAS):
        validate(repository, schema_name, "Repository")
        validate(packages, schema_name, "PackageArray")

    entry = metadata["versions"][0]
    assert metadata["identifier"] == IDENTIFIER
    assert entry["version"] == version
    assert entry["download_url"] == (
        "https://github.com/hraftery/KiCad-Diff/releases/download/"
        "v{version}/{name}".format(version=version, name=zip_path.name)
    )
    assert entry["download_sha256"] == hashlib.sha256(
        zip_path.read_bytes()
    ).hexdigest()
    assert entry["download_size"] == zip_path.stat().st_size
    with zipfile.ZipFile(str(zip_path)) as archive:
        assert entry["install_size"] == sum(
            info.file_size for info in archive.infolist()
        )
        embedded = json.loads(archive.read("metadata.json").decode("utf-8"))
    assert embedded["versions"][0]["version"] == version
    assert not any(
        key == "install_size" or key.startswith("download_")
        for key in embedded["versions"][0]
    )


def test_stage_release_pcm_replaces_stale_metadata(tmp_path):
    helper = _load_module()
    repository_dir = tmp_path / "docs" / "pcm"
    stale = repository_dir / IDENTIFIER / "stale.json"
    stale.parent.mkdir(parents=True)
    stale.write_text("stale", encoding="utf-8")

    result = helper.stage_release_pcm(
        repo_root=REPO_ROOT,
        output_dir=tmp_path / "build",
        repository_dir=repository_dir,
    )

    assert not stale.exists()
    assert result["published_repository_path"].is_file()
    assert result["published_packages_path"].is_file()
    assert result["published_metadata_path"].is_file()


def test_stage_release_pcm_cli_prints_zip_path_and_honours_download_url(tmp_path):
    output_dir = tmp_path / "build"
    repository_dir = tmp_path / "docs" / "pcm"
    completed = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--output-dir",
            str(output_dir),
            "--repository-dir",
            str(repository_dir),
            "--download-url",
            "https://example.com/kidiff.zip",
            "--print-zip-path",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=True,
    )
    version = _package_version()
    zip_path = output_dir / "{}_v{}.zip".format(IDENTIFIER, version)

    assert completed.stdout.strip() == str(zip_path)
    assert zip_path.is_file()
    metadata = json.loads(
        (repository_dir / IDENTIFIER / "metadata.json").read_text(encoding="utf-8")
    )
    assert metadata["versions"][0]["download_url"] == "https://example.com/kidiff.zip"
    assert metadata["versions"][0]["version"] == version
