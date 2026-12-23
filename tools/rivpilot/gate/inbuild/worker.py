#!/usr/bin/env python3
"""Build gate worker: replay one scenario through one build and write its decoded signals.

The runner (run.py) starts this file with the interpreter of the build under test and that build's tree as
the working directory, so every openpilot import below resolves to that build. The worker only needs the
standard library, numpy and the build itself: it must run unchanged in an older tree that does not have the
gate. Everything it needs to know comes from the job file.

The replay engine is the build's own selfdrive/test/process_replay. The worker adds what that engine leaves
out for this fork: the sunnypilot companion services between the processes, the device's params, the
CarParams card really publishes, and a warm start for state the car port keeps from earlier in the drive.

Output is neutral: plain float arrays keyed by name, so the comparison never needs either build's schema.

A replay that cannot be trusted is an error, never a quieter result: no DBC for a brand that has a wire
profile, a profile signal the DBC lacks, a build that identifies the car differently from the recording, a
process started without the CarParams card published. The result is written last and in one step, and it
carries the nonce of the job that asked for it, so the runner can tell it from anything left by an earlier run.
"""
import argparse
import base64
import contextlib
import hashlib
import importlib
import itertools
import json
import os
import re
import sys
import time
import traceback
from pathlib import Path
from typing import Any

import numpy as np

HERE = Path(__file__).resolve().parent
WARM_START = "warm_start"
WARM_ENV = "RIVPILOT_GATE_WARM_START"
CAR_PARAMS_KEYS = ("CarParams", "CarParamsSP")
CAR_PARAMS_WAIT_S = 20.0
# The recorded controller state a seed is taken from has to be the last one before what is judged, and has to
# belong to a control cycle: older than this it is stale and nothing is seeded.
SEED_MAX_AGE_S = 0.05
SEED_CYCLE_MAX_AGE_S = 0.02
# What the recording shows of the start has to be from the start: the frames of its first control cycles.
START_EVIDENCE_MAX_AGE_S = 0.05
# The Rivian planner's own reader of the car's CAN, for the speed limit the camera shows (warm_start.camera_can),
# and the longest the model messages of a replay may lie apart for the drive to be whole up to the window.
CAMERA_READER = "openpilot.selfdrive.controls.lib.rivian_speed"
CAMERA_GAP_NS = 1_000_000_000
# What a drive's start looks like in a recording, with room: in the recordings looked at (this car's, public
# and not) the first model message comes within seconds of the mark of the drive's start, and never more
# than a third of this after it; the car's messages begin before that mark, and no two of them lie more than
# about a third of this apart.
CAMERA_START_NS = 20_000_000_000
CAMERA_CAN_GAP_NS = 100_000_000
STEER_START_NS = 1_000_000_000  # the first second of the replay: by then the rack has to have been seen steering (warm_start.py)
PERMISSION_EVIDENCE_MAX_AGE_S = 0.25
# s, a steering frame is of the request before it when it follows within two control cycles. Requests and
# sendcan messages both come at 100 Hz, and a frame follows the request it carries out within the same cycle
# (a few ms). One cycle more is left for a request the log does not have; beyond that the frame is of some
# later moment than the request, and START_EVIDENCE_MAX_AGE_S alone would pair them up to five cycles apart.
STEER_SEED_CYCLE_S = 0.02
CARD_HZ = 100
# A line the worker prints that starts with this is for the runner alone: the texts it has to keep out of
# everything it writes. The runner never writes the line itself.
SECRETS_LINE = "\x1egate-keep-out:"
# Numbers to keep out of what is written that say nothing of whose car the recording is: those of a recording
# that is refused because its segments are of more than one car, or of which one number cannot be read.
KEEP_OUT_LINE = "\x1egate-keep-out-only:"
# and with it, on a line of its own before it: the digest of every segment's bytes as this worker read them, and
# whether each was read to its end. What the worker says of the car is said of those bytes and no others.
READ_LINE = "\x1egate-read:"
# A vehicle identification number: 17 characters, no I, O or Q, at least one letter. In either case, because a
# label or a file name may hold one in lower case, and standing alone between anything that is not a letter or
# a digit: an underscore sets one apart as a space does.
VIN_RE = re.compile(r"(?<![A-Za-z0-9])(?=[A-HJ-NPR-Z0-9]*[A-HJ-NPR-Z])[A-HJ-NPR-Z0-9]{17}(?![A-Za-z0-9])", re.IGNORECASE)

# Services the upstream replay configs do not wire up. Names missing from a build's service list are skipped.
EXTRA_SERVICES = {
  "card": {"pubs": ["carControlSP", "longitudinalPlanSP", "vehicleParameters"], "subs": ["carStateSP", "carParamsSP"]},
  "controlsd": {"pubs": ["lateralDelay", "radarState", "selfdriveStateSP", "lateralManeuverPlan"], "subs": ["carControlSP"]},
  "plannerd": {"pubs": ["carStateSP", "selfdriveStateSP", "liveMapDataSP", "gpsLocationExternal", "gpsLocation"], "subs": ["longitudinalPlanSP"]},
  "radard": {"pubs": [], "subs": []},
  "paramsd": {"pubs": [], "subs": []},
}

# Params the engine or card own; the device's copy must not replace them.
ENGINE_PARAMS = {"CarParams", "CarParamsSP", "CarParamsCache", "CarParamsSPCache", "FirmwareQueryDone", "ObdMultiplexingEnabled", "ObdMultiplexingChanged"}

# name -> path below the message's union field. A missing field becomes NaN, so older schemas still load.
FIELDS = {
  "carState": {
    "vEgo": "vEgo", "aEgo": "aEgo", "steeringAngleDeg": "steeringAngleDeg", "steeringRateDeg": "steeringRateDeg",
    "steeringPressed": "steeringPressed", "steeringTorque": "steeringTorque", "brakePressed": "brakePressed",
    "gasPressed": "gasPressed", "standstill": "standstill", "cruiseEnabled": "cruiseState.enabled",
    "leftBlinker": "leftBlinker", "rightBlinker": "rightBlinker", "canValid": "canValid",
  },
  "carControl": {
    "enabled": "enabled", "latActive": "latActive", "longActive": "longActive", "accel": "actuators.accel",
    "curvature": "actuators.curvature", "steeringAngleDeg": "actuators.steeringAngleDeg", "torque": "actuators.torque",
  },
  "carOutput": {
    "steeringAngleDeg": "actuatorsOutput.steeringAngleDeg", "accel": "actuatorsOutput.accel", "torque": "actuatorsOutput.torque",
  },
  "controlsState": {"desiredCurvature": "desiredCurvature", "curvature": "curvature", "uiAccelCmd": "uiAccelCmd"},
  "longitudinalPlan": {"aTarget": "aTarget", "shouldStop": "shouldStop", "hasLead": "hasLead", "allowThrottle": "allowThrottle", "fcw": "fcw"},
  "longitudinalPlanSP": {"vTarget": "vTarget"},  # the speed the planner holds the car to, the camera's ceiling included
  "radarState": {
    **{f"lead{i}.{k}": f"{name}.{v}" for i, name in enumerate(("leadOne", "leadTwo"))
       for k, v in {"status": "present|status", "dRel": "dRel", "vRel": "vRel", "vLead": "vLead", "aLeadK": "aLeadK", "modelProb": "modelProb",
                    "radar": "radar", "radarTrackId": "radarTrackId"}.items()},
  },
  "vehicleParameters": {
    "angleOffsetDeg": "angleOffsetDeg", "angleOffsetAverageDeg": "angleOffsetAverageDeg", "steerRatio": "steerRatio",
    "stiffnessFactor": "stiffnessFactor", "roll": "roll", "valid": "valid",
  },
  "modelV2": {
    "desiredCurvature": "action.desiredCurvature", "desiredAcceleration": "action.desiredAcceleration", "shouldStop": "action.shouldStop",
    "laneLeftY": "laneLines[1].y[0]", "laneRightY": "laneLines[2].y[0]", "laneLeftProb": "laneLineProbs[1]", "laneRightProb": "laneLineProbs[2]",
  },
  "selfdriveState": {"enabled": "enabled", "active": "active"},
  "selfdriveStateSP": {"madsEnabled": "mads.enabled", "madsActive": "mads.active", "madsAvailable": "mads.available"},
}


