#!/usr/bin/env bash
# Stage KiCad release-check result badges on the badges branch.
#
# Reads KICAD_MAJOR, and either BADGE_DIR (a directory of kicad-*.json badge
# documents) or BADGE_FILE (one shields.io endpoint document), plus either
# BADGE_REMOTE or GITHUB_REPOSITORY and GH_TOKEN from the environment. Writes
# the badge files to BADGE_BRANCH (default "badges") of the remote; BADGE_FILE
# is stored as kicad-<major>.json.
#
# The badges branch holds only the latest check results for each KiCad
# version; a release copies these files unchanged into docs/badges/. The four
# matrix jobs write disjoint files, but concurrent pushes to the same branch
# can still be rejected as non-fast-forward, so retry from a fresh checkout of
# the branch.
set -euo pipefail

: "${KICAD_MAJOR:?KICAD_MAJOR is required}"
BADGE_BRANCH="${BADGE_BRANCH:-badges}"

sources=()
dests=()
if [[ -n "${BADGE_DIR:-}" ]]; then
  shopt -s nullglob
  for source in "$BADGE_DIR"/*.json; do
    sources+=("$source")
    dests+=("$(basename "$source")")
  done
  shopt -u nullglob
  if [[ ${#sources[@]} -eq 0 ]]; then
    echo "No badge JSON files in: $BADGE_DIR" >&2
    exit 1
  fi
else
  : "${BADGE_FILE:?BADGE_FILE is required}"
  sources=("$BADGE_FILE")
  dests=("kicad-${KICAD_MAJOR}.json")
fi

for source in "${sources[@]}"; do
  if [[ ! -s "$source" ]]; then
    echo "Missing or empty badge JSON: $source" >&2
    exit 1
  fi
done

if [[ -z "${BADGE_REMOTE:-}" ]]; then
  : "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is required}"
  : "${GH_TOKEN:?GH_TOKEN is required}"
  BADGE_REMOTE="https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git"
fi

if [[ ${#dests[@]} -eq 1 ]]; then
  commit_message="Update ${dests[0]} check result"
else
  commit_message="Update KiCad ${KICAD_MAJOR} check results"
fi

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

checkout_badge_branch() {
  rm -rf "$tmp/repo"
  git init -q "$tmp/repo"
  git -C "$tmp/repo" remote add origin "$BADGE_REMOTE"
  git -C "$tmp/repo" symbolic-ref HEAD "refs/heads/${BADGE_BRANCH}"
  git -C "$tmp/repo" config user.name "github-actions[bot]"
  # Official GitHub noreply address for github-actions[bot] with account ID 41898282,
  # which is the actor for pushes authenticated with the workflow's github.token.
  git -C "$tmp/repo" config user.email "41898282+github-actions[bot]@users.noreply.github.com"
  # First run: the badges branch does not exist yet and the first push creates it.
  if git -C "$tmp/repo" fetch -q --depth 1 origin "$BADGE_BRANCH" 2>/dev/null; then
    git -C "$tmp/repo" reset -q --hard FETCH_HEAD
  fi
}

# Retry a rejected push because the matrix jobs push to the same branch concurrently.
for attempt in 1 2 3 4 5; do
  checkout_badge_branch
  for index in "${!sources[@]}"; do
    cp "${sources[$index]}" "$tmp/repo/${dests[$index]}"
  done
  git -C "$tmp/repo" add -- "${dests[@]}"
  if git -C "$tmp/repo" diff --cached --quiet; then
    if [[ ${#dests[@]} -eq 1 ]]; then
      echo "Badge ${dests[0]} unchanged on ${BADGE_BRANCH}"
    else
      echo "Badges unchanged on ${BADGE_BRANCH}"
    fi
    exit 0
  fi
  git -C "$tmp/repo" commit -q -m "$commit_message"
  if git -C "$tmp/repo" push -q origin "HEAD:refs/heads/${BADGE_BRANCH}"; then
    if [[ ${#dests[@]} -eq 1 ]]; then
      echo "Badge ${dests[0]} published on ${BADGE_BRANCH}"
    else
      echo "Badges published on ${BADGE_BRANCH}"
    fi
    exit 0
  fi
  if [[ "$attempt" -lt 5 ]]; then
    echo "Publish attempt ${attempt} failed; refetching ${BADGE_BRANCH}" >&2
    sleep $((attempt * 2))
  fi
done

echo "Could not publish ${dests[*]} after 5 attempts" >&2
exit 1
