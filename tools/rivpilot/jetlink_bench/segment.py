"""Archived-input adapter: recorded segments (rlog, road and wide road video) to an input pack.

For every model run the car logged, it rebuilds what modeld fed the model for that frame:

  * the two camera frames the run used, found by frame id through the encode index, decoded from the recorded video
    and warped with the tree's own warp matrix and the calibration in force at that moment;
  * the desire pulse, from the lane-change state the previous run logged (DesireHelper sets a lane-change desire
    while a change is starting) and modeld's rising-edge rule;
  * the traffic convention, from the driver monitoring state's isRHD;
  * the action times, from the logged lateral delay, the car's longitudinal actuator delay and this tree's
    lateral_timing rule.

and it keeps what the car's own model output for the same frame, so a replay can be held to it.

What it cannot rebuild, and so where a replay differs from the drive: the video is the lossy recording, not the
sensor frame the model saw; turn desires are not logged (they stay zero, which matters in turns); the action times
follow this tree's rules, which older builds did not share; and the model history starts empty at the first frame.

Needs pycapnp, zstandard, av and numpy, and runs from a checkout (the schema and the warp matrix come from it).
"""
import bisect
import importlib
import io
import re
from pathlib import Path
from typing import Any

import numpy as np

from tools.rivpilot.jetlink_bench.pack import PackWriter, continuity

ROOT = Path(__file__).resolve().parents[3]
MODEL_W, MODEL_H = 512, 256
DESIRE_LEN = 8
DT_MDL = 0.05
LONG_SMOOTH_SECONDS = 0.3
T_IDXS = np.array([10.0 * (i / 32) ** 2 for i in range(33)])
PLAN_HORIZON_S = float(T_IDXS[-1])
WANTED = ('modelV2', 'extrinsicsCalibration', 'narrowRoadEncodeIdx', 'wideRoadEncodeIdx', 'carState', 'narrowRoadCameraState',
          'deviceState', 'driverMonitoringState', 'lateralDelay', 'carParams')


def read_events(path: str | Path, schema_dir: Path, car_schema_dir: Path):
  """(name, event) for the events this adapter uses, in log order."""
  capnp: Any = importlib.import_module('capnp')
  capnp.remove_import_hook()
  log = capnp.load(str(schema_dir / 'log.capnp'), imports=[str(schema_dir), str(car_schema_dir), str(Path(str(capnp.__file__)).parent)])
  raw = Path(path).read_bytes()
  if str(path).endswith('.zst'):
    zstandard: Any = importlib.import_module('zstandard')
    raw = zstandard.ZstdDecompressor().stream_reader(io.BytesIO(raw)).read()
  for event in log.Event.read_multiple_bytes(raw, traversal_limit_in_words=2 ** 63 - 1):
    try:
      which = event.which()
    except Exception:  # a field this schema does not know
      continue
    if which in WANTED:
      yield which, event