def redact(text, secrets=()):
  """Text that may leave the work directory: the vehicle's identification number never goes with it."""
  text = str(text)
  for secret in sorted({str(s) for s in secrets if s and len(str(s)) >= 6}, key=len, reverse=True):
    text = re.sub(re.escape(secret), "[redacted]", text, flags=re.IGNORECASE)
  return VIN_RE.sub("[VIN]", text)


LONG_RUN_RE = re.compile(r"[A-Za-z0-9]{17,}")
NOT_A_NUMBER_RE = re.compile(r"[0-9a-f]+|[A-Za-z]+")


def redact_unknown(text, secrets=()):
  """Text that may leave the work directory when the car's number is not known. A number that stands by
  itself is recognised by its shape. One run together with other letters or digits is not, and can only be
  found by value, so without the value every unbroken run of 17 or more letters and digits goes. Two kinds of
  run are left, because no identification number is written that way: a word, which has no digit (a number
  ends in its serial digits), and a run of nothing but digits and the lower-case letters a to f, which is how
  the gate itself writes commits and digests."""
  return LONG_RUN_RE.sub(lambda m: m.group(0) if NOT_A_NUMBER_RE.fullmatch(m.group(0)) else "[withheld]", redact(text, secrets))


def redact_all(value, secrets=(), hide=None):
  """Every text in a result, keys included: a label or a scenario id is written back as it came in otherwise.
  hide: how a text is cleared, redact unless the car's number is not known (redact_unknown)."""
  hide = hide or redact
  if isinstance(value, str):
    return hide(value, secrets)
  if isinstance(value, dict):
    return {redact_all(k, secrets, hide): redact_all(v, secrets, hide) for k, v in value.items()}
  if isinstance(value, list | tuple):
    return [redact_all(v, secrets, hide) for v in value]
  return value


def owner_only(path, flags):
  """An opener for open(): a file this makes is made for its owner alone, whatever the umask. What a replay
  writes holds what a recorded drive holds, and is not for everyone on the host to read (see gate/private.py,
  which this file cannot import: it runs by itself in the build's tree)."""
  return os.open(path, flags, 0o600)


def write_atomic(path, data):
  """The file appears complete or not at all."""
  path = Path(path)
  tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
  with open(tmp, "wb", opener=owner_only) as f:
    f.write(data)
    f.flush()
    os.fsync(f.fileno())
  os.replace(tmp, path)


def step(obj, part):
  """One path part: a field name, optionally indexed (name[2])."""
  name, _, index = part.partition("[")
  obj = getattr(obj, name)
  return obj[int(index[:-1])] if index else obj


def read(obj, path):
  """Follow a dotted path. The last part may list alternatives (a|b) for fields renamed between schemas."""
  *parents, leaf = path.split(".")
  for part in parents:
    obj = step(obj, part)
  names = leaf.split("|")
  for name in names[:-1]:
    try:
      return float(step(obj, name))
    except Exception:
      continue
  return float(step(obj, names[-1]))


class Series:
  """Collects (time, values) rows per service and turns them into arrays."""

  def __init__(self, prefix):
    self.prefix = prefix
    self.rows = {}

  def add(self, name, t, values):
    self.rows.setdefault(name, []).append((t, *values))

  def arrays(self, columns):
    """The rows of each source as they were added. They are not put in order here: a source whose own rows go
    back in time did not say what it said in that order, and sorting them would make a series of it that no
    process ever published. That is refused (the recording's side is looked at before it is merged, see
    load_messages; a replay's outputs here)."""
    out = {}
    for name, rows in self.rows.items():
      data = np.array(rows, dtype=np.float64)
      if np.any(np.diff(data[:, 0]) < 0):
        raise RuntimeError(f"{self.prefix}/{name} goes back in time: its own messages are not in the order of their times")
      out[f"{self.prefix}/{name}/t"] = data[:, 0]
      for i, column in enumerate(columns[name], 1):
        out[f"{self.prefix}/{name}/{column}"] = data[:, i]
    return out


class WireDecoder:
  """Decodes the configured signals from the frames a build asked to send.

  Columns per signal: the profile's fields, with "enable" turned into 1 (on), 0 (off) or -1 (a value the
  profile does not define, which the car would read as something else), and "ok": the frame has the length
  the DBC gives it and its checksum is right."""

  def __init__(self, profile, dbc_name, dbc=None):
    self.signals: dict[tuple[int, int], dict[str, Any]] = {}
    self.missing = []
    self.names = sorted(profile["signals"]) if profile else []
    if not profile:
      return
    if dbc is None:
      if not dbc_name:
        raise RuntimeError("this build names no DBC for the recorded car, so the frames it sends cannot be read")
      from opendbc.can.dbc import DBC
      dbc = DBC(dbc_name)
    for name, spec in profile["signals"].items():
      msg = dbc.name_to_msg.get(spec["message"])
      if msg is None or any(s not in msg.sigs for s in spec["fields"].values()):
        self.missing.append(name)
        continue
      checks = [s for s in msg.sigs.values() if getattr(s, "calc_checksum", None) is not None]
      hit: dict[str, Any] = {
        "name": name, "fields": list(spec["fields"]), "sigs": [msg.sigs[s] for s in spec["fields"].values()], "size": msg.size, "checks": checks,
        "on": {float(v) for v in spec.get("enable_on", [1])}, "off": {float(v) for v in spec.get("enable_off", [0])}}
      self.signals[(msg.address, spec["bus"])] = hit
    if self.missing:
      raise RuntimeError(f"the DBC of this build ({dbc_name}) lacks the wire signals of: {', '.join(sorted(self.missing))}")
    # "ok" says a frame has its length and a right checksum. For a message the DBC gives no checksum that can be
    # worked out, it would say so of frames nobody checked: such a signal is not read, unless the profile says
    # that its message carries none ("checksum": false) and ok is then its length alone.
    unchecked = sorted(hit["name"] for hit in self.signals.values() if not hit["checks"] and profile["signals"][hit["name"]].get("checksum", True))
    if unchecked:
      raise RuntimeError(f"the DBC of this build ({dbc_name}) gives no checksum to verify for the wire signals of: {', '.join(unchecked)}: "
                         + "that their frames are sound cannot be vouched for")

  def columns(self):
    return {hit["name"]: [*hit["fields"], "ok", "msgValid"] for hit in self.signals.values()}

  @staticmethod
  def raw(sig, dat):
    raw = sig.get_raw_value(dat)
    if sig.is_signed and raw >= 1 << (sig.size - 1):
      raw -= 1 << sig.size
    return raw

  @classmethod
  def value(cls, sig, dat):
    return cls.raw(sig, dat) * sig.factor + sig.offset

  @classmethod
  def frame_ok(cls, hit, address, dat):
    if len(dat) != hit["size"]:
      return False
    return all(cls.raw(s, dat) == s.calc_checksum(address, s, bytearray(dat)) for s in hit["checks"])

  def decode(self, series, t, frames, valid=False):
    """Every frame of one sendcan message that the profile names, with whether the frame is well formed (ok)
    and whether the message that carried it was marked valid by its sender (msgValid). A caller that does not
    say the message was valid has frames that are not."""
    for frame in frames:
      hit = self.signals.get((frame.address, frame.src))
      if hit is not None:
        dat = bytes(frame.dat)
        values = []
        for field, sig in zip(hit["fields"], hit["sigs"], strict=True):
          value = self.value(sig, dat)
          if field == "enable":
            value = 1.0 if value in hit["on"] else 0.0 if value in hit["off"] else -1.0
          values.append(value)
        series.add(hit["name"], t, [*values, float(self.frame_ok(hit, frame.address, dat)), float(valid is True)])


def envelope_valid(m):
  """Whether the message was marked valid by the process that sent it. One that does not say is not."""
  try:
    return m.valid is True
  except Exception:
    return False


def extract(msgs, prefix, wire, wanted=None):
  # Each source in its own order, before anything is taken apart: a message of frames to send is split into one
  # series for each signal it carries, and a frame message that went back in time would leave signals that each
  # look in order, or one that is found out of order with no word of which message it came in.
  source_order(msgs, "the recording's" if prefix == "log" else "the replay's")
  series, wire_series = Series(prefix), Series(prefix + "/wire")
  columns = {}
  for m in msgs:
    which = m.which()
    t = m.logMonoTime / 1e9  # (divided: the number of seconds nearest to the nanoseconds, which times 1e-9 is not)
    if which == "sendcan":
      wire.decode(wire_series, t, m.sendcan, envelope_valid(m))
      continue
    spec = FIELDS.get(which)
    if spec is None or (wanted is not None and which not in wanted):
      continue
    columns.setdefault(which, [*spec, "msgValid"])
    body = getattr(m, which)
    values = []
    for path in spec.values():
      try:
        values.append(read(body, path))
      except Exception:
        values.append(np.nan)
    series.add(which, t, [*values, float(m.valid)])
  out = series.arrays(columns)
  out.update(wire_series.arrays(wire.columns()))
  return out


