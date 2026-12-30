#!/usr/bin/env python3
"""Build the PCM package for a release and stage its repository metadata.

The release script calls this after updating ``kidiff/__init__.py``, so the
archive version always comes from that file (via the PCM builder). The archive
is built under ``build/`` (gitignored) and the repository metadata files
(``repository.json``, ``packages.json`` and ``<identifier>/metadata.json``) are
copied into ``docs/pcm/`` so they are committed with the release and served
from a stable raw GitHub URL.

Usage:
  stage_release_pcm.py [--output-dir DIR] [--repository-dir DIR]
                       [--download-url URL] [--print-zip-path]
"""

import argparse
import importlib.util
from pathlib import Path
import shutil
import sys


REPO_ROOT = Path(__file__).resolve().parents[2]
REPOSITORY_DIR = Path("docs") / "pcm"


def load_builder(repo_root=REPO_ROOT):
    """Load ``kicad/pcm/build_pcm.py`` from the given repository root."""

    script = Path(repo_root) / "kicad" / "pcm" / "build_pcm.py"
    spec = importlib.util.spec_from_file_location(
        "kidiff_pcm_build_release", str(script)
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("Cannot load PCM builder from {}".format(script))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stage_release_pcm(
    repo_root=REPO_ROOT,
    output_dir=None,
    repository_dir=None,
    download_url=None,
    packages_url=None,
):
    """Build the release PCM archive and publish its repository metadata.

    Returns the builder result extended with the staged repository metadata
    paths. The version is read from ``kidiff/__init__.py`` by the builder.
    """

    repo_root = Path(repo_root).resolve()
    builder = load_builder(repo_root)
    result = builder.build_package(
        repo_root=repo_root,
        output_dir=output_dir,
        download_url=download_url,
        packages_url=packages_url,
    )

    if repository_dir is None:
        repository_dir = repo_root / REPOSITORY_DIR
    else:
        repository_dir = Path(repository_dir)
        if not repository_dir.is_absolute():
            repository_dir = (repo_root / repository_dir).resolve()

    repository_dir.mkdir(parents=True, exist_ok=True)

    # Replace only our generated metadata so the staged directory has no stale
    # package entries while leaving anything else an operator put there alone.
    identifier_dir = repository_dir / result["identifier"]
    if identifier_dir.exists():
        shutil.rmtree(str(identifier_dir))
    identifier_dir.mkdir(parents=True, exist_ok=True)

    packages_path = repository_dir / "packages.json"
    shutil.copy2(str(result["packages_path"]), str(packages_path))
    repository_path = repository_dir / "repository.json"
    shutil.copy2(str(result["repository_path"]), str(repository_path))
    repository_metadata_path = identifier_dir / "metadata.json"
    shutil.copy2(
        str(result["repository_metadata_path"]), str(repository_metadata_path)
    )

    staged = dict(result)
    staged["repository_dir"] = repository_dir
    staged["published_packages_path"] = packages_path
    staged["published_repository_path"] = repository_path
    staged["published_metadata_path"] = repository_metadata_path
    return staged


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Build the release PCM archive and stage repository metadata."
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Directory for the staged tree and archive (default: <repo>/build)",
    )
    parser.add_argument(
        "--repository-dir",
        default=None,
        help="Directory for published repository metadata (default: <repo>/docs/pcm)",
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
        "--packages-url",
        default=None,
        help=(
            "URL recorded in repository.json for packages.json (default: the "
            "GitHub raw URL for docs/pcm/packages.json)"
        ),
    )
    parser.add_argument(
        "--print-zip-path",
        action="store_true",
        help="Print only the absolute path of the built ZIP archive",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    try:
        result = stage_release_pcm(
            repo_root=REPO_ROOT,
            output_dir=args.output_dir,
            repository_dir=args.repository_dir,
            download_url=args.download_url,
            packages_url=args.packages_url,
        )
    except Exception as error:
        print("PCM release staging failed: {}".format(error), file=sys.stderr)
        return 1

    if args.print_zip_path:
        print(result["zip_path"])
        return 0

    print("Package archive:        {}".format(result["zip_path"]))
    print("Version:                {}".format(result["version"]))
    print("Download URL:           {}".format(result["download_url"]))
    print("SHA-256:                {}".format(result["download_sha256"]))
    print("Download size (bytes):  {}".format(result["download_size"]))
    print("Install size (bytes):   {}".format(result["install_size"]))
    print("Repository descriptor:  {}".format(result["published_repository_path"]))
    print("Repository packages:    {}".format(result["published_packages_path"]))
    print("Repository metadata:    {}".format(result["published_metadata_path"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