def decode_video(path: str | Path):
  """(index, Y, U, V) planes of each frame of a recorded .hevc, in file order."""
  av: Any = importlib.import_module('av')
  with av.open(str(path), format='hevc') as container:
    stream = container.streams.video[0]
    stream.codec_context.thread_type = 'AUTO'
    for index, frame in enumerate(container.decode(stream)):
      planes = frame.to_ndarray(format='yuv420p')
      h, w = frame.height, frame.width
      yield index, planes[:h], planes[h:h + h // 4].reshape(h // 2, w // 2), planes[h + h // 4:].reshape(h // 2, w // 2)


def warp_plane(plane: np.ndarray, matrix: np.ndarray, width: int, height: int) -> np.ndarray:
  """Nearest-neighbour perspective sample clipped to the plane's edges, in float32 as modeld's warp computes it."""
  h_src, w_src = plane.shape
  m = matrix.astype(np.float32)
  x = np.tile(np.arange(width, dtype=np.float32), height)
  y = np.repeat(np.arange(height, dtype=np.float32), width)
  src_w = m[2, 0] * x + m[2, 1] * y + m[2, 2]
  src_x = (m[0, 0] * x + m[0, 1] * y + m[0, 2]) / src_w
  src_y = (m[1, 0] * x + m[1, 1] * y + m[1, 2]) / src_w
  xi = np.clip(np.round(src_x), 0, w_src - 1).astype(np.int64)
  yi = np.clip(np.round(src_y), 0, h_src - 1).astype(np.int64)
  return plane[yi, xi]


def warp_frame(y: np.ndarray, u: np.ndarray, v: np.ndarray, matrix: np.ndarray) -> np.ndarray:
  """One camera frame to the model's (6, 128, 256) input, as modeld's frame_prepare and frames_to_tensor do."""
  matrix_uv = matrix.astype(np.float32) * np.array([[1, 1, .5], [1, 1, .5], [2, 2, 1]], dtype=np.float32)
  yuv = np.concatenate([warp_plane(y, matrix, MODEL_W, MODEL_H), warp_plane(u, matrix_uv, MODEL_W // 2, MODEL_H // 2),
                        warp_plane(v, matrix_uv, MODEL_W // 2, MODEL_H // 2)]).reshape(MODEL_H * 3 // 2, MODEL_W)
  h, w = MODEL_H, MODEL_W
  return np.stack([yuv[0:h:2, 0::2], yuv[1:h:2, 0::2], yuv[0:h:2, 1::2], yuv[1:h:2, 1::2],
                   yuv[h:h + h // 4].reshape(h // 2, w // 2), yuv[h + h // 4:h + h // 2].reshape(h // 2, w // 2)])


def lateral_timing(brand: str, v_ego: float, delay: float) -> float:
  """The lateral lookahead this tree's modeld uses (drive_helpers.lateral_timing): Rivian adds a low-speed filter time."""
  tau = float(np.interp(v_ego, [2.0, 8.0], [0.4, 0.0])) if brand == 'rivian' else 0.0
  return delay + tau


def off_the_plan(value: float | None) -> bool:
  """Is this not a time a plan can be read at, as the float32 a pack stores? 1e-50 is above zero as given and zero
  once stored; a time past the plan's end would be read as its last instant."""
  if value is None:
    return False
  with np.errstate(over='ignore'):
    stored = np.float32(value)
  return not bool(np.isfinite(stored) and 0 < stored <= np.float32(PLAN_HORIZON_S))


def accel_from_plan(velocity: np.ndarray, acceleration: np.ndarray, action_t: float) -> float:
  """The acceleration a plan asks for at `action_t` (drive_helpers.get_accel_from_plan, before smoothing and limits)."""
  if off_the_plan(action_t):
    raise ValueError(f"an action time of {action_t} s is not a time on the plan (above 0, at most {PLAN_HORIZON_S:g} s)")
  return float(2 * (np.interp(action_t, T_IDXS, velocity) - velocity[0]) / action_t - acceleration[0])


class _Latest:
  """The most recent value of a logged signal at or before a time."""

  def __init__(self):
    self.times: list[int] = []
    self.values: list[Any] = []

  def add(self, t: int, value: Any) -> None:
    self.times.append(t)
    self.values.append(value)

  def at(self, t: int, default: Any = None) -> Any:
    """The value in force at `t`; before the first one, the first; `default` when there is none at all."""
    if not self.values:
      return default
    return self.values[max(bisect.bisect_right(self.times, t) - 1, 0)]


def named_as_one_route(directories: list[Path], logged_segments: list[int]) -> bool:
  """Directory names, where every one follows the route convention `<route>--<number>`, must agree with each other and
  with the segment numbers their logs hold. False when the names follow no convention and so say nothing."""
  named = [re.fullmatch(r'(.+)--(\d+)', directory.name) for directory in directories]
  if not all(named):
    return False
  routes = {match.group(1) for match in named if match}
  numbers = [int(match.group(2)) for match in named if match]
  if len(routes) != 1:
    raise ValueError('the segment directories name different drives')
  if numbers != list(logged_segments):
    raise ValueError(f"the directories are named as segments {numbers}, their logs hold segments {list(logged_segments)}")
  return True


def make_pack(segment_dirs: str | Path | list[str] | list[Path], out_dir: str | Path, label: str = '', schema_dir: Path | None = None,
              car_schema_dir: Path | None = None, lat_action_t: float | None = None, long_action_t: float | None = None,
              max_frames: int | None = None, skip_frames: int = 0) -> dict:
  """Write one pack from segment directories that each hold rlog.zst, fcamera.hevc and ecamera.hevc. Returns pack.json's content.

  Several directories must be consecutive segments of one drive, in order: the pack then runs through them without a
  break, which gives a stretch near the start of a segment the history the car's model had.

  That they are one drive is checked as far as the logs allow, not assumed: the segment numbers must follow on, and
  over all the model runs read the frame ids must rise and keep step with the log clock, which two drives spliced
  together do not. Where the directories are named as a route's are (`<route>--<number>`), every one must name the
  same route and the segment its log holds. The pack records how many camera frames had no model run and how many
  runs had no recorded frame; a hole longer than a second, or any break in order, stops the pack from being written.

  This shows the frames are one unbroken stretch. It does not show which drive that is: the pack takes that from
  where the caller found the directories, and records in its notes which of the checks above it could make.
  """
  for name, value in (('lateral', lat_action_t), ('longitudinal', long_action_t)):
    # an action time is where on the plan a request is read: a time the plan does not cover is no action time
    if off_the_plan(value):
      with np.errstate(over='ignore'):
        stored = float(np.float32(value))
      raise ValueError(f"a {name} action time of {value} s (stored as {stored:g}) is not a time on the plan (above 0, at most {PLAN_HORIZON_S:g} s)")
  camera: Any = importlib.import_module('openpilot.common.transformations.camera')
  model_tf: Any = importlib.import_module('openpilot.common.transformations.model')
  directories = [Path(segment_dirs)] if isinstance(segment_dirs, (str, Path)) else [Path(d) for d in segment_dirs]
  schema_dir = schema_dir or ROOT / 'openpilot' / 'cereal'
  car_schema_dir = car_schema_dir or ROOT / 'opendbc_repo' / 'opendbc' / 'car'

  runs: list[dict] = []
  encode: dict[str, dict[int, tuple[int, int]]] = {'narrow': {}, 'wide': {}}
  calibration, v_ego, is_rhd, lateral_delay = _Latest(), _Latest(), _Latest(), _Latest()
  sensor = device_type = brand = None
  long_delay = None
  videos: dict[int, Path] = {}
  for directory in directories:
    rlog = next((p for p in (directory / 'rlog.zst', directory / 'rlog') if p.exists()), None)
    if rlog is None:
      raise FileNotFoundError(f"no rlog in {directory}")
    recorded_here: list[int] = []
    for which, event in read_events(rlog, schema_dir, car_schema_dir):
      message, t = getattr(event, which), event.logMonoTime
      if which == 'modelV2':
        leads = list(message.leadsV3)
        runs.append({'t': t, 'frame_id': message.frameId, 'frame_id_extra': message.frameIdExtra,
                     'position': np.array(message.position.x, np.float32), 'velocity': np.array(message.velocity.x, np.float32),
                     'acceleration': np.array(message.acceleration.x, np.float32),
                     'desired_acceleration': message.action.desiredAcceleration, 'desired_curvature': message.action.desiredCurvature,
                     'lead_prob': np.array([lead.prob for lead in leads] + [np.nan] * (3 - len(leads)), np.float32)[:3],
                     'lead_x': np.float32(leads[0].x[0]) if leads and len(leads[0].x) else np.float32(np.nan),
                     'lane_change_state': int(message.meta.laneChangeState.raw), 'lane_change_direction': int(message.meta.laneChangeDirection.raw),
                     'frame_drop': message.frameDropPerc})
      elif which == 'extrinsicsCalibration':
        calibration.add(t, np.array(message.rpyCalib, np.float32))
      elif which == 'narrowRoadEncodeIdx':
        encode['narrow'][message.frameId] = (message.segmentNum, message.segmentId)
        recorded_here.append(message.segmentNum)
      elif which == 'wideRoadEncodeIdx':
        encode['wide'][message.frameId] = (message.segmentNum, message.segmentId)
      elif which == 'carState':
        v_ego.add(t, message.vEgo)
      elif which == 'driverMonitoringState':
        is_rhd.add(t, bool(message.isRHD))
      elif which == 'lateralDelay':
        lateral_delay.add(t, message.lateralDelay)
      elif which == 'narrowRoadCameraState' and sensor is None:
        sensor = str(message.sensor)
      elif which == 'deviceState' and device_type is None:
        device_type = str(message.deviceType)
      elif which == 'carParams' and brand is None:
        brand, long_delay = str(message.brand), float(message.longitudinalActuatorDelay)
    if not recorded_here:
      raise ValueError(f"{directory}: the log names no recorded road frames")
    # a log's first frames can belong to the segment before; the video beside it holds the segment most of them name
    number = max(set(recorded_here), key=recorded_here.count)
    if videos and number != max(videos) + 1:
      raise ValueError(f"{directory} is segment {number}: not the one after segment {max(videos)}")
    videos[number] = directory

  if not runs or not calibration.times:
    raise ValueError('the logs have no model runs or no calibration')
  identity_checks = ['segment numbers in the logs follow on', 'frame ids rise', 'frame count keeps step with the log clock']
  if named_as_one_route(directories, sorted(videos)):
    identity_checks.append('directory names agree on one route and on the segment numbers in the logs')
  logged_runs = continuity(np.array([run['frame_id'] for run in runs]), np.array([run['t'] for run in runs]))
  if not logged_runs['continuous']:
    raise ValueError('the segments are not one continuous stretch of one drive: ' + '; '.join(logged_runs['problems']))
  cameras = camera.DEVICE_CAMERAS[(device_type or 'unknown', sensor or 'unknown')]
  def frames(path: Path):
    """index -> planes, decoding forward as asked and forgetting what is behind."""
    source, kept = decode_video(path), {}

    def get(index: int):
      while index not in kept:
        i, *planes = next(source)
        kept[i] = planes
        for old in [k for k in kept if k < i - 8]:
          del kept[old]
      return kept[index]
    return get

  narrow = {number: frames(directory / 'fcamera.hevc') for number, directory in videos.items()}
  wide = {number: frames(directory / 'ecamera.hevc') for number, directory in videos.items()}
  chosen: list[tuple[dict, np.ndarray, np.ndarray, float]] = []
  previous_desire = np.zeros(DESIRE_LEN, np.float32)
  previous_run: dict | None = None
  skipped = usable = 0
  for run in runs:
    n_index, w_index = encode['narrow'].get(run['frame_id']), encode['wide'].get(run['frame_id_extra'])
    if n_index is None or w_index is None or n_index[0] not in videos or w_index[0] not in videos:
      skipped += 1
      previous_run = run
      continue
    # the desire modeld held when it ran this frame is the one DesireHelper set after the run before
    desire = np.zeros(DESIRE_LEN, np.float32)
    if previous_run is not None and previous_run['lane_change_state'] == 2 and previous_run['lane_change_direction'] in (1, 2):
      desire[3 if previous_run['lane_change_direction'] == 1 else 4] = 1   # laneChangeStarting: left or right
    pulse = np.where(desire - previous_desire > .99, desire, 0).astype(np.float32)
    previous_desire, previous_run = desire, run
    if usable < skip_frames:
      usable += 1
      if pulse.any():
        previous_desire = desire - pulse   # a pulse that fell in the part left out was never sent
      continue
    usable += 1

    rpy = calibration.at(run['t'])
    main = model_tf.get_warp_matrix(rpy, cameras.narrow_road.intrinsics, False).astype(np.float32)
    extra = model_tf.get_warp_matrix(rpy, cameras.wide_road.intrinsics, True).astype(np.float32)
    warped = np.stack([warp_frame(*narrow[n_index[0]](n_index[1]), main), warp_frame(*wide[w_index[0]](w_index[1]), extra)])

    speed = max(float(v_ego.at(run['t'], 0.0)), 0.0)
    lat_t = lat_action_t if lat_action_t is not None else lateral_timing(brand or '', speed, float(lateral_delay.at(run['t'], 0.0))) + 1.5 * DT_MDL
    long_t = long_action_t if long_action_t is not None else (long_delay or 0.0) + LONG_SMOOTH_SECONDS + 1.5 * DT_MDL
    for name, value in (('lateral', lat_t), ('longitudinal', long_t)):
      # the times worked out from the car's own delays are held to the plan as the ones given on the command line are
      if off_the_plan(value):
        raise ValueError(f"frame {run['frame_id']}: the {name} action time worked out from the log is {value} s, not a time on the plan "
                         + f"(above 0, at most {PLAN_HORIZON_S:g} s): give --{'lat' if name == 'lateral' else 'long'}-action-t")
    convention = np.zeros(2, np.float32)
    convention[int(bool(is_rhd.at(run['t'], False)))] = 1
    packed = np.concatenate([pulse, convention, np.array([lat_t, long_t], np.float32)])

    chosen.append((run, warped, packed, speed))
    if max_frames is not None and len(chosen) >= max_frames:
      break

  if not chosen:
    raise ValueError('no frame was left to write: every model run was skipped or left out')
  written = continuity(np.array([run['frame_id'] for run, *_ in chosen]), np.array([run['t'] for run, *_ in chosen]))
  if not written['continuous']:
    raise ValueError('the frames to write are not one continuous stretch: ' + '; '.join(written['problems']))
  writer = PackWriter(out_dir, (2, 6, MODEL_H // 2, MODEL_W // 2), label)
  for run, warped, packed, speed in chosen:
    long_t = float(packed[-1])
    writer.add(run['frame_id'], warped, packed, {
      'mono_time': np.int64(run['t']), 'v_ego': np.float32(speed), 'position': run['position'], 'velocity': run['velocity'],
      'acceleration': run['acceleration'], 'desired_acceleration': np.float32(run['desired_acceleration']),
      'desired_curvature': np.float32(run['desired_curvature']), 'lead_prob': run['lead_prob'], 'lead_x': run['lead_x'],
      'plan_acceleration': np.float32(accel_from_plan(run['velocity'], run['acceleration'], long_t)) if len(run['velocity']) == 33 else np.float32(np.nan),
      'frame_drop': np.float32(run['frame_drop'])})
  return writer.close({'model_runs_logged': len(runs), 'runs_without_a_recorded_frame': skipped, 'segments': len(videos), 'frames_left_out': skip_frames,
                       'continuity': written, 'continuity_of_all_logged_runs': logged_runs,
                       'drive_identity': {'checked': identity_checks, 'not_checked': 'which drive this is: no identifier inside the logs is read'},
                       'runs_reporting_dropped_frames': int(sum(run['frame_drop'] > 0 for run, *_ in chosen)),
                       'sensor': sensor, 'device_type': device_type,
                       'brand': brand, 'action_t_overridden': lat_action_t is not None or long_action_t is not None,
                       'turn_desires': 'not logged, left at zero'})
