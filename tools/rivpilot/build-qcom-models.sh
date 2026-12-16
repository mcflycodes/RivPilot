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
printf '%s  %s\n' b04304e8b3f8c90e93c658ea4ce18610c95c3c3a91017f870749fcb57c8fad34 "$work/mock.tar.gz" | sha256sum --check
tar -xzf "$work/mock.tar.gz" -C "$work/mock" --strip-components=1 \
  "tinygrad-$mock_commit/test/mockgpu/qcom" "tinygrad-$mock_commit/test/mockgpu/mockgpu.py"
cp -a tinygrad_repo "$work/tinygrad"
cp -a "$work/mock/test/mockgpu/." "$work/tinygrad/test/mockgpu/"
# The remaining dependencies are already installed from the frozen project lock.
uv pip install --python /usr/local/venv/bin/python --require-hashes --no-deps --only-binary :all: -r - <<'REQUIREMENTS'
tinymesa==25.2.7.2 --hash=sha256:778104a1372229778eed33c271249484733837fdfe662b43c228fef2a5ce1fa3
onnxruntime==1.24.4 --hash=sha256:1a5c5a544b22f90859c88617ecb30e161ee3349fcc73878854f43d77f00558b5
flatbuffers==26.12.11 --hash=sha256:d66fbef33012bcb895eed8254f91ced8c3d5ef4ed6019ae3fe96195edd53e6b3
protobuf==7.37.0 --hash=sha256:368db08a4a6eacc7e49aef867bda17fb7c41cf1e96acab55dd199647717a5a9c
REQUIREMENTS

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
main=3f591df906f6e31812b453d65c4fd6da3e1a4ea0
path=openpilot/selfdrive/modeld/models/driving_tinygrad.pkl
python3 tools/rivpilot/qcom_pickle_compare.py "$work/official" "${path%/*}" "$work/official-comparison.json"
curl --fail --silent --show-error --location --retry 5 \
  "https://raw.githubusercontent.com/mcflycodes/RivPilot/$main/$path" -o "$work/main.pkl"
printf '%s  %s\n' \
  6345693ac91e1234e938b0527ba8c65e64a24dd47bf98528b962de95437020ab "$work/main.pkl" | sha256sum --check

QCOM_MOCK_COMMIT="$mock_commit" DEV="MOCK+QCOM;$cpu" HCQ_RUNTIME_DEV="$cpu" IMAGE=1 FLOAT16=1 NOLOCALS=1 JIT_BATCH_SIZE=0 OPENPILOT_HACKS=1 \
  PYTHONPATH="$work/tinygrad:$PYTHONPATH" python3 tools/rivpilot/check-qcom-models.py "$work/official" "$work/main.pkl" "$work/official-comparison.json"
