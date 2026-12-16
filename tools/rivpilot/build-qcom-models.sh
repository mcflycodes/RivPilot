#!/usr/bin/env bash
# Build with the stock tinygrad runtime plus the pinned, build-only mock from RivPilot main.
set -euo pipefail

mock_commit=1d3d5eb9e8c8777580dbc80d0397fa2c7ea806dd
model_sconscript=openpilot/selfdrive/modeld/SConscript
work=$(mktemp -d /data/rivpilot-qcom.XXXXXX)
cp "$model_sconscript" "$work/SConscript"
cleanup() {
  cp "$work/SConscript" "$model_sconscript"
  rm -r -- "$work"
}
trap cleanup EXIT

mkdir "$work/mock"
curl --fail --silent --show-error --location --retry 5 --remove-on-error \
  "https://codeload.github.com/sunnypilot/tinygrad/tar.gz/$mock_commit" -o "$work/mock.tar.gz"
tar -xzf "$work/mock.tar.gz" -C "$work/mock" --strip-components=1 \
  "tinygrad-$mock_commit/test/mockgpu/qcom" "tinygrad-$mock_commit/test/mockgpu/mockgpu.py"
cp -a tinygrad_repo "$work/tinygrad"
cp -a "$work/mock/test/mockgpu/." "$work/tinygrad/test/mockgpu/"
uv pip install --python /usr/local/venv/bin/python tinymesa==25.2.7.2 onnxruntime==1.24.4

# The QCOM renderer and runtime stay at the source gitlink. Only register the
# emulated KGSL interface in the scratch copy used to run the model compiler.
cpu=CPU:LLVM:arm64,cortex-a75,fp-armv8,sha2,lse,neon,crc,aes
python3 - "$work/tinygrad" "$model_sconscript" "$cpu" <<'PYTHON'
from pathlib import Path
import sys


def replace(path, edits):
  text = path.read_text()
  for old, new in edits:
    if text.count(old) != 1:
      raise ValueError(f'{path}: expected one instance of {old!r}')
    text = text.replace(old, new)
  path.write_text(text)


tinygrad, scons = map(Path, sys.argv[1:3])
cpu = sys.argv[3]
replace(tinygrad / 'tinygrad/runtime/ops_qcom.py', [
  ('class QCOMDevice(Compiled):', 'class MOCKIface(KGSLIface): pass\n\nclass QCOMDevice(Compiled):'),
  ('ifaces = [KGSLIface, MSMIface]', 'ifaces = [KGSLIface, MSMIface, MOCKIface]'),
])
replace(scons, [
  ("Dir('#tinygrad_repo').abspath", repr(str(tinygrad))),
  ("Dir('#tinygrad_repo/examples/openpilot').abspath", repr(str(tinygrad / 'examples/openpilot'))),
  ("tg_flags = 'DEV=QCOM IMAGE", f"""tg_flags = 'DEV="MOCK+QCOM;{cpu}" HCQ_RUNTIME_DEV={cpu} IMAGE"""),
  ("taskset = 'taskset -c 0-7 ' if arch == 'comma_arm64' else ''", "taskset = ''"),
  ("--benchmark-runs 1')", "--benchmark-runs 0')"),
  ("--layout yuv420 --frames 2", "--layout yuv420 --frames 2 --benchmark-runs 0"),
  ("--transform-device NPY --output", "--benchmark-runs 0 --transform-device NPY --output"),
])
PYTHON

# Both ONNX models and all four warp targets are defined by this SConscript.
scons --minimal --cache-disable -j2 openpilot/selfdrive/modeld/models

# Read-only calibration controls. These bytes never enter the prebuilt tree.
official=4cbaf87aa42dba546c8b9cc019bf1a6a6733d2e7
main=3f591df906f6e31812b453d65c4fd6da3e1a4ea0
path=openpilot/selfdrive/modeld/models/driving_tinygrad.pkl
curl --fail --silent --show-error --location --retry 5 \
  "https://raw.githubusercontent.com/commaai/openpilot/$official/$path" -o "$work/official.pkl"
curl --fail --silent --show-error --location --retry 5 \
  "https://raw.githubusercontent.com/mcflycodes/RivPilot/$main/$path" -o "$work/main.pkl"
printf '%s  %s\n' \
  66ac18c7695d13296254c0c5ae95cd0ed6b1e89519a24c6a95f9d01b1c3607c5 "$work/official.pkl" \
  6345693ac91e1234e938b0527ba8c65e64a24dd47bf98528b962de95437020ab "$work/main.pkl" | sha256sum --check

QCOM_MOCK_COMMIT="$mock_commit" DEV="MOCK+QCOM;$cpu" HCQ_RUNTIME_DEV="$cpu" IMAGE=1 FLOAT16=1 NOLOCALS=1 JIT_BATCH_SIZE=0 OPENPILOT_HACKS=1 \
  PYTHONPATH="$work/tinygrad:$PYTHONPATH" python3 tools/rivpilot/check-qcom-models.py "$work/official.pkl" "$work/main.pkl"
