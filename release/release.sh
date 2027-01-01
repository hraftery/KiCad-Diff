#!/usr/bin/env bash
set -euo pipefail

#######################################################################################
# Releases in this repository are defined by a tag with the version number as its     #
# name and the release notes as its description. This script creates a new release.   #
# First it checks that master is clean and pushed, and that the last release          #
# workflow run was successful. It then:                                               #
#  1. prompts for the version bump and release notes                                  #
#  2. copies the latest check badges into docs/badges/                                #
#  3. updates kidiff/__init__.py and RELEASE_NOTES.md                                 #
#  4. builds the release PCM zip and stages repository metadata in kicad/pcm/         #
#     repository/ (repository.json, packages.json)                                    #
#  5. commits, tags and pushes the release commit                                     #
#  6. creates a GitHub release with the PCM zip attached                              #
# The result is a new commit with the version, badge, PCM metadata and release-note   #
# changes, plus an associated tag and GitHub release.                                 #
#######################################################################################

# Execute all commands from the repo root.
cd "$(dirname "$0")/.."

release_branch="master"

################
# Check branch #

current_branch=$(git symbolic-ref --short -q HEAD || true)
if [[ "$current_branch" != "$release_branch" ]]; then
  echo "Releases must be run from '$release_branch' (currently '${current_branch:-detached HEAD}')." >&2
  exit 1
fi

if [[ -n "$(git status --porcelain)" ]]; then
  echo "Working tree is not clean. Commit or stash changes before releasing." >&2
  exit 1
fi

# Make sure local master is in sync with the remote before testing.
git fetch origin "$release_branch" --quiet
local_sha=$(git rev-parse HEAD)
remote_sha=$(git rev-parse "origin/$release_branch")
if [[ "$local_sha" != "$remote_sha" ]]; then
  echo "Local $release_branch is not in sync with origin/$release_branch. Push or pull first." >&2
  exit 1
fi

###################################################
# Check the last release workflow run for success #

gh_available=1
if ! command -v gh >/dev/null 2>&1; then
  gh_available=0
fi

workflow_ok=0
if [[ "$gh_available" -eq 0 ]]; then
  echo "Warning: gh is not available; skipping the release workflow check." >&2
elif ! run_info=$(gh run list \
  --workflow release.yml \
  --branch "$release_branch" \
  --limit 1 \
  --json status,conclusion,url \
  --jq '.[0] // empty | [(.status // ""), (.conclusion // ""), (.url // "")] | join("|")' 2>&1); then
  echo "Warning: could not check the last release workflow run: $run_info" >&2
elif [[ -z "$run_info" ]]; then
  echo "Warning: no release workflow runs found for $release_branch." >&2
else
  IFS='|' read -r run_status run_conclusion run_url <<< "$run_info"
  if [[ "$run_status" == "completed" && "$run_conclusion" == "success" ]]; then
    workflow_ok=1
    if [[ -n "$run_url" ]]; then
      echo "Last release workflow run succeeded: $run_url"
    else
      echo "Last release workflow run succeeded."
    fi
  else
    echo "Warning: last release workflow run result is not success (status: $run_status, conclusion: ${run_conclusion:-none})." >&2
    if [[ -n "$run_url" ]]; then
      echo "See $run_url" >&2
    fi
  fi
fi

if [[ "$workflow_ok" -ne 1 ]]; then
  answer=""
  if [[ "$gh_available" -eq 0 ]]; then
    echo "Warning: without gh the GitHub release cannot be created automatically; its commands will be printed for you to run manually." >&2
    printf 'Continue release anyway? [y/N]: ' >&2
    read -r answer || true
  else
    read -rp "Continue release anyway? [y/N]: " answer || true
  fi
  if [[ ! "$answer" =~ ^[Yy]([Ee][Ss])?$ ]]; then
    echo "Aborted." >&2
    exit 1
  fi
fi

##################################
# Ask user for version bump type #

read -rp "Version bump (p/patch/m/minor/M/major) [patch]: " bump
if [[ "$bump" == "" || "$bump" == "p" ]]; then
  bump="patch"
elif [[ "$bump" == "m" ]]; then
  bump="minor"
elif [[ "$bump" == "M" ]]; then
  bump="major"
fi

if [[ "$bump" != "patch" && "$bump" != "minor" && "$bump" != "major" ]]; then
  echo "Invalid bump type: $bump" >&2
  exit 1
fi

################
# Bump version #

latest_tag=$(git describe --tags --abbrev=0 --match 'v[0-9]*' 2>/dev/null || echo "v0.0.0")
version_number="${latest_tag#v}"
if [[ ! "$version_number" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]; then
  echo "Latest tag is not a valid vMAJOR.MINOR.PATCH version: $latest_tag" >&2
  exit 1
fi

IFS='.' read -r major minor patch <<< "$version_number"

case "$bump" in
  patch) patch=$((patch + 1)) ;;
  minor) minor=$((minor + 1)); patch=0 ;;
  major) major=$((major + 1)); minor=0; patch=0 ;;
esac

version="v${major}.${minor}.${patch}"

if git rev-parse -q --verify "refs/tags/$version" >/dev/null 2>&1; then
  echo "Tag $version already exists locally, aborting." >&2
  exit 1
fi

