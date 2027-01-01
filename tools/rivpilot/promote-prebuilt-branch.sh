#!/usr/bin/env bash
# Put a published release on its OTA channel branches. --help says how;
# docs/RELEASING.md is the policy. Never forces a push and never touches another branch.
set -euo pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
PYTHONPATH="$root" exec python3 "$root/tools/rivpilot/prebuilt_branch.py" "$@"
