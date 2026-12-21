#!/usr/bin/env bash
# Publish one KiCad release-test badge JSON to the badges branch.
#
# Reads BADGE_FILE (a shields.io endpoint document), KICAD_MAJOR, GH_TOKEN and
# GITHUB_REPOSITORY from the environment and writes kicad-<major>.json to the
# BADGE_BRANCH branch (default "badges") of GITHUB_REPOSITORY. BADGE_REMOTE
# overrides the remote URL (for local testing).
#
# The badges branch holds one small JSON file per KiCad version, so the four
# release workflows write disjoint files, but concurrent pushes to the same
# branch can still be rejected as non-fast-forward: a rejected push refetches
# the branch and retries with the updated tip.
set -euo pipefail

: "${BADGE_FILE:?BADGE_FILE is required}"
: "${KICAD_MAJOR:?KICAD_MAJOR is required}"
BADGE_BRANCH="${BADGE_BRANCH:-badges}"
dest="kicad-${KICAD_MAJOR}.json"

if [[ ! -s "$BADGE_FILE" ]]; then
  echo "Missing or empty badge JSON: $BADGE_FILE" >&2
  exit 1
fi

if [[ -z "${BADGE_REMOTE:-}" ]]; then
  : "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is required}"
  : "${GH_TOKEN:?GH_TOKEN is required}"
  BADGE_REMOTE="https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git"
fi

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

git init -q "$tmp/repo"
git -C "$tmp/repo" remote add origin "$BADGE_REMOTE"
git -C "$tmp/repo" symbolic-ref HEAD "refs/heads/${BADGE_BRANCH}"
git -C "$tmp/repo" config user.name "github-actions[bot]"
git -C "$tmp/repo" config user.email "41898282+github-actions[bot]@users.noreply.github.com"

# First run: the badges branch does not exist yet and the first push creates it.
if git -C "$tmp/repo" fetch -q --depth 1 origin "$BADGE_BRANCH" 2>/dev/null; then
  git -C "$tmp/repo" reset -q --hard FETCH_HEAD
fi

result=""
publish() {
  cp "$BADGE_FILE" "$tmp/repo/$dest"
  git -C "$tmp/repo" add -- "$dest"
  if git -C "$tmp/repo" diff --cached --quiet; then
    result="unchanged"
    return 0
  fi
  git -C "$tmp/repo" commit -q -m "Update ${dest} release badge"
  git -C "$tmp/repo" push -q origin "HEAD:refs/heads/${BADGE_BRANCH}"
  result="published"
}

# Retry a rejected push because the matrix jobs push to the same branch concurrently.
for attempt in 1 2 3 4 5; do
  if publish; then
    echo "Badge ${dest} ${result} on ${BADGE_BRANCH}"
    exit 0
  fi
  echo "Publish attempt ${attempt} failed; refetching ${BADGE_BRANCH}" >&2
  sleep $((attempt * 2))
  if git -C "$tmp/repo" fetch -q --depth 1 origin "$BADGE_BRANCH" 2>/dev/null; then
    git -C "$tmp/repo" reset -q --hard FETCH_HEAD
  fi
done

echo "Could not publish ${dest} after 5 attempts" >&2
exit 1