def read_segment(segment):
  """The bytes of one recording, read once, and their digest. What is replayed is parsed from these bytes and
  no others, so the digest names what this replay read whatever happens to the file meanwhile."""
  if "://" in segment:
    from openpilot.tools.lib.filereader import FileReader
    with FileReader(segment) as f:
      data = f.read()
  else:
    with open(segment, "rb") as f:
      data = f.read()
  return bytes(data), hashlib.sha256(data).hexdigest()


def ns_of(seconds):
  """Seconds as whole nanoseconds, rounded: the log's times are whole nanoseconds, and a bound or an edge given
  in seconds is compared with them as one."""
  return int(round(float(seconds) * 1e9))


OUT_OF_ORDER = "{whose} {which} messages go back in time ({count} times): a source's own messages are in the order of their times"


def source_order(msgs, whose="the recording's"):
  """Refuse messages in which one source goes back in time. A recording holds its sources interleaved, each
  message where the logger got it, so a message of one source after a later one of another is how recordings
  are; they are merged by time for the replay. One source's own messages are in the order it sent them, and a
  recording in which they are not is not what the car said: merged by time it would read as if it were."""
  last, back = {}, {}
  for m in msgs:
    which, t = m.which(), int(m.logMonoTime)
    if t < last.get(which, t):
      back[which] = back.get(which, 0) + 1
    last[which] = max(t, last.get(which, t))
  if back:
    which = sorted(back)[0]
    raise RuntimeError(OUT_OF_ORDER.format(whose=whose, which=which, count=back[which]))


def load_messages(segments, t0, t1, cut=None, extent=None):
  """All messages of the listed segments, cut to [t0, t1] in log seconds, and the digest of each segment's
  bytes as read. carParams and initData are always kept: the engine reads the car from the first carParams,
  wherever it is.

  cut: a list that is given the place of every segment that was not read to its end. A log reader that meets
  events it cannot decode stops there and says so in a warning only: what it gives is then the start of the
  bytes named by the digest and not all of them, however little is missing. Nothing is replayed from such a
  recording and nothing is said of its car (whole_or_refused)."""
  import warnings
  from openpilot.tools.lib.logreader import LogReader
  if not callable(getattr(LogReader, "from_bytes", None)):
    raise RuntimeError("this build's log reader cannot read a recording from bytes, so what it read could not be named")
  msgs, digests = [], []
  for place, segment in enumerate(segments):
    data, digest_ = read_segment(segment)
    digests.append(digest_)
    with warnings.catch_warnings(record=True) as said:
      warnings.simplefilter("always")
      msgs.extend(LogReader.from_bytes(data))
    if said and cut is not None:
      cut.append(place)
  source_order(msgs)  # as they were read, before they are merged by time
  msgs.sort(key=lambda m: m.logMonoTime)
  if extent is not None and msgs:
    # what the recording given holds, whatever part of it the replay takes: [its first message, its last], ns
    extent[:] = [int(msgs[0].logMonoTime), int(msgs[-1].logMonoTime)]
  # (whole nanoseconds, as the log has them: 1.001 s is 1001000000 ns, which 1.001 * 1e9 is not)
  lo = -np.inf if t0 is None else ns_of(t0)
  hi = np.inf if t1 is None else ns_of(t1)
  return [m for m in msgs if lo <= m.logMonoTime <= hi or m.which() in ("carParams", "initData")], digests


def device_params(job, msgs):
  """Raw param bytes as they were on the device: the scenario's params file, else the log's own initData."""
  raw = {}
  for m in msgs:
    if m.which() == "initData":
      raw.update({e.key: bytes(e.value) for e in m.initData.params.entries})
      break
  for key, value in (job.get("params") or {}).items():
    raw[key] = base64.b64decode(value["b64"]) if isinstance(value, dict) else str(value).encode()
  return raw


