#!/usr/bin/env bash
# Merge upstream AdventurePilot dev-a-src into the watteva trunk on a review branch, then run the gates.
#
#   tools/watteva/upstream-merge.sh [upstream-ref]     (default: upstream/dev-a-src)
#
# Run from a clean checkout or worktree of this repository. It never pushes and never moves
# `watteva`; it creates work/merge-upstream-<date> from watteva, merges upstream into it with a merge
# commit, refreshes submodules and the venv, and runs tools/watteva/gates.py. On success it prints
# the commands to fast-forward watteva. On a conflict it stops so the conflict can be resolved by
# hand (procedure: tools/watteva/upstream-merge.md), then re-run the gates with:
#   uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/watteva/gates.py --base <upstream-ref>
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
if git merge-base --is-ancestor "$upstream_sha" watteva; then
  echo "watteva already contains $upstream_ref ($(git rev-parse --short "$upstream_sha")); nothing to merge"
  exit 0
fi

branch="work/merge-upstream-$(date +%Y%m%d)"
if git rev-parse --verify --quiet "refs/heads/$branch" >/dev/null; then
  branch="$branch-$(date +%H%M)"
fi
git switch -c "$branch" watteva

echo "== merging $upstream_ref $(git rev-parse --short "$upstream_sha") into $branch"
git log --oneline --no-merges watteva.."$upstream_sha" -- \
  openpilot/selfdrive/monitoring openpilot/selfdrive/selfdrived/events.py \
  openpilot/sunnypilot/selfdrive/controls/lib/speed_limit openpilot/sunnypilot/selfdrive/controls/lib/longitudinal_planner.py \
  openpilot/sunnypilot/selfdrive/controls/lib/tests/test_longitudinal_planner_sp_targets.py \
  .github/workflows/build-prebuilt-arm.yaml \
  | sed 's/^/  upstream touched fork-changed code: /' || true

# rerere remembers how a conflict on a patched line was resolved, so the next merge reuses it
if ! git -c rerere.enabled=true merge --no-ff --no-edit -m "Merge upstream AdventurePilot dev-a-src $(git rev-parse --short "$upstream_sha")" "$upstream_sha"; then
  echo
  echo "CONFLICT. Resolve by hand following tools/watteva/upstream-merge.md, commit, then run the gates." >&2
  git diff --name-only --diff-filter=U | sed 's/^/  conflicted: /' >&2
  exit 1
fi

echo "== refreshing submodules and the venv"
git submodule update --init --depth 1 msgq_repo panda rednose_repo teleoprtc_repo tinygrad_repo openpilot/sunnypilot/neural_network_data
uv sync --frozen --no-default-groups --extra testing

echo "== gates"
if uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/watteva/gates.py --base "$upstream_sha"; then
  echo
  echo "Gates pass on $branch. After review, fast-forward the trunk (local only; pushing is a separate step):"
  echo "  git fetch . $branch:watteva    # fast-forward only; refuses anything else"
else
  echo "Gates failed on $branch: see tools/watteva/upstream-merge.md, 'When a gate fails'." >&2
  exit 1
fi
