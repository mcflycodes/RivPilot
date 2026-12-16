"""Rivian camera-only cruise ceiling. State belongs to one onroad plannerd session."""
import math
import time
from collections import Counter

import openpilot.cereal.messaging as messaging
from openpilot.common.constants import CV
from openpilot.common.swaglog import cloudlog

HOLD = 2.0
TIMEOUT = 2.0
LARGE_DROP = 30 * CV.MPH_TO_MS
CONFIRM_DISTANCE = 3000.0


class CameraLimit:
  def __init__(self):
    from opendbc.can.dbc import DBC
    dbc = DBC("rivian_primary_actuator")
    self.tsr = dbc.name_to_msg["ACM_tsrCmd"]
    self.cluster = dbc.name_to_msg["Cluster"]
    self.units = None
    self.last_units = self.last_sign = self.last_update = -math.inf
    self.counter = None
    self.limit = 0.
    self.faults = Counter()
    self.distance = 0.
    self.pending = None
    self.separated = False
    self.reading = None
    self.since = 0.
    self.live = False

  def _fault(self, reason):
    self.faults[reason] += 1
    # Lost transport breaks qualification but neither separates nor invalidates sound readings.
    if reason in ("checksum", "status", "units"):
      self.pending, self.separated, self.distance = None, False, 0.
    self.reading = None
    self.live = False

  def _sample(self, value, stamp):
    if value != self.reading:
      self.reading, self.since = value, stamp
      self.live = False
    if stamp - self.since < HOLD:
      return
    if self.pending is not None and self.pending != value:
      self.separated = True
    if not value:
      return

    if self.limit - value >= LARGE_DROP - 1e-6:
      if self.pending != value:
        self.pending, self.separated = value, False
      if not self.separated:
        self.distance = 0.  # measured from the end of the first reading
        return

    self.limit = value
    self.live = True
    if self.pending == value:
      self.pending = None

  def _frame(self, address, data, stamp):
    if address == self.cluster.address:
      if len(data) != self.cluster.size:
        self.units = None
        self._fault("units")
        return
      units = self.cluster.sigs["Cluster_Unit"].get_raw_value(data)
      if self.units is not None and units != self.units:
        self._fault("units")
      self.units, self.last_units = units, stamp
      return

    signals = self.tsr.sigs
    checksum = signals["ACM_tsrCmd_Checksum"]
    if (len(data) != self.tsr.size or checksum.calc_checksum is None or
        checksum.get_raw_value(data) != checksum.calc_checksum(address, checksum, bytearray(data))):
      self._fault("checksum")
      return
    count = signals["ACM_tsrCmd_Counter"].get_raw_value(data)
    previous, self.counter = self.counter, count if count < 15 else None
    if signals["ACM_tsrStatus"].get_raw_value(data) != 0:
      self._fault("status")
      return
    if self.units is None:
      self._fault("units")
      return
    if count == 15 or (previous is not None and count != (previous + 1) % 15):
      self._fault("counter")
      return

    self.last_sign = stamp
    raw = signals["ACM_tsrSpdDisClsMain"].get_raw_value(data)
    speed = raw * (CV.MPH_TO_MS if self.units else CV.KPH_TO_MS)
    if raw > (85 if self.units else 140) or 0 < speed < 5.5:
      self._fault("status" if raw >= 253 else "implausible")
      return
    self._sample(speed, stamp)

  def update(self, events, now, v_ego):
    elapsed = now - self.last_update
    self.last_update = now
    if not math.isfinite(v_ego):
      self._fault("invalid_speed")
      return
    if math.isfinite(elapsed) and not 0 <= elapsed <= 0.25:
      self._fault("planner_gap")
    if self.pending is not None:
      self.distance += abs(v_ego) * max(0., elapsed)
      if self.distance > CONFIRM_DISTANCE:
        self.pending = None
    if now - min(self.last_sign, self.last_units) > TIMEOUT and self.reading is not None:
      self._fault("timeout")
    for event in events:
      stamp = event.logMonoTime * 1e-9
      if not event.valid or not 0 <= now - stamp <= 0.25:
        self._fault("stale" if event.valid else "invalid_event")
        continue
      for frame in event.can:
        if frame.src == 1 and frame.address in (self.tsr.address, self.cluster.address):
          self._frame(frame.address, frame.dat, stamp)


class RivianSpeed:
  @staticmethod
  def create(cp, params):
    if cp.brand == "rivian":
      try:
        mode = params.get("SpeedLimitMode", return_default=True)
        if mode in (1, 2, 3):  # legacy Warning becomes Information
          return RivianSpeed(params, mode == 3 and cp.openpilotLongitudinalControl)
      except Exception:
        cloudlog.exception("Rivian camera initialization failed")
    return None

  def __init__(self, params, assist):
    self.params = params
    self.assist = assist
    self.camera = CameraLimit()
    self.sock = messaging.sub_sock("can")
    self.first_update = True
    self.last_log = self.last_exception = -math.inf
    self.display = 0
    if params.get("RivianCameraLimit"):
      params.remove("RivianCameraLimit")  # before publishing the first plan of this session
    self.profiles = params.get("RivPilotPersonalitySpeedOffset", return_default=True)
    try:
      offset = params.get("SpeedLimitValueOffset", return_default=True)
      self.offset = int(offset) if type(offset) in (int, str, bytes) else 15
    except (TypeError, ValueError, OverflowError):
      self.offset = 15  # SpeedLimitValueOffset default
    if params.get("SpeedLimitOffsetType", return_default=True) != 2:
      self.offset, self.profiles = 0, False

  def update(self, v_ego):
    previous = self.camera.limit
    try:
      if self.first_update:
        messaging.drain_sock_raw(self.sock)
        self.first_update = False
        return
      events = messaging.drain_sock(self.sock)
      now = time.monotonic()
      self.camera.update(events, now, v_ego)
      if self.camera.faults and now - self.last_log >= 60:
        self.last_log = now
        cloudlog.warning(f"Rivian camera faults: {dict(self.camera.faults)}")
        self.camera.faults.clear()
    except Exception:
      self.camera.limit = previous
      self.camera._fault("exception")
      now = time.monotonic()
      if now - self.last_exception >= 60:
        self.last_exception = now
        cloudlog.exception("Rivian camera update failed")
      return

    accepted = self.camera.limit
    try:
      # Display only, signed mm/s. Write on transitions.
      display = round(self.camera.limit * 1000) * (1 if self.camera.live else -1)
      if display != self.display:
        self.params.put("RivianCameraLimit", display)
        self.display = display
    except Exception:
      self.camera.limit = accepted
      if now - self.last_exception >= 60:
        self.last_exception = now
        cloudlog.exception("Rivian camera display failed")

  def cap(self, cruise, personality):
    if not self.assist or not self.camera.limit:
      return cruise
    offset = self.offset if -30 <= self.offset <= 30 else 0
    if self.profiles:
      offset = {"aggressive": 15, "standard": 8, "relaxed": 0}.get(str(personality), 0)
    return min(cruise, self.camera.limit * (1 + offset / 100))
