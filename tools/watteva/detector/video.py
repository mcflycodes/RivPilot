"""PyAV video frame sampler for comma four `fcamera.hevc` segments."""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import av
import numpy as np

COMMA_CAMERA_FPS = 20.0


@dataclass(frozen=True)
class SampledFrame:
  frame_index: int
  timestamp_s: float
  rgb: np.ndarray


def decode_sampled_frames(
  video_path: Path,
  sample_fps: float = 4.0,
  source_fps: float = COMMA_CAMERA_FPS,
  start_s: float = 0.0,
  end_s: float | None = None,
  max_frames: int | None = None,
  decode_threads: int | None = None,
) -> Iterator[SampledFrame]:
  """Decode frames from `fcamera.hevc` (or any PyAV-readable video) at `sample_fps`.

  Raw Annex-B `fcamera.hevc` streams have no container PTS timestamps, so frame
  time is computed deterministically from the 20 Hz sensor frame index (`idx / source_fps`).
  `decode_threads` caps libav's decoder threads (default: libav picks, about one per core).
  """
  if sample_fps <= 0.0:
    raise ValueError("sample_fps must be > 0")
  stride = max(1, int(round(source_fps / sample_fps)))

  yielded = 0
  with av.open(str(video_path)) as container:
    stream = container.streams.video[0]
    stream.thread_type = "AUTO"
    if decode_threads is not None:
      stream.codec_context.thread_count = max(1, decode_threads)
    for idx, frame in enumerate(container.decode(stream)):
      ts = idx / source_fps
      if ts + 1e-6 < start_s:
        continue
      if end_s is not None and ts - 1e-6 > end_s:
        break
      if idx % stride != 0:
        continue
      rgb = frame.to_ndarray(format="rgb24")
      yield SampledFrame(frame_index=idx, timestamp_s=round(ts, 3), rgb=rgb)
      yielded += 1
      if max_frames is not None and yielded >= max_frames:
        break
