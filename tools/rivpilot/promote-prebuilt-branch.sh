#!/usr/bin/env bash
# Put a published release on the rivpilot-1.0-prebuilt branch, which devices update from. --help says how;
# docs/RELEASING.md is the policy. Never forces a push and never touches another branch.
set -euo pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
PYTHONPATH="$root" exec python3 "$root/tools/rivpilot/prebuilt_branch.py" "$@"
