import re
from pathlib import Path

DEFAULT_ARCHIVE = Path("./archive")
DEVICE_ROOT = "/data/media/0/realdata"
SEGMENT = re.compile(r"([0-9a-f]{8}--[0-9a-f]{10})--([0-9]+)")
LOGS = frozenset(f"{name}.{ext}" for name in ("qlog", "rlog") for ext in ("bz2", "zst")) | {"qlog", "rlog"}
CAMERAS = frozenset({"fcamera.hevc", "ecamera.hevc", "qcamera.ts", "qcamera.hevc"})
# Fictional example routes only; replace locally with your own references.
REFERENCES = {
  "f0000001": "Synthetic tunnel reference (fictional test route).",
  "f0000002": "Synthetic tunnel reference (fictional test route).",
  "f0000003": "Synthetic tunnel reference (fictional test route).",
  "f0000004": "Synthetic tunnel reference (fictional test route).",
  "f0000005": "Synthetic tunnel reference (fictional test route).",
  "f0000006": "Synthetic tunnel reference (fictional test route).",
  "f0000007": "Synthetic tunnel reference (fictional test route).",
  "f0000008": "Synthetic tunnel reference (fictional test route).",
  "f0000009": "Synthetic tunnel reference (fictional test route).",
  "f000000a": "Synthetic tunnel reference (fictional test route).",
}
