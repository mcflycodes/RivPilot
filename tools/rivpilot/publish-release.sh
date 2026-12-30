#!/usr/bin/env bash
# Publish a numbered build as a GitHub Release, after verifying its artifact again. Usage: publish-release.sh ARTIFACT_DIR
# Run from a checkout of the build's exact commit, by the publish job or by a maintainer (docs/RELEASING.md). Creates one
# tag and one release, and never changes an existing one or any branch. RIVPILOT_RELEASE_KIND, RIVPILOT_BUILD_NUMBER and
# RIVPILOT_STAGE_NUMBER name the build; gh needs a token that may create releases.
set -euo pipefail

REPO=mcflycodes/RivPilot

artifact=$(realpath -- "$1")
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
export PYTHONPATH="$PWD"
sha=$(git rev-parse HEAD)
test "$sha" = "${GITHUB_SHA:-$sha}"
branch_head() { gh api "repos/$REPO/branches/sp-1.0" --jq .commit.sha; }

# the same input and notes checks as before the build; a trial is refused
names=$(python3 tools/rivpilot/release_notes.py validate-inputs --publish true --ref "${GITHUB_REF:-refs/heads/sp-1.0}")
tag=$(sed -n 's/^tag=//p' <<< "$names")
title=$(sed -n 's/^version=//p' <<< "$names")
stamp=$(sed -n 's/^stamp=//p' <<< "$names")
test -n "$tag" && test -n "$title" && test -n "$stamp"

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# the artifact is this commit's (and this run's, inside the workflow), and every file of it checks out
jq -e --arg sha "$sha" --arg run "${GITHUB_RUN_ID:-}" '.source_sha == $sha and ($run == "" or .run_id == $run)' "$artifact/receipt.json" > /dev/null || {
  echo "receipt.json is not from commit $sha and this run" >&2
  exit 1
}
(cd "$artifact" && sha256sum -c prebuilt.tar.gz.sha256)
python3 tools/rivpilot/trial_manifest.py extract "$artifact/prebuilt.tar.gz" "$work/tree"
python3 tools/rivpilot/trial_manifest.py verify "$work/tree" "$artifact/receipt.json"
test "$(< "$work/tree/RIVPILOT_BUILD")" = "$stamp" || {
  echo "the artifact is $(< "$work/tree/RIVPILOT_BUILD"), not $stamp" >&2
  exit 1
}
cmp CHANGELOG.md "$work/tree/CHANGELOG.md"
cmp "$artifact/qcom-model-verification.json" "$work/tree/qcom-model-verification.json"
python3 tools/rivpilot/release_notes.py render-github --changelog "$work/tree/CHANGELOG.md" --source-sha "$sha" --out "$work/notes.md"

# last, right before publishing: the branch has not moved and the name is free. Both lists must load, so an API error stops here.
if [[ $RIVPILOT_RELEASE_KIND == release ]]; then
  head=$(branch_head)
  test "$head" = "$sha" || {
    echo "sp-1.0 moved to $head: release that commit instead of $sha" >&2
    exit 1
  }
  flags=(--latest)
else
  flags=(--prerelease --latest=false)
fi
gh api "repos/$REPO/git/matching-refs/tags/$tag" --paginate --jq '.[].ref' > "$work/names"
gh api "repos/$REPO/releases?per_page=100" --paginate --jq '.[].tag_name' >> "$work/names"
if grep -qxF -e "refs/tags/$tag" -e "$tag" "$work/names"; then
  echo "$tag already exists. A published build is never changed: use the next number." >&2
  exit 1
fi

assets=(prebuilt.tar.gz prebuilt.tar.gz.sha256 published-models.json published-tree.json qcom-model-verification.json receipt.json)
if ! (cd "$artifact" && gh release create "$tag" "${assets[@]}" --repo "$REPO" --target "$sha" --title "$title" --notes-file "$work/notes.md" "${flags[@]}"); then
  echo "gh could not create $tag. If GitHub refused the workflow's token, a maintainer can publish this same artifact: see docs/RELEASING.md." >&2
  exit 1
fi

# read back what GitHub now serves
gh api "repos/$REPO/releases/tags/$tag" > "$work/release.json"
python3 tools/rivpilot/release_notes.py check-release --release "$work/release.json" --notes "$work/notes.md" "$artifact"
test "$(gh api "repos/$REPO/git/ref/tags/$tag" --jq .object.sha)" = "$sha"
