#!/usr/bin/env bash
set -euo pipefail
# No model downloads or device access. -rs makes the local-weight skip visible in CI.
# The locked testing environment supplies numpy/cereal dependencies; only opendbc's
# source import path is needed here. Verbose output records every branch case in CI.
PYTHONPATH="opendbc_repo${PYTHONPATH:+:$PYTHONPATH}" \
  uv run --no-sync --with pytest==9.2.0 python -m pytest -v openpilot/selfdrive/ui/sunnypilot/tests/test_branches.py
# replay/tests reads cereal messages, which needs opendbc's import path as well
for suite in archive osm/tests detector/tests release/tests replay/tests; do
PYTHONPATH="opendbc_repo${PYTHONPATH:+:$PYTHONPATH}" \
uv run --no-sync --with pytest==9.2.0 --with osmium==4.1.1 --with av==16.0.1 \
  --with onnx==1.20.0 --with onnxruntime==1.23.2 --with pycryptodome \
  python -m pytest -q -rs "tools/rivpilot/$suite"
done
