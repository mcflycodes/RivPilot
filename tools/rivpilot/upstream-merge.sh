#!/usr/bin/env bash
# Merge upstream AdventurePilot dev-a-src into the main trunk on a review branch, then run the gates.
#
#   tools/rivpilot/upstream-merge.sh [upstream-ref]     (default: upstream/dev-a-src)
#
# Run from a clean checkout or worktree of this repository. It never pushes and never moves
# `main`; it creates work/merge-upstream-<date> from main, merges upstream into it with a merge
# commit, refreshes submodules and the venv, and runs tools/rivpilot/gates.py. On success it prints
# the PR submission instruction. On a conflict it stops so the conflict can be resolved by
# hand (procedure: docs/RELEASING.md), then re-run the gates with:
#   uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/rivpilot/gates.py --base <upstream-ref>
set -euo pipefail

upstream_ref=${1:-upstream/dev-a-src}
root=$(git rev-parse --show-toplevel)
cd "$root"

if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "working tree has uncommitted changes; commit or set them aside first" >&2
  exit 2
fi

git fetch upstream "${upstream_ref#upstream/}"
upstream_sha=$(git rev-parse "$upstream_ref")
if git merge-base --is-ancestor "$upstream_sha" main; then
  echo "main already contains $upstream_ref ($(git rev-parse --short "$upstream_sha")); nothing to merge"
  exit 0
fi

branch="work/merge-upstream-$(date +%Y%m%d)"
if git rev-parse --verify --quiet "refs/heads/$branch" >/dev/null; then
  branch="$branch-$(date +%H%M)"
fi
git switch -c "$branch" main

echo "== merging $upstream_ref $(git rev-parse --short "$upstream_sha") into $branch"
git log --oneline --no-merges main.."$upstream_sha" -- \
  openpilot/sunnypilot/selfdrive/controls/lib/speed_limit openpilot/sunnypilot/selfdrive/controls/lib/longitudinal_planner.py \
  openpilot/sunnypilot/selfdrive/controls/lib/tests/test_longitudinal_planner_sp_targets.py \
  .github/workflows/build-prebuilt-arm.yaml .github/workflows/build-prebuilt-arm-job.yaml \
  | sed 's/^/  upstream touched fork-changed code: /' || true

echo "Port upstream ARM build-body changes into build-prebuilt-arm-job.yaml; review the caller too, even without conflicts."

# rerere remembers how a conflict on a patched line was resolved, so the next merge reuses it
if ! git -c rerere.enabled=true merge --no-ff --no-edit -m "Merge upstream AdventurePilot dev-a-src $(git rev-parse --short "$upstream_sha")" "$upstream_sha"; then
  echo
  echo "CONFLICT. Resolve by hand following docs/RELEASING.md, commit, then run the gates." >&2
  git diff --name-only --diff-filter=U | sed 's/^/  conflicted: /' >&2
  exit 1
fi

echo "== refreshing submodules and the venv"
git submodule update --init --depth 1 msgq_repo panda rednose_repo teleoprtc_repo tinygrad_repo openpilot/sunnypilot/neural_network_data
uv sync --frozen --no-default-groups --extra testing

echo "== gates"
if uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/rivpilot/gates.py --base "$upstream_sha"; then
  echo
  echo "Gates pass on $branch. Submit a PR to main after review; do not bypass source branch protection."
else
  echo "Gates failed on $branch: see docs/RELEASING.md, 'When a gate fails'." >&2
  exit 1
fi
