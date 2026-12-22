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
"""
import argparse
import base64
import json
import os
import sys
import time
import traceback
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
WARM_START = "warm_start"
WARM_ENV = "RIVPILOT_GATE_WARM_START"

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
    out = {}
    for name, rows in self.rows.items():
      data = np.array(rows, dtype=np.float64)
      order = np.argsort(data[:, 0], kind="stable")
      data = data[order]
      out[f"{self.prefix}/{name}/t"] = data[:, 0]
      for i, column in enumerate(columns[name], 1):
        out[f"{self.prefix}/{name}/{column}"] = data[:, i]
    return out


class WireDecoder:
  """Decodes the configured signals from the frames a build asked to send."""

  def __init__(self, profile, dbc_name):
    from opendbc.can.dbc import DBC
    self.signals = {}
    self.missing = []
    if not profile or not dbc_name:
      return
    dbc = DBC(dbc_name)
    for name, spec in profile["signals"].items():
      msg = dbc.name_to_msg.get(spec["message"])
      if msg is None or any(s not in msg.sigs for s in spec["fields"].values()):
        self.missing.append(name)
        continue
      self.signals[(msg.address, spec["bus"])] = (name, list(spec["fields"]), [msg.sigs[s] for s in spec["fields"].values()])

  def columns(self):
    return {name: fields for name, fields, _ in self.signals.values()}

  @staticmethod
  def value(sig, dat):
    raw = sig.get_raw_value(dat)
    if sig.is_signed and raw >= 1 << (sig.size - 1):
      raw -= 1 << sig.size
    return raw * sig.factor + sig.offset

  def decode(self, series, t, frames):
    for frame in frames:
      hit = self.signals.get((frame.address, frame.src))
      if hit is not None:
        name, _, sigs = hit
        dat = bytes(frame.dat)
        series.add(name, t, [self.value(s, dat) for s in sigs])


def extract(msgs, prefix, wire, wanted=None):
  series, wire_series = Series(prefix), Series(prefix + "/wire")
  columns = {}
  for m in msgs:
    which = m.which()
    t = m.logMonoTime * 1e-9
    if which == "sendcan":
      wire.decode(wire_series, t, m.sendcan)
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


def load_messages(segments, t0, t1):
  """All messages of the listed segments, cut to [t0, t1] in log seconds. carParams and initData are always
  kept: the engine reads the car from the first carParams, wherever it is."""
  from openpilot.tools.lib.logreader import LogReader
  msgs = []
  for segment in segments:
    msgs.extend(LogReader(segment))
  msgs.sort(key=lambda m: m.logMonoTime)
  lo = -np.inf if t0 is None else t0 * 1e9
  hi = np.inf if t1 is None else t1 * 1e9
  return [m for m in msgs if lo <= m.logMonoTime <= hi or m.which() in ("carParams", "initData")]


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
    self.notes = []
    self.applied_params = 0
    self.hooks = None

  def __deepcopy__(self, memo):
    # the engine deep-copies each config, callbacks included; they must keep pointing at this one replay
    return self

  def config(self, name):
    cfg = self.pr.get_process_config(name)
    extra = EXTRA_SERVICES.get(name, {})
    cfg.pubs = list(cfg.pubs) + [s for s in extra.get("pubs", []) if s in self.services and s not in cfg.pubs]
    cfg.subs = list(cfg.subs) + [s for s in extra.get("subs", []) if s in self.services and s not in cfg.subs]
    if name == "card" and self.job.get("car_state_from", "log") == "log":
      # Open loop: the measured car state is an input. Leaving card's copy unwired keeps the logged one
      # flowing to the other processes, including what card derives from earlier in the drive (set speed).
      cfg.subs = [s for s in cfg.subs if s not in ("carState", "carStateSP")]
    cfg.config_callback = self.write_device_params
    original = cfg.init_callback
    cfg.init_callback = self.card_init(original) if name == "card" else self.car_params_init(original)
    cfg.timeout = int(self.job.get("timeout_s", 120))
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
    def init(rc, pm, msgs, fingerprint):
      original(rc, pm, msgs, fingerprint)
      params = self.Params()
      for key in ("CarParams", "CarParamsSP"):
        path = params.get_param_path(key)
        if os.path.exists(path):
          with open(path, "rb") as f:
            self.car_params[key] = f.read()
    return init

  def car_params_init(self, original):
    """The engine builds CarParams for these processes itself and leaves out what card adds before it
    publishes. Hand them card's own copy from this replay instead."""
    def init(rc, pm, msgs, fingerprint):
      if original is not None:
        original(rc, pm, msgs, fingerprint)
      params = self.Params()
      for key, value in self.car_params.items():
        with open(params.get_param_path(key), "wb") as f:
          f.write(value)
    return init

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
    first: dict = {}
    scratch = Series("w")
    for m in self.msgs:
      which = m.which()
      if m.logMonoTime < t_first or which in first:
        continue
      if which in ("selfdriveStateSP", "carControl", "controlsState"):
        first[which] = getattr(m, which)
      elif which == "sendcan":
        wire.decode(scratch, 0.0, m.sendcan)
        if all(k in scratch.rows for k in ("angle", "torque")):
          first[which] = True
      if len(first) == 4 or m.logMonoTime > t_first + 2e9:
        break
    card, controlsd = {}, {}
    try:
      card["lateral_permission"] = bool(first["selfdriveStateSP"].mads.enabled)
    except Exception:
      pass
    lat_active = "carControl" in first and bool(first["carControl"].latActive)
    if lat_active and "sendcan" in first:
      angle, torque = scratch.rows["angle"][0], scratch.rows["torque"][0]
      columns = wire.columns()
      angle = dict(zip(columns["angle"], angle[1:], strict=True))
      torque = dict(zip(columns["torque"], torque[1:], strict=True))
      if angle["enable"] or torque["enable"]:
        card["steer_channel"] = {"torque": not angle["enable"], "angle": angle["cmd"]}
    # the integral term the recording ran with, one value per control frame from the first replayed frame
    times, values = [], []
    for m in self.msgs:
      if m.which() == "controlsState" and m.logMonoTime >= t_first:
        try:
          values.append(float(m.controlsState.uiAccelCmd))
          times.append((m.logMonoTime - t_first) * 1e-9)
        except Exception:
          break
    if values:
      frames = np.arange(int(times[-1] * 100) + 1) / 100.0
      index = np.clip(np.searchsorted(times, frames, side="right") - 1, 0, len(values) - 1)
      controlsd["long_integrator"] = {"i": [round(values[i], 4) for i in index]}
    hooks = {"card": {k: v for k, v in card.items() if v}, "controlsd": controlsd}
    shown = {"card": hooks["card"], "controlsd": sorted(controlsd)}
    self.notes.append(f"warm start from the log: {json.dumps(shown, sort_keys=True)}")
    return hooks

  def run(self, names, stderr_store, wire):
    cfgs = [self.config(n) for n in names]
    hooks = {k: v for k, v in self.warm_start(wire).items() if k in names and v}
    swapped = {}
    try:
      for name in hooks:
        process = self.pr.managed_processes[name]
        swapped[name] = process.module  # ty: ignore[missing-union-attribute]
        process.module = WARM_START  # ty: ignore[invalid-assignment]
      if hooks:
        os.environ[WARM_ENV] = json.dumps({"hooks": hooks, "modules": swapped})
      return self.pr.replay_process(cfgs, self.msgs, custom_params=dict(self.custom), captured_output_store=stderr_store,
                                    disable_progress=True)
    finally:
      for name, module in swapped.items():
        self.pr.managed_processes[name].module = module  # ty: ignore[invalid-assignment]
      os.environ.pop(WARM_ENV, None)


