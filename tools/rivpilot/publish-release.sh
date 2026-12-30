#!/usr/bin/env bash
# Publish a numbered build as a GitHub Release, after verifying its package again. --help says how; docs/RELEASING.md is
# the policy. Run it from a checkout of the build's exact commit. Never changes a published release, a tag or a branch.
set -euo pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
PYTHONPATH="$root" exec python3 "$root/tools/rivpilot/publish_github.py" "$@"