class Replay:
  def __init__(self, job, msgs):
    from openpilot.selfdrive.test.process_replay import process_replay as pr
    from openpilot.cereal.services import SERVICE_LIST
    from openpilot.common.params import Params
    self.pr, self.services, self.Params = pr, SERVICE_LIST, Params
    self.job, self.msgs = job, msgs
    self.raw_params = device_params(job, msgs)
    self.custom = pr.get_custom_params_from_lr(msgs, "first")
    self.car_params = {}
    self.given = {}
    self.withheld = {}
    self.replayed_fingerprint = None
    self.notes = []
    self.unsettled = []
    self.applied_params = 0
    self.hooks = None
    self.cycles = 0
    self.camera_feed, unknown = camera_reader_state(self.services)
    self.unsettled.extend(unknown)

  def __deepcopy__(self, memo):
    # the engine deep-copies each config, callbacks included; they must keep pointing at this one replay
    return self

  def config(self, name):
    cfg = self.pr.get_process_config(name)
    extra = EXTRA_SERVICES.get(name, {})
    cfg.pubs = list(cfg.pubs) + [s for s in extra.get("pubs", []) if s in self.services and s not in cfg.pubs]
    cfg.subs = list(cfg.subs) + [s for s in extra.get("subs", []) if s in self.services and s not in cfg.subs]
    if name == "plannerd" and self.camera_feed and "can" not in cfg.pubs:
      # The recorded CAN, to the planner's own socket. The engine publishes what it has queued for a process
      # when the message that starts its cycle comes: each message as it is in the log, in the log's order.
      cfg.pubs.append("can")
    if name == "card" and self.job.get("car_state_from", "log") == "log":
      # Open loop: the measured car state is an input. Leaving card's copy unwired keeps the logged one
      # flowing to the other processes, including what card derives from earlier in the drive (set speed).
      cfg.subs = [s for s in cfg.subs if s not in ("carState", "carStateSP")]
    cfg.config_callback = self.write_device_params
    original = cfg.init_callback
    cfg.init_callback = self.card_init(original) if name == "card" else self.car_params_init(name, original)
    cfg.timeout = int(self.job.get("timeout_s", 120))
    if cfg.timeout <= 0:
      raise RuntimeError("timeout_s has to be a positive number of seconds")
    return cfg

  def write_device_params(self, params, cfg, lr):
    """The device's params, byte for byte, for every key this build knows. Runs inside the process's prefix."""
    known = {k.decode() if isinstance(k, bytes) else k for k in params.all_keys()}
    count = 0
    for key, value in self.raw_params.items():
      if key not in known or key in ENGINE_PARAMS or key in self.custom or not value:
        continue
      with open(params.get_param_path(key), "wb") as f:
        f.write(value)
      count += 1
    self.applied_params = count

  def card_init(self, original):
    """Keep what card published. The engine returns as soon as CarParams is there, and card writes
    CarParamsSP a moment later, so each one this build knows is waited for."""
    def init(rc, pm, msgs, fingerprint):
      original(rc, pm, msgs, fingerprint)
      params = self.Params()
      known = {k.decode() if isinstance(k, bytes) else k for k in params.all_keys()}
      self.car_params = read_params(params, [k for k in CAR_PARAMS_KEYS if k in known], CAR_PARAMS_WAIT_S)
    return init

  def car_params_init(self, name, original):
    """The engine builds CarParams for these processes itself and leaves out what card adds before it
    publishes. The process is already running and waits for CarParams, so no copy but card's may ever be in
    its params: it could read another one before card's replaced it.

    Whatever the engine's own step is called and however it is wrapped, it runs with a Params that takes no
    CarParams from it. Then, with the process still waiting, card's copy from this replay goes in, each file
    in one step, CarParams last because the processes wait for that one first. That the process had nothing
    else to read is checked, not assumed: the files must not exist before, and must hold card's bytes after.
    An engine this cannot be done with is not replayed."""
    def init(rc, pm, msgs, fingerprint):
      if "CarParams" not in self.car_params:
        raise RuntimeError(f"{name} would start without the CarParams of the replayed card: replay card in this stage or an earlier one")
      if original is not None:
        with withheld(self.pr, CAR_PARAMS_KEYS) as refused:
          original(rc, pm, msgs, fingerprint)
        if refused:
          self.withheld.setdefault(name, sorted(set(refused)))
      params = self.Params()
      for key in CAR_PARAMS_KEYS:
        if present(params.get_param_path(key)):
          raise RuntimeError(f"{name} had a {key} before the replayed card's was given to it, and may have started with that one")
      for key in reversed(CAR_PARAMS_KEYS):
        if key in self.car_params:
          write_atomic(params.get_param_path(key), self.car_params[key])
      # what is in the process's params now, read back from them
      received = {key: digest(read_file(params.get_param_path(key))) for key in CAR_PARAMS_KEYS if key in self.car_params}
      if received != {k: digest(v) for k, v in self.car_params.items()}:
        raise RuntimeError(f"{name} did not get the CarParams of the replayed card")
      self.given.setdefault(name, received)
    return init

  def check_identity(self, fingerprint, expected):
    """The car the replayed card settled on has to be the recorded one, and the one the manifest names."""
    replayed = car_params_fingerprint(self.car_params["CarParams"])
    self.replayed_fingerprint = replayed
    if replayed != fingerprint:
      raise RuntimeError(f"this build identifies the car as {replayed}, the recording as {fingerprint}")
    if expected is not None and replayed != expected:
      raise RuntimeError(f"this build identifies the car as {replayed}, the manifest expects {expected}")

  def settle_time(self, t_first):
    """Log time by which start-up transients are taken to be over: the window start, at most 20 s in."""
    window = self.job.get("window") or [None, None]
    start = t_first + 20.0 if window[0] is None else float(window[0])
    return min(max(start, t_first), t_first + 20.0)

  def warm_start(self, wire):
    """State from before the window, read from the log at the first replayed frame. See warm_start.py."""
    if self.hooks is None:
      self.hooks = {} if self.job.get("warm_start") is False else self.read_warm_start(wire)
    return self.hooks

  def read_warm_start(self, wire):
    t_first = next((m.logMonoTime for m in self.msgs if m.which() == "can"), None)
    if t_first is None:
      return {}
    card, controlsd = {}, {}
    permission, steering, why_not = start_evidence(self.msgs, t_first, wire)
    if permission:
      # the samples that show it, for the port to hold against the time of its own messages, and the cycles
      # they cover at the car port's rate
      card["lateral_permission"] = {"shown": permission, "max_age": ns_of(START_EVIDENCE_MAX_AGE_S),
                                    "until": int(t_first + ns_of(PERMISSION_EVIDENCE_MAX_AGE_S)),
                                    "frames": int(PERMISSION_EVIDENCE_MAX_AGE_S * CARD_HZ), "same_build": bool(self.job.get("made_recording"))}
    else:
      self.notes.append(f"warm start: the steering permission is not taken from the recording: {why_not}")
    if steering is not None:
      card["steer_channel"] = steering
    seed, why = seed_for(self.job, self.msgs, self.control_trigger())
    if seed is not None:
      controlsd["long_integrator"] = seed
    else:
      self.notes.append(f"warm start: no integral term is taken from the recording: {why}")
    hooks = {"card": card, "controlsd": controlsd}
    shown = {"card": sorted(hooks["card"]), "controlsd": sorted(controlsd)}
    self.notes.append(f"warm start from the log: {json.dumps(shown, sort_keys=True)}")
    return hooks

  def control_trigger(self):
    """The message that starts a control cycle in this build's engine, or None when it does not say."""
    try:
      return getattr(self.pr.get_process_config("controlsd").should_recv_callback, "trigger_msg_type", None)
    except Exception:
      return None

  def run(self, names, stderr_store, wire):
    if "card" in names and names[0] != "card":
      raise RuntimeError("card has to be the first process of its stage: the others start with the CarParams it publishes")
    if "card" not in names and "CarParams" not in self.car_params:
      raise RuntimeError(f"stage {names} needs the CarParams of the replayed card: replay card in an earlier stage")
    cfgs = [self.config(n) for n in names]
    warm = {k: v for k, v in self.warm_start(wire).items() if k in names and v}
    hooks = {k: dict(v) for k, v in warm.items()}
    feed = Path(self.job["out_dir"]) / "camera_can.jsonl" if self.camera_feed and "plannerd" in names else None
    if feed is not None:
      # not a warm start: the planner's input and clock, whatever the job says of state from before the replay
      feed.unlink(missing_ok=True)
      hooks.setdefault("plannerd", {})["camera_can"] = {"report": str(feed)}
    swapped = {}
    try:
      for name in hooks:
        process = self.pr.managed_processes[name]
        swapped[name] = process.module  # ty: ignore[missing-union-attribute]
        process.module = WARM_START  # ty: ignore[invalid-assignment]
      report = Path(self.job["out_dir"]) / f"warm_start.{'-'.join(names)}.jsonl"
      report.unlink(missing_ok=True)
      if hooks:
        os.environ[WARM_ENV] = json.dumps({"hooks": hooks, "modules": swapped, "report": str(report)})
      with outputs_with_their_cycle(self.pr) as cycles:
        outputs = self.pr.replay_process(cfgs, self.msgs, custom_params=dict(self.custom), captured_output_store=stderr_store,
                                         disable_progress=True)
      if cycles["late"]:
        raise RuntimeError(f"{cycles['late']} messages of {names} were not there when the cycle that made them ended, "
                           + "so the processes after them may have run without them")
      self.cycles += cycles["cycles"]
      if warm:
        notes, unsettled = hook_notes(warm, report)
        self.notes.extend(notes)
        self.unsettled.extend(unsettled)
      if feed is not None:
        planned = [int(m.longitudinalPlan.modelMonoTime) for m in outputs if m.which() == "longitudinalPlan"]
        notes, unsettled, read = camera_feed_notes(feed, expected_drains(self.msgs), planned)
        if read and not unsettled:
          more = camera_history(self.msgs)
          notes, unsettled = notes + more[0], unsettled + more[1]
        self.notes.extend(notes)
        self.unsettled.extend(unsettled)
      elif "plannerd" in names:
        self.notes.append("camera feed: this build has no camera reader of its own in its planner, and none was fed")
      return outputs
    finally:
      for name, module in swapped.items():
        self.pr.managed_processes[name].module = module  # ty: ignore[invalid-assignment]
      os.environ.pop(WARM_ENV, None)


NO_DECISION = "nothing shows what state it started in: "
NO_FEED = "the planner's camera reader did not get the car's messages as they were recorded: "
NO_HISTORY = "whether the camera reader had read enough of the drive is not known (inconclusive): "
NO_READER = "whether this build's planner has a camera reader of its own is not known (inconclusive): "


def camera_reader(services):
  """(whether this build's planner has a reader of its own for the car's CAN, why that is not known).

  True: the build has the module and the reader in it. False: the build has no such module at all (it is the
  module itself that is not found, or a package it lies in), or no CAN service for a reader to read. None:
  it cannot be said. The module is there and does not load (something it needs is missing or broken), or it
  loads without the reader the replay knows. A build whose reader could not be looked at is not a build
  without one."""
  if "can" not in services:
    return False, ""
  try:
    module = importlib.import_module(CAMERA_READER)
  except ModuleNotFoundError as e:
    missing = e.name or ""
    if missing == CAMERA_READER or CAMERA_READER.startswith(missing + "."):
      return False, ""
    needs = f"a module it needs, {missing}, is not found" if missing else "a module it needs is not found"
    return None, f"the module of the reader is there and could not be loaded ({needs})"
  except Exception as e:
    return None, f"the module of the reader is there and could not be loaded ({type(e).__name__} while it loaded)"
  if not hasattr(module, "RivianSpeed"):
    return None, "the module of the reader loads without the reader the replay knows (RivianSpeed)"
  return True, ""


def camera_reader_state(services):
  """(whether the replay feeds a reader, what that leaves unsettled). A build whose reader could not be looked
  at is fed nothing, and says so in words of its own: that nothing is known of its reader, which is not that a
  reader was fed something else than the recording. Nothing it plans is judged."""
  reader, why = camera_reader(services)
  return reader is True, ([NO_READER + why + ". Nothing was fed to it, and the scenario is not judged"] if reader is None else [])


def planner_reads_can(services):
  """Whether this build's planner is known to have a reader of its own for the car's CAN (camera_reader)."""
  return camera_reader(services)[0] is True

def batch_digest(events):
  """As warm_start.batch_digest: one digest for the messages of a drain, in their order."""
  return hashlib.sha256(b"".join(hashlib.sha256(bytes(e)).digest() for e in events)).hexdigest()


