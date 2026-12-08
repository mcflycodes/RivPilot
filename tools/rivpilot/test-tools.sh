#!/usr/bin/env bash
set -euo pipefail
# No model downloads or device access. -rs makes the local-weight skip visible in CI.
for suite in archive osm/tests detector/tests release/tests; do
uv run --no-sync --with pytest==9.2.0 --with osmium==4.1.1 --with av==16.0.1 \
  --with onnx==1.20.0 --with onnxruntime==1.23.2 --with pycryptodome \
  python -m pytest -q -rs "tools/rivpilot/$suite"
done
