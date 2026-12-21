#!/usr/bin/env bash
# Stage one KiCad release-check result badge on the badges branch.
#
# Reads BADGE_FILE (a shields.io endpoint document), KICAD_MAJOR, and either
# BADGE_REMOTE or GITHUB_REPOSITORY and GH_TOKEN from the environment, and
# writes kicad-<major>.json to BADGE_BRANCH (default "badges") of the remote.
#
# The badges branch holds only the latest check result per KiCad version; a
# release copies these files unchanged into docs/badges/. The four matrix jobs
# write disjoint files, but concurrent pushes to the same branch can still be
# rejected as non-fast-forward, so retry from a fresh checkout of the branch.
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

checkout_badge_branch() {
  rm -rf "$tmp/repo"
  git init -q "$tmp/repo"
  git -C "$tmp/repo" remote add origin "$BADGE_REMOTE"
  git -C "$tmp/repo" symbolic-ref HEAD "refs/heads/${BADGE_BRANCH}"
  git -C "$tmp/repo" config user.name "github-actions[bot]"
  git -C "$tmp/repo" config user.email "41898282+github-actions[bot]@users.noreply.github.com"
  # First run: the badges branch does not exist yet and the first push creates it.
  if git -C "$tmp/repo" fetch -q --depth 1 origin "$BADGE_BRANCH" 2>/dev/null; then
    git -C "$tmp/repo" reset -q --hard FETCH_HEAD
  fi
}

# Retry a rejected push because the matrix jobs push to the same branch concurrently.
for attempt in 1 2 3 4 5; do
  checkout_badge_branch
  cp "$BADGE_FILE" "$tmp/repo/$dest"
  git -C "$tmp/repo" add -- "$dest"
  if git -C "$tmp/repo" diff --cached --quiet; then
    echo "Badge ${dest} unchanged on ${BADGE_BRANCH}"
    exit 0
  fi
  git -C "$tmp/repo" commit -q -m "Update ${dest} check result"
  if git -C "$tmp/repo" push -q origin "HEAD:refs/heads/${BADGE_BRANCH}"; then
    echo "Badge ${dest} published on ${BADGE_BRANCH}"
    exit 0
  fi
  if [[ "$attempt" -lt 5 ]]; then
    echo "Publish attempt ${attempt} failed; refetching ${BADGE_BRANCH}" >&2
    sleep $((attempt * 2))
  fi
done

echo "Could not publish ${dest} after 5 attempts" >&2
exit 1