def car_identity(msgs):
  cp = next((m.carParams for m in msgs if m.which() == "carParams"), None)
  if cp is None:
    return None, None, None
  try:
    from opendbc.car import Bus
    from opendbc.car.values import PLATFORMS
    dbc_name = PLATFORMS[cp.carFingerprint].config.dbc_dict[Bus.pt]
  except Exception:
    dbc_name = None
  return cp.brand, cp.carFingerprint, dbc_name


def run(job):
  t_start = time.monotonic()
  out_dir = Path(job["out_dir"])
  out_dir.mkdir(parents=True, exist_ok=True)
  meta = {"scenario": job["id"], "build": job["build"], "status": "error", "notes": []}
  stderr_store = {}
  try:
    window = job.get("window") or [None, None]
    pre, post = float(job.get("pre_roll_s", 0.0)), float(job.get("post_roll_s", 0.0))
    t0 = None if window[0] is None else window[0] - pre
    t1 = None if window[1] is None else window[1] + post
    msgs = load_messages(job["segments"], t0, t1)
    if not any(m.which() == "can" for m in msgs):
      raise RuntimeError("no CAN in the replay range")
    brand, fingerprint, dbc_name = car_identity(msgs)
    profile = (job.get("wire_profiles") or {}).get(brand)
    wire = WireDecoder(profile, dbc_name)
    meta.update(brand=brand, fingerprint=fingerprint, wire_missing=wire.missing,
                t_first=msgs[0].logMonoTime * 1e-9, t_last=msgs[-1].logMonoTime * 1e-9)

    arrays = extract(msgs, "log", wire)
    replay = Replay(job, msgs)
    stages = job.get("stages") or [["card", "radard", "plannerd", "controlsd"], ["paramsd"]]
    for names in stages:
      outputs = replay.run(names, stderr_store, wire)
      arrays.update(extract(outputs, "out", wire))
    meta["notes"] = replay.notes
    meta["device_params_applied"] = replay.applied_params
    meta["stages"] = stages
    np.savez_compressed(out_dir / "signals.npz", **arrays)
    meta["status"] = "ok"
  except BaseException as e:
    meta["error"] = f"{type(e).__name__}: {e}"
    meta["traceback"] = traceback.format_exc()
    for name, captured in stderr_store.items():
      (out_dir / f"{name}.stderr.txt").write_text(captured.get("err", "")[-20000:])
  meta["seconds"] = round(time.monotonic() - t_start, 1)
  (out_dir / "meta.json").write_text(json.dumps(meta, indent=1, sort_keys=True))
  return meta["status"] == "ok"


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
  sys.exit(0 if run(job) else 1)


if __name__ == "__main__":
  main()
