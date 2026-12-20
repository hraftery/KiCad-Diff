#!/usr/bin/env bash
set -euo pipefail

#######################################################################################
# Releases in this repository are defined by a tag with the version number as its     #
# name and the release notes as its description. This script checks that master is    #
# clean and pushed, runs the release workflow, waits for it to pass, then updates     #
# RELEASE_NOTES.md, commits, tags and pushes the release.                             #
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

if ! command -v gh >/dev/null 2>&1; then
  echo "GitHub CLI (gh) is required to run the release workflow." >&2
  exit 1
fi

if ! gh auth status >/dev/null 2>&1; then
  echo "GitHub CLI is not authenticated. Run 'gh auth login' first." >&2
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

#####################################################
# Run release workflow on master and wait for result #

latest_dispatch_run_id() {
  local sha="$1"
  local filter=".[] | select(.headSha == \"${sha}\") | .databaseId"
  gh run list \
    --workflow release.yml \
    --branch "$release_branch" \
    --event workflow_dispatch \
    --limit 50 \
    --json databaseId,headSha \
    --jq "$filter" 2>/dev/null | head -n 1 || true
}

previous_run_id=$(latest_dispatch_run_id "$local_sha")

echo ""
echo "Running release workflow for $local_sha on $release_branch..."
gh workflow run release.yml --ref "$release_branch" -f fixtures_ref=main

run_id=""
for _ in $(seq 1 30); do
  candidate=$(latest_dispatch_run_id "$local_sha")
  if [[ -n "$candidate" && "$candidate" != "$previous_run_id" ]]; then
    run_id="$candidate"
    break
  fi
  sleep 2
done

if [[ -z "$run_id" ]]; then
  echo "Could not find the newly dispatched workflow run." >&2
  exit 1
fi

run_url=$(gh run view "$run_id" --json url --jq '.url' 2>/dev/null || true)
if [[ -n "$run_url" ]]; then
  echo "Waiting for workflow run: $run_url"
else
  echo "Waiting for workflow run $run_id..."
fi

if ! gh run watch "$run_id" --exit-status; then
  echo "Release workflow did not succeed; no release commit or tag was created." >&2
  if [[ -n "$run_url" ]]; then
    echo "See $run_url" >&2
  fi
  exit 1
fi

# Guard against master moving while the workflow was running.
git fetch origin "$release_branch" --quiet
if [[ "$(git rev-parse "origin/$release_branch")" != "$local_sha" ]]; then
  echo "$release_branch changed on origin while tests were running; aborting without committing." >&2
  exit 1
fi

echo "Release workflow succeeded."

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

git add RELEASE_NOTES.md
git commit -m "Release $version"
git tag -a "$version" -m "$release_notes"

git push --atomic origin "$release_branch" "refs/tags/$version"

##########
# Finish #

echo ""
echo "Released $version and pushed $release_branch and tag to origin."
echo "The RELEASE_NOTES.md-only release commit does not trigger the release workflow."