def sent_bytes(m):
  """The bytes the engine publishes for a message of the log."""
  return m.as_builder().to_bytes()


def read_back(data):
  """The bytes of a message as a reader holds it that parsed what was published."""
  from openpilot.cereal import messaging
  return messaging.log_from_bytes(data).as_builder().to_bytes()


def expected_drains(msgs, sent=sent_bytes, read=read_back):
  """What the planner's camera reader has to have drained, per planner cycle: [log time of the model message
  that started it, "raw" or "events", count, digest]. A cycle holds the CAN messages of the log after the
  model message before it, up to its own, in the log's order. The reader throws its first drain away unread."""
  out, batch = [], []
  for m in msgs:
    which = m.which()
    if which == "can":
      batch.append(m)
    elif which == "modelV2":
      data = [sent(e) for e in batch]
      out.append([int(m.logMonoTime), "events", len(data), batch_digest(read(d) for d in data)] if out else
                 [int(m.logMonoTime), "raw", len(data), batch_digest(data)])
      batch = []
  return out


def camera_feed_notes(report, expected, planned=()):
  """(notes, unsettled, whether a reader took the feed), from what the hook in the planner wrote.

  expected: expected_drains. planned: the model message each plan this replay published was made for, in the
  order they were published.

  Nothing is read from what is missing, and the report is read in its order. Its first line is the hook
  saying that it is in place, its second the planner's decision on a reader, and neither comes again: a
  report without them, or with them elsewhere, is not a planner without a reader. A planner that decided on
  none (the camera's limit switched off) took nothing, and nothing is held against it. One that made a reader
  has, after those two lines, one drain for each planner cycle and nothing else but the times it was given:

  - the plans published are one for each cycle, in the cycles' order: none twice, none for an older cycle,
    none for a model message that started no cycle. Only the last cycle may be without one (the process is
    stopped when the replay ends);
  - every cycle that published a plan has its drain, and no cycle but the last may be without one;
  - each drain is exactly what the recording holds for its cycle: the same messages, bytes and order, at the
    model message's time, the first drain unread;
  - the first drain is thrown away and no time is asked for it; after every other drain of a cycle that
    published a plan, the last included, the reader was given a time, and every time it was given is that
    cycle's model message's.

  Anything else leaves the replay unsettled and the scenario is not judged."""
  def no(why):
    return [], [NO_FEED + why], False
  def once(pairs):
    # a key twice in one line is two things said of one: the reader takes the last, and the first is gone
    if len({key for key, _ in pairs}) != len(pairs):
      raise ValueError("a key twice")
    return dict(pairs)

  def refuse(token):
    raise ValueError(token)
  try:
    lines = [json.loads(line, object_pairs_hook=once, parse_constant=refuse) for line in report.read_text().splitlines()]
  except (OSError, ValueError):
    return no("the hook in the planner left no report that can be read")
  problems = [line["problem"] for line in lines if isinstance(line, dict) and set(line) == {"problem"} and isinstance(line["problem"], str)]

  def is_drain(line):
    return (isinstance(line, list) and len(line) == 4 and isinstance(line[0], int) and not isinstance(line[0], bool) and line[1] in ("raw", "events")
            and isinstance(line[2], int) and not isinstance(line[2], bool) and isinstance(line[3], str))

  def is_clock(line):
    return isinstance(line, dict) and set(line) == {"clock"} and isinstance(line["clock"], int) and not isinstance(line["clock"], bool)

  def is_reader(line):
    return isinstance(line, dict) and set(line) == {"reader"} and isinstance(line["reader"], bool)

  def is_hook(line):
    # the marker and nothing like it: 1 and 1.0 are equal to true and are not it
    return isinstance(line, dict) and set(line) == {"hook"} and line["hook"] is True

  def is_problem(line):
    return isinstance(line, dict) and set(line) == {"problem"} and isinstance(line["problem"], str)
  if not all(is_hook(line) or is_reader(line) or is_drain(line) or is_clock(line) or is_problem(line) for line in lines):
    problems.append("a line of the hook's report cannot be read")
  if problems:
    return [], [NO_FEED + problem for problem in problems], False
  if not lines or not is_hook(lines[0]) or sum(1 for line in lines if is_hook(line)) != 1:
    return no("the report does not say that the hook was in place before the planner started")
  decided = [line for line in lines if is_reader(line)]
  if not decided:
    return no("the planner never said whether it made a camera reader")
  if len(decided) != 1:
    return no("the planner decided on a reader more than once")
  if not is_reader(lines[1]):
    return no("something drained them or asked for the time before the planner decided on a reader")
  if not lines[1]["reader"]:
    if len(lines) != 2:
      return no("something drained them or asked for the time in a planner that made no reader")
    return ["camera feed: this replay's planner decided on no camera reader, and nothing took the recorded CAN"], [], False
  cycles = []  # [drain, the times given after it]
  for line in lines[2:]:
    if is_drain(line):
      cycles.append([line, []])
    elif not cycles:
      return no("the reader was given a time before its first drain")
    else:
      cycles[-1][1].append(line["clock"])
  times, planned = [e[0] for e in expected], [int(t) for t in planned]
  if len(set(times)) != len(times):
    return no("two planner cycles of the recording have one time, so a plan cannot be told to be of the one or the other")
  if planned != times[:len(planned)]:
    return no("the plans published are not one for each planner cycle in the cycles' order (one twice, an old one, or one for no cycle)")
  if len(planned) < len(expected) - 1:
    return no(f"{len(expected) - len(planned)} planner cycles published no plan")
  if not len(planned) <= len(cycles) <= len(expected) or len(cycles) < len(expected) - 1:
    return no(f"the reader drained {len(cycles)} times in a replay of {len(expected)} planner cycles that published {len(planned)} plans")
  for cycle, ((got, given), wanted) in enumerate(zip(cycles, expected, strict=False)):
    if got != wanted:
      what = next(name for name, a, b in zip(("the time of its model message", "the kind of drain", "the number of messages", "the messages"),
                                             got, wanted, strict=True) if a != b)
      return no(f"planner cycle {cycle} differs in {what}")
    if any(t != wanted[0] for t in given) or (wanted[1] == "raw" and given) or (wanted[1] == "events" and not given and cycle < len(planned)):
      return no(f"in planner cycle {cycle} the reader was not given the time of its model message, once it had drained and not before")
  return [f"camera feed: the planner's reader drained the recorded CAN in {len(cycles)} cycles, the first unread, on the replay's clock"], [], True


def camera_history(msgs):
  """(notes, unsettled). Whether this replay holds everything the planner's camera reader ever read.

  The reader keeps a limit for as long as nothing replaces it, also long after the sign is gone, and whether a
  later sign replaces it depends on what it held. A replay starts with none of that, and nothing is given to
  it. What a build's reader would hold at the window is known for one kind of replay only: one that starts
  where the drive did and has all of it, so that the reader has read all the reader on the road read. That is
  said by the recording alone, the same for every build, and each build's own replay is held to it:

  - the recording marks the start of its drive once, at or before the first model message replayed, and that
    message comes no later after it than a drive's first does (CAMERA_START_NS): a recording whose first
    minutes are missing has the mark and not the drive;
  - no two model messages replayed lie more than CAMERA_GAP_NS apart;
  - the car's messages are there from the start to the last model message: valid ones, beginning no later
    than CAMERA_CAN_GAP_NS after the mark, no two more than that apart, the last no longer before the last
    model message. This is asked of the recording by itself. That the reader drained what the recording
    holds (camera_feed_notes) says nothing of what the recording does not hold.

  Nothing a planner published is looked at for this. A speed the replayed planner shares with the recorded
  one says nothing of a limit that is held and not yet binding, two planners that agree for a moment may hold
  different limits, and for a build that did not make the recording there is nothing to agree with. Where any
  of it is not shown the history is not known, for any build: the replay is unsettled, and the scenario is
  not judged."""
  def no(why):
    return [], [NO_HISTORY + why]
  models = [int(m.logMonoTime) for m in msgs if m.which() == "modelV2"]
  if not models:
    return no("no model message is replayed")

  def starts_drive(m):
    try:
      return m.which() == "sentinel" and str(m.sentinel.type) == "startOfRoute"
    except (AttributeError, TypeError, ValueError):
      return False
  starts = [int(m.logMonoTime) for m in msgs if starts_drive(m)]
  if len(starts) > 1:
    return no(f"the recording marks the start of a drive {len(starts)} times, so it is not one drive")
  if not starts or starts[0] > models[0]:
    return no("the replay does not begin where the drive began, so what the camera reader held when it begins is not known")
  if models[0] - starts[0] > CAMERA_START_NS:
    return no(f"the first model message replayed comes {(models[0] - starts[0]) / 1e9:.0f} s after the drive began, so the drive's first part is missing")
  holes = sum(1 for a, b in itertools.pairwise(models) if b - a > CAMERA_GAP_NS)
  if holes:
    return no(f"the model messages replayed have {holes} holes of more than a second, so the reader did not read the whole drive")

  def valid(m):
    try:
      return m.valid is True
    except AttributeError:
      return False
  def frames(m):
    # a message of the car's bus that carries no frame covers nothing: the reader reads frames
    try:
      return len(m.can) > 0
    except (AttributeError, TypeError, ValueError):
      return False
  can = [int(m.logMonoTime) for m in msgs if m.which() == "can" and valid(m) and frames(m) and m.logMonoTime <= models[-1]]
  if not can or can[0] - starts[0] > CAMERA_CAN_GAP_NS:
    return no("the car's messages do not begin where the drive began")
  holes = sum(1 for a, b in itertools.pairwise([*can, models[-1]]) if b - a > CAMERA_CAN_GAP_NS)
  if holes:
    return no(f"the car's valid messages that carry frames have {holes} holes of more than {CAMERA_CAN_GAP_NS / 1e9:.1f} s up to the last model message")
  return ["camera history: the replay begins where the drive began and holds it whole up to its end, the car's messages included"], []