if git ls-remote --exit-code --tags origin "refs/tags/$version" >/dev/null 2>&1; then
  echo "Tag $version already exists on origin, aborting." >&2
  exit 1
fi

#####################
# Get release notes #

echo "Release note dot points for $version (blank line to finish):"
release_notes=""
while IFS= read -rp "- " point; do
  [[ -z "$point" ]] && break
  release_notes+="- ${point}"$'\n'
done
release_notes="${release_notes%$'\n'}"

if [[ -z "$release_notes" ]]; then
  echo "No release notes entered, aborting." >&2
  exit 1
fi

################################################
# Copy latest check badges into docs/badges/  #
################################################

badge_branch="${BADGE_BRANCH:-badges}"
badges_ok=0
badges_tmp="$(mktemp -d)"
trap 'rm -rf "$badges_tmp"' EXIT

if ! git fetch origin "$badge_branch" --quiet 2>/dev/null; then
  echo "Warning: could not fetch '$badge_branch'; docs/badges will not be updated." >&2
elif ! badge_files=$(git ls-tree --name-only "origin/$badge_branch" | grep -E '^kicad-[0-9]+(-[a-z]+)?\.json$'); then
  echo "Warning: no badge JSON found on '$badge_branch'; docs/badges will not be updated." >&2
else
  badges_ok=1
  for badge_file in $badge_files; do
    if ! git show "origin/$badge_branch:$badge_file" > "$badges_tmp/$badge_file"; then
      echo "Warning: could not read $badge_file; docs/badges will not be updated." >&2
      badges_ok=0
      break
    fi
  done
fi

if [[ "$badges_ok" -eq 1 ]] &&
   ! python3 release/helpers/write_release_badge.py "$version" "$badges_tmp/release.json"; then
  echo "Warning: could not write release badge; docs/badges will not be updated." >&2
  badges_ok=0
fi

if [[ "$badges_ok" -eq 1 ]]; then
  mkdir -p docs/badges
  rm -f docs/badges/kicad-[0-9]*.json docs/badges/release.json
  cp "$badges_tmp"/kicad-[0-9]*.json "$badges_tmp/release.json" docs/badges/
  echo "Copied check results into docs/badges and wrote the release badge for $version."
fi
rm -rf "$badges_tmp"
trap - EXIT

###################################
# Update release notes, commit, tag and push #

notes_tmp="RELEASE_NOTES.md.tmp"
trap 'rm -f "$notes_tmp"' EXIT

{
  printf '## %s\n\n%s\n\n' "$version" "$release_notes"
  if [[ -f RELEASE_NOTES.md ]]; then
    cat RELEASE_NOTES.md
  fi
} > "$notes_tmp"
mv "$notes_tmp" RELEASE_NOTES.md
trap - EXIT

printf '__version__ = "%s"\n' "$version" > kidiff/__init__.py

#############################################
# Build the PCM package and stage metadata  #
#############################################

pcm_args=(--output-dir build --print-zip-path)
if [[ -n "${PCM_DOWNLOAD_URL:-}" ]]; then
  pcm_args+=(--download-url "$PCM_DOWNLOAD_URL")
fi
pcm_zip="$(python3 release/helpers/stage_release_pcm.py "${pcm_args[@]}")"
echo "Built PCM package for $version: $pcm_zip"

git add RELEASE_NOTES.md kidiff/__init__.py kicad/pcm/repository
if [[ "$badges_ok" -eq 1 ]]; then
  git add docs/badges
fi
git commit -m "Release $version" -m "$release_notes"
git tag -a "$version" -m "$release_notes"

git push --atomic origin "$release_branch" "refs/tags/$version"

#############################################
# Publish the GitHub release and PCM asset  #
#############################################

release_body_tmp="$(mktemp)"
trap 'rm -f "$release_body_tmp"' EXIT
printf '%s\n' "$release_notes" > "$release_body_tmp"
if [[ "$gh_available" -eq 1 ]]; then
  gh release create "$version" "$pcm_zip" \
    --title "$version" \
    --notes-file "$release_body_tmp" \
    --verify-tag
  rm -f "$release_body_tmp"
  trap - EXIT
else
  manual_notes_file="${pcm_zip%/*}/release-notes-${version}.md"
  cp "$release_body_tmp" "$manual_notes_file"
  rm -f "$release_body_tmp"
  trap - EXIT
fi

##########
# Finish #

echo ""
echo "Updated working copy to $version, tagged and pushed to origin."
if [[ "$gh_available" -eq 1 ]]; then
  echo "Published GitHub release with $(basename "$pcm_zip")."
else
  echo "The gh tool was not available so the following commands were not executed."
  echo "Run them manually or use the GitHub website to do the same."
  echo ""
  echo "  # Check the last release workflow run"
  printf '  gh run list --workflow release.yml --branch %q --limit 1 --json status,conclusion,url --jq %q\n' \
    "$release_branch" \
    '.[0] // empty | [(.status // ""), (.conclusion // ""), (.url // "")] | join("|")'
  echo ""
  echo "  # Create the GitHub release with the PCM package attached"
  printf '  gh release create %q %q --title %q --notes-file %q --verify-tag\n' \
    "$version" "$pcm_zip" "$version" "$manual_notes_file"
fi
