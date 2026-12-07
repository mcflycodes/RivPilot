#!/usr/bin/env bash
set -euo pipefail
# No model downloads or device access. -rs makes the local-weight skip visible in CI.
uv run --no-sync --with pytest==9.2.0 --with osmium==4.1.1 --with av==16.0.1 \
  --with onnx==1.20.0 --with onnxruntime==1.23.2 --with pycryptodome \
  python -m pytest -q -rs tools/rivpilot/archive tools/rivpilot/osm/tests \
  tools/rivpilot/detector/tests tools/rivpilot/release/tests