def hook_notes(hooks, report):
  """What each one-time hook did, from the lines it wrote, and what was left unsettled.

  Every hook that was installed has to have said how it ended, once: a hook gives state or leaves it, and
  which of the two decides what the replay started from. A report that is missing or cut off, a line that
  cannot be read, a hook with no decision or with two: none of them says what state the replay had, so each
  is reported as unsettled, and the scenario is not judged."""
  expected = sorted(h for group in hooks.values() for h in group)
  said, unsettled = {}, []
  try:
    lines = report.read_text().splitlines()
  except (OSError, ValueError):
    lines = None
    unsettled.append(NO_DECISION + "the start hooks left no report")
  for line in lines or []:
    try:
      decision = json.loads(line)
      ok = isinstance(decision, dict) and decision.get("hook") in expected and isinstance(decision.get("applied"), bool)
    except ValueError:
      ok = False
    if not ok:
      unsettled.append(NO_DECISION + "a line of the start hooks' report cannot be read")
    elif decision["hook"] in said:
      unsettled.append(NO_DECISION + f"{decision['hook']} reported more than one decision")
    else:
      said[decision["hook"]] = decision
  notes = []
  for hook in expected:
    decision = said.get(hook)
    if decision is None:
      notes.append(f"warm start: {hook} was not applied: it never reported a decision")
      if lines is not None:
        unsettled.append(NO_DECISION + f"{hook} never reported whether it gave its state")
    elif decision["applied"]:
      notes.append(f"warm start: {hook} was applied once")
    else:
      notes.append(f"warm start: {hook} was not applied: {decision.get('why', '')}")
  return notes, unsettled + [str(d.get("why", "")) for d in said.values() if d.get("unsettled")]


def start_evidence(msgs, t_first, wire):
  """What the recording shows of the state the car port started in: (permission, steering, why no permission).

  permission: the log times (ns) of the samples that show steering assistance on, when it was on without a
  break for the whole span looked at: the first control cycles, in which a port started mid-drive fills its
  readers. Else None. Off and then on is off, on and then off is off, a sample the recording marks not valid
  or that cannot be read is no evidence, and neither is a span the recording does not cover from its first
  cycle to its end. The times go with it because a sample says nothing about a moment before it: the port is
  given the permission only on samples that are not later than the messages it has read (warm_start.py).
  steering: {"at": log time, "until": log time} when the recording was steering on the angle channel, else None, from the first
  control cycle only, a valid request and a frame with the right length and checksum in a sendcan message
  that is itself marked valid. The request and the frame have to be of one cycle: the frame is the first
  angle frame, every carControl up to it is valid and asks for steering, and the last of them is no more than
  STEER_SEED_CYCLE_S before it. A request that was withdrawn before the frame, or a frame that comes cycles
  after the request, shows two moments and not one state.
  msgs are in time order; t_first is the first replayed frame (ns)."""
  steering = None
  frame = None
  controls: list = []
  shown = []
  scratch = Series("w")
  for m in msgs:
    if m.logMonoTime < t_first:
      continue
    if m.logMonoTime > t_first + ns_of(PERMISSION_EVIDENCE_MAX_AGE_S):
      break
    which = m.which()
    early = m.logMonoTime <= t_first + ns_of(START_EVIDENCE_MAX_AGE_S)
    if which == "selfdriveStateSP":
      try:
        shown.append((m.logMonoTime, bool(m.selfdriveStateSP.mads.enabled) if getattr(m, "valid", False) else None))
      except Exception:
        shown.append((m.logMonoTime, None))
    elif which == "carControl" and frame is None and early:
      controls.append(m)
    elif which == "sendcan" and frame is None and early:
      wire.decode(scratch, m.logMonoTime, m.sendcan, envelope_valid(m))
      if "angle" in scratch.rows:
        frame = (m, dict(zip(wire.columns()["angle"], scratch.rows["angle"][0][1:], strict=True)))
  # every request up to the frame, and none of them withdrawn: one that is not valid or not active ends it
  asked = bool(controls) and frame is not None and all(getattr(c, "valid", False) and bool(c.carControl.latActive) for c in controls)
  if asked and 0 <= frame[0].logMonoTime - controls[-1].logMonoTime <= ns_of(STEER_SEED_CYCLE_S):
    control = controls[-1]
    sent, angle = frame
    # only a defined "on" in a well-formed frame counts: a reserved value or a bad checksum starts nothing
    # and only from a message its sender marked valid: one marked not valid is no evidence of anything
    if angle.get("enable") == 1 and angle.get("ok") == 1 and angle.get("msgValid") == 1:
      # until: the end of the replay's first second, in the recording's time (warm_start.START_UP_NS)
      steering = {"channel": "angle", "at": int(max(control.logMonoTime, sent.logMonoTime)), "until": int(t_first) + STEER_START_NS}
  times = [t_first, *(t for t, _ in shown), t_first + ns_of(PERMISSION_EVIDENCE_MAX_AGE_S)]
  at = [int(t) for t, _ in shown]
  shown = [on for _, on in shown]
  if not shown or max(np.diff(times)) > ns_of(START_EVIDENCE_MAX_AGE_S):
    why = "the recording does not say throughout its first cycles whether steering assistance was on"
  elif None in shown:
    why = "the recording's own word on steering assistance is not valid in its first cycles"
  elif not any(shown):
    why = "the recording shows steering assistance off at the start"
  elif not all(shown):
    why = "the recording shows steering assistance switched on or off in its first cycles"
  else:
    why = None
  return (at if why is None else None), steering, why


def integral_seed(msgs, boundary, trigger):
  """(seed, None), or (None, why not). The seed is the integral term of the last controller state the
  recording has before the last control cycle that starts strictly before the boundary (log time, ns), where
  what is judged begins. It names that cycle: the build gets the term before its own step of it. Evidence
  that is missing, stale, marked not valid by the recording or not from a regulating controller is not used:
  the replay then starts that term as the build itself does.

  msgs are in time order. trigger is the message that starts a control cycle."""
  if boundary is None:
    return None, "the replay has no run-in before what is judged"
  if not trigger:
    return None, "this build's replay engine does not say what starts a control cycle"
  state = given = None
  seen = False
  for m in msgs:
    if m.logMonoTime >= boundary:
      break
    which = m.which()
    if which == trigger:
      # the state a cycle starts from is the last one recorded before it
      given = (state, m.logMonoTime)
    elif which == "controlsState":
      state, seen = m, True
  state, at = given if given is not None else (None, 0)
  if state is None:
    if seen:
      return None, "the last recorded controller state before the window belongs to no control cycle"
    return None, "the recording has no controller state before the window"
  if boundary - at > ns_of(SEED_MAX_AGE_S):
    return None, "the last recorded controller state before the window is stale"
  if at - state.logMonoTime > ns_of(SEED_CYCLE_MAX_AGE_S):
    return None, "the last recorded controller state before the window belongs to no control cycle"
  if not getattr(state, "valid", False):
    return None, "the recording marks its last controller state before the window as not valid"
  try:
    regulating = str(state.controlsState.longControlState) == "pid"
    term = float(state.controlsState.uiAccelCmd)
  except Exception:
    return None, "the recorded controller state does not carry the integral term"
  if not regulating:
    return None, "the recorded controller was not regulating before the window, so its integral term was at rest"
  if not np.isfinite(term):
    return None, "the recorded integral term is not a number"
  until = min(at + ns_of(SEED_CYCLE_MAX_AGE_S), boundary - 1)
  return {"i": term, "at": int(at), "until": int(until), "trigger": trigger}, None


