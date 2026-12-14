#!/usr/bin/env bash
set -euo pipefail
# Upstream sources retain their own spelling policy; check all maintained fork documentation/tools.
uv run --no-project --with codespell==2.4.3 codespell \
  --builtin clear,rare,informal,code,names --ignore-words tools/rivpilot/spelling-words.txt \
  README.md DISCLAIMER.md CONTRIBUTING.md SECURITY.md CODE_OF_CONDUCT.md CHANGELOG.md \
  docs/RELEASING.md docs/SPEED_LIMIT_ASSIST.md docs/COMBINED_SPEED.md docs/SETTINGS.md .github tools/rivpilot