def seed_for(job, msgs, trigger):
  """The integral seed for this build's replay of the job, or why there is none. The term in a recording is
  the state of the controller that made the recording, with its gains and its history. It is prior state of
  that build and of no other: another build's controller would have summed something else, and giving it
  this one would put the recording build's state in place of its own. The runner says whether every build
  it compares made the recording; when not, each keeps the term its own run-in produces."""
  if not job.get("own_recording"):
    return None, "the builds compared are not both the build that made the recording, so each keeps its own integral term"
  window = job.get("window") or [None, None]
  return integral_seed(msgs, None if window[0] is None else ns_of(window[0]), trigger)


@contextlib.contextmanager
def outputs_with_their_cycle(engine):
  """While this is open, what a process publishes in a cycle is collected when that cycle ends.

  The engine collects it when the same process is next started, which for a process that runs once per
  camera frame is a whole frame later: everything downstream then works with results one cycle older than
  on the road. Collected at once, each result keeps the time the engine gives it (the cycle's last input plus
  the process's processing time) and takes its place in the engine's own time-ordered queue, so a process
  never gets a result from after the message that starts its cycle, and nothing is handed out twice.

  Yields the counts: cycles, and late, the messages that still only turned up at the next start. An engine
  that does not step this way is not replayed."""
  container = getattr(engine, "ProcessContainer", None)
  if container is None or not all(callable(getattr(container, name, None)) for name in ("run_step", "get_output_msgs")):
    raise RuntimeError("this build's replay engine does not step its processes in a way the gate can collect their results from")
  original = container.run_step
  counts = {"cycles": 0, "late": 0}

  def run_step(self, msg, frs=None):
    before = self.cnt
    late = original(self, msg, frs)
    if self.cnt == before:
      return late
    counts["cycles"] += 1
    # what a process published while it started, before its first cycle, is not late
    if before > 0:
      counts["late"] += len(late)
    return [*late, *self.get_output_msgs(self.last_input_log_mono_time)]

  container.run_step = run_step
  try:
    yield counts
  finally:
    container.run_step = original


def digest(data):
  return hashlib.sha256(data).hexdigest()[:16]


def read_file(path):
  try:
    with open(path, "rb") as f:
      return f.read()
  except OSError:
    return b""


def present(path):
  return bool(read_file(path))


@contextlib.contextmanager
def withheld(engine, keys):
  """While this is open, the Params the engine's own code makes takes no value for these keys. Yields the keys
  it refused. The engine reaches Params through its module, so that is where it is swapped; an engine that
  does not is not one this can be done with, and that is an error rather than a guess."""
  real = getattr(engine, "Params", None)
  if real is None:
    raise RuntimeError("this build's replay engine has no Params of its own to withhold CarParams from: it cannot be replayed safely")
  refused: list[str] = []

  class Withholding:
    def __init__(self, *args, **kwargs):
      self._params = real(*args, **kwargs)

    def __getattr__(self, attr):
      value = getattr(self._params, attr)
      if not callable(value) or not attr.startswith(("put", "remove")):
        return value

      def guarded(key, *args, **kwargs):
        text = key.decode() if isinstance(key, bytes) else str(key)
        if text in keys:
          refused.append(text)
          return None
        return value(key, *args, **kwargs)
      return guarded

  engine.Params = Withholding
  try:
    yield refused
  finally:
    engine.Params = real


def read_params(params, keys, wait_s):
  """The bytes of each param, waiting for the ones that are not written yet."""
  out = {}
  deadline = time.monotonic() + wait_s
  for key in keys:
    path = params.get_param_path(key)
    while True:
      try:
        with open(path, "rb") as f:
          value = f.read()
      except OSError:
        value = b""
      if value:
        out[key] = value
        break
      if time.monotonic() > deadline:
        raise RuntimeError(f"card did not write {key} within {wait_s:.0f} s")
      time.sleep(0.01)
  return out


def car_params_fingerprint(data):
  try:
    from opendbc.car.structs import car
  except ImportError:
    car = importlib.import_module("cereal").car  # trees from before the structs moved
  with car.CarParams.from_bytes(data) as cp:
    return str(cp.carFingerprint)


def car_identity(msgs):
  """Brand, platform, DBC name and identification number of the recorded car, and the platform name the
  recording itself carries. A recording may carry a name the platform had when it was made; this build's own
  table of old names gives the one it uses now, as the replay engine does. The DBC name is None when this
  build has none for the platform."""
  cp = next((m.carParams for m in msgs if m.which() == "carParams"), None)
  if cp is None:
    raise RuntimeError("the recording has no carParams")
  recorded = str(cp.carFingerprint)
  try:
    from opendbc.car.fingerprints import MIGRATION
    fingerprint = str(MIGRATION.get(recorded, recorded))
  except ImportError:
    fingerprint = recorded
  try:
    from opendbc.car import Bus
    from opendbc.car.values import PLATFORMS
    dbc_name = PLATFORMS[fingerprint].config.dbc_dict[Bus.pt]
  except Exception:
    dbc_name = None
  # A number that cannot be read is not a car without one: None, where a recording that names none gives "".
  try:
    vin = cp.carVin
    vin = None if vin is None else str(vin)
  except Exception:
    vin = None
  return str(cp.brand), fingerprint, recorded, dbc_name, vin


CUT_SHORT = "the recording could not be read to its end"
NOT_ONE_CAR = "the segments of the recording are not all of one car"


def whole_or_refused(cut):
  """A recording that was not read to its end is not replayed: what the log reader gave is the part it could
  decode, and a replay of part of a recording, cut by a tenth of a second or by half, is not a replay of the
  recording the manifest names. Nothing is kept of it and nothing is said of its car."""
  if cut:
    raise RuntimeError(f"{CUT_SHORT} (segment {', '.join(str(place + 1) for place in cut)} of it): nothing is replayed from part of a recording")


def car_numbers(msgs):
  """Every identification number the recording gives for its car, over all its segments and every time it
  says so: (the numbers that can be read, whether one could not be read, whether one of them is empty)."""
  numbers, unread, empty = [], False, False
  for m in msgs:
    if m.which() != "carParams":
      continue
    try:
      vin = m.carParams.carVin
    except Exception:
      vin = None
    if vin is None:
      unread = True
    elif not str(vin):
      empty = True
    elif str(vin) not in numbers:
      numbers.append(str(vin))
  return numbers, unread, empty


def one_car(msgs):
  """The identification number of the one car the recording is of ("" when it names none, None when it cannot
  be read), and every number found in it. Raises when its segments are of more than one car: a recording put
  together from two cars is not a drive, and what is told of the first is not true of the rest."""
  numbers, unread, empty = car_numbers(msgs)
  cars = {(str(m.carParams.brand), str(m.carParams.carFingerprint)) for m in msgs if m.which() == "carParams"}
  if len(numbers) > 1 or (numbers and empty) or len(cars) > 1:
    raise RuntimeError(NOT_ONE_CAR)
  return (None if unread else numbers[0] if numbers else ""), numbers


def tell_runner(vin, digests, cut, numbers=()):
  """Say whose car the recording is, and of which bytes that is said. A number that could not be read is not
  said to be none: nothing is said of the car then, and the runner knows as little as before. numbers: every
  number found in the recording, to be kept out of what is written whatever else becomes of it."""
  print(READ_LINE + json.dumps({"segments_sha256": list(digests), "whole": not cut}), flush=True)
  if vin is not None:
    print(SECRETS_LINE + json.dumps([vin] if vin else []), flush=True)
  elif numbers:
    print(KEEP_OUT_LINE + json.dumps(list(numbers)), flush=True)


def merge_stage(arrays, new, names):
  """A series comes from one stage only. Two stages producing the same one would leave whichever ran last."""
  twice = sorted(set(arrays) & set(new))
  if twice:
    raise RuntimeError(f"stage {names} produced series an earlier stage already produced: {', '.join(twice[:4])}")
  arrays.update(new)


def run(job):
  t_start = time.monotonic()
  out_dir = Path(job["out_dir"])
  for missing in [p for p in (out_dir, *out_dir.parents) if not p.exists()][::-1]:
    with contextlib.suppress(FileExistsError):
      missing.mkdir(mode=0o700)  # (its owner's alone where this makes it: the runner makes it so before the worker starts)
  # nothing of an earlier run may be taken for this one's result
  for stale in ("signals.npz", "recording.npz", RECEIPT, "meta.json"):
    (out_dir / stale).unlink(missing_ok=True)
  meta = {"scenario": job["id"], "build": job["build"], "nonce": job.get("nonce"), "status": "error", "notes": []}
  stderr_store = {}
  secrets = []
  # until the car is read its number cannot be looked for by value, and neither can it when the car has none on record
  hide = redact_unknown
  try:
    window = job.get("window") or [None, None]
    pre, post = float(job.get("pre_roll_s", 0.0)), float(job.get("post_roll_s", 0.0))
    if not (np.isfinite(pre) and np.isfinite(post) and pre >= 0.0 and post >= 0.0):
      raise RuntimeError("pre_roll_s and post_roll_s have to be finite and not negative: the replay runs from before the window to after it")
    t0 = None if window[0] is None else window[0] - pre
    t1 = None if window[1] is None else window[1] + post
    cut: list = []
    extent: list = []
    msgs, meta["segments_sha256"] = load_messages(job["segments"], t0, t1, cut, extent)
    # for the runner, which holds the window against it: a window that runs past what was recorded is not
    # judged on values held from before the recording ended
    meta["recorded_ns"] = extent
    # every number the recording holds is kept out of what is written from here on, before anything is refused
    numbers = car_numbers(msgs)[0]
    secrets.extend(numbers)
    if numbers and job.get("tell_runner"):
      print(KEEP_OUT_LINE + json.dumps(numbers), flush=True)
    whole_or_refused(cut)
    if not any(m.which() == "can" for m in msgs):
      raise RuntimeError("no CAN in the replay range")
    brand, fingerprint, recorded, dbc_name, vin = car_identity(msgs)
    if one_car(msgs)[0] is None:  # (which refuses a recording of more than one car)
      vin = None  # one of the times the recording names its car, the number cannot be read: it is not known
    if vin:
      secrets.append(vin)
      hide = redact  # the car is read and its number is known: it is looked for by value from here on
    if job.get("tell_runner"):
      # for the runner, which filters what this worker and its processes print and has only this to go by
      tell_runner(vin, meta["segments_sha256"], cut)
    profile = (job.get("wire_profiles") or {}).get(brand)
    if profile and not dbc_name:
      raise RuntimeError(f"this build names no DBC for the recorded car ({fingerprint}), so the frames it sends cannot be read")
    wire = WireDecoder(profile, dbc_name)
    meta.update(brand=brand, fingerprint=fingerprint, recorded_fingerprint=recorded, dbc=dbc_name if profile else None, wire=wire.names,
                t_first=msgs[0].logMonoTime * 1e-9, t_last=msgs[-1].logMonoTime * 1e-9)

    arrays = extract(msgs, "log", wire)
    # what the comparison needs to know about the replay itself: 1 when the brand has a wire profile, then
    # one entry per signal of it
    arrays["meta/wire_profile"] = np.array([float(bool(profile))])
    for name in wire.names:
      arrays[f"meta/wire/{name}"] = np.array([1.0])
    # The recording's side is whole before any process is replayed. It is kept by itself, so that a replay
    # that fails after this still says what the truck did on the road.
    meta["recording_sha256"] = save_arrays(out_dir, "recording.npz", arrays)
    # And it is vouched for at once, in one step: this worker's result is written last, and a worker that is
    # killed while it replays writes none. The receipt holds digests and the run's nonce, nothing else.
    receipt = {key: meta[key] for key in ("nonce", "recording_sha256", "segments_sha256")}
    write_atomic(out_dir / RECEIPT, json.dumps(receipt, sort_keys=True).encode())
    replay = Replay(job, msgs)
    stages = job.get("stages") or [["card", "radard", "plannerd", "controlsd"], ["paramsd"]]
    for names in stages:
      outputs = replay.run(names, stderr_store, wire)
      if "card" in names:
        replay.check_identity(fingerprint, job.get("fingerprint"))
      merge_stage(arrays, extract(outputs, "out", wire), names)
    meta["notes"] = replay.notes
    meta["unsettled"] = replay.unsettled
    meta["device_params_applied"] = replay.applied_params
    meta["cycles"] = replay.cycles
    meta["stages"] = stages
    meta["replayed_fingerprint"] = replay.replayed_fingerprint
    meta["car_params"] = {k: digest(v) for k, v in replay.car_params.items()}
    meta["car_params_given"] = replay.given
    meta["car_params_withheld"] = replay.withheld
    expected = sorted(name for names in stages for name in names if name != "card")
    if sorted(replay.given) != expected:
      raise RuntimeError(f"not every replayed process was given the CarParams of the replayed card: {sorted(replay.given)} of {expected}")
    if any(given != meta["car_params"] for given in replay.given.values()):
      raise RuntimeError("the processes of this replay did not all start with the same CarParams")
    meta["signals_sha256"] = save_arrays(out_dir, "signals.npz", arrays)
    meta["status"] = "ok"
  except BaseException as e:
    meta["error"] = hide(f"{type(e).__name__}: {e}", secrets)
    meta["traceback"] = hide(traceback.format_exc(), secrets)
    for name, captured in stderr_store.items():
      with open(out_dir / f"{name}.stderr.txt", "w", opener=owner_only) as kept:
        kept.write(hide(captured.get("err", "")[-20000:], secrets))
  meta["seconds"] = round(time.monotonic() - t_start, 1)
  # last, and in one step: a worker that dies before this line leaves no result at all
  write_atomic(out_dir / "meta.json", json.dumps(redact_all(meta, secrets, hide), indent=1, sort_keys=True).encode())
  return meta["status"] == "ok"


RECEIPT = "recording.json"


def save_arrays(out_dir, name, arrays):
  """Write the arrays under name, whole or not at all, and return the digest of the file."""
  tmp = out_dir / f".{name}.{os.getpid()}.tmp.npz"
  with open(tmp, "wb", opener=owner_only) as f:
    np.savez_compressed(f, **arrays)
  digest_ = hashlib.sha256(tmp.read_bytes()).hexdigest()
  os.replace(tmp, out_dir / name)
  return digest_


def identify(job):
  """Tell the runner the identification number of the recorded car and do nothing else. The runner asks for
  this when it reuses a result: no replay runs then, and without it the runner would not know the number it
  has to keep out of what it writes."""
  try:
    cut: list = []
    msgs, digests = load_messages(job["segments"], 0.0, 0.0, cut)  # carParams is kept whatever the range
    numbers = car_numbers(msgs)[0]
    if numbers:
      print(KEEP_OUT_LINE + json.dumps(numbers), flush=True)  # kept out of what is written, whatever follows
    if not any(m.which() == "carParams" for m in msgs):
      raise RuntimeError("the recording has no carParams")
    try:
      vin, _ = one_car(msgs)
    except RuntimeError:
      print(f"{NOT_ONE_CAR}, so whose car it holds is not known", flush=True)
      return False
  except Exception as e:
    print(f"the recorded car could not be read: {type(e).__name__}", flush=True)
    return False
  # Nothing replays here, so this is all the run has of the recording: it has to be all of it, and say
  # whose car it is. Part of a recording, or a car whose number cannot be read, is no answer.
  if cut:
    print(f"{CUT_SHORT}, so whose car it holds is not known", flush=True)
    return False
  if vin is None:
    print("the number of the recorded car could not be read", flush=True)
    return False
  tell_runner(vin, digests, cut)
  return True


def main():
  parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  parser.add_argument("job", help="job file written by the runner")
  args = parser.parse_args()
  sys.path.insert(0, str(HERE))
  # Processes read this when they are first imported, and the replay engine imports some of them before it
  # sets it. Without it the car port times its requests by the wall clock instead of the log's.
  os.environ["REPLAY"] = "1"
  with open(args.job) as f:
    job = json.load(f)
  sys.exit(0 if (identify(job) if job.get("identify") else run(job)) else 1)


if __name__ == "__main__":
  main()
