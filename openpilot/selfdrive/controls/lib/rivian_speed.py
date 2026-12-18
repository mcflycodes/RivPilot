"""Rivian camera-only cruise ceiling. State belongs to one onroad plannerd session."""
import math
import time
from collections import Counter

import openpilot.cereal.messaging as messaging
from openpilot.common.constants import CV
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.controls.lib.rivian_gap import SPEED, profile_name, read_gap

HOLD = 2.0
TIMEOUT = 2.0
HIGHWAY_SPEED = 55 * CV.MPH_TO_MS
HIGHWAY_GRACE = 3.5
SLOWING_DELTA = 0.2  # m/s lost over the initial hold
RETURN_HOLD = 0.3
LARGE_DROP = 30 * CV.MPH_TO_MS
CONFIRM_DISTANCE = 3000.0
DIRECT_CHANGE_DISTANCE = 150.0  # Two interpretations of one sign can each last two seconds at highway speed.
CONFIRM_SECONDS = 180.0
REPEAT_SECONDS = 600.0


class CameraLimit:
  def __init__(self):
    from opendbc.can.dbc import DBC
    dbc = DBC("rivian_primary_actuator")
    self.tsr = dbc.name_to_msg["ACM_tsrCmd"]
    self.cluster = dbc.name_to_msg["Cluster"]
    self.units = None
    self.last_units = self.last_sign = self.last_update = -math.inf
    self.last_can = self.last_arrival = -math.inf
    self.clock_candidate = -math.inf
    self.counter = None
    self.limit = 0.
    self.ego = self.start_ego = 0.
    self.deferred = None
    self.deadline = 0.
    self.faults = Counter()
    self.distance = 0.
    self.pending = None
    self.separated = False
    self.reading = None
    self.since = self.pending_stamp = 0.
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
      self.start_ego = self.ego
      self.live = False
    if stamp - self.since < HOLD:
      return
    if not value:
      self.separated = self.pending is not None
      return

    # Compare subsequent signs to the qualified limit, even during its grace period.
    qualified = self.deferred if self.deferred is not None else self.limit
    highway_drop = 10 * CV.MPH_TO_MS if self.units else 15 * CV.KPH_TO_MS
    if qualified - value >= LARGE_DROP - 1e-6:
      if value == self.pending and not self.separated:
        return  # Keep the original qualification point while the sign stays visible.
      age = stamp - self.pending_stamp
      if value == self.pending:
        confirmed = age <= REPEAT_SECONDS
      else:
        confirmed = (self.pending is not None and age <= CONFIRM_SECONDS and self.distance <= CONFIRM_DISTANCE
                     and (self.separated or self.distance >= DIRECT_CHANGE_DISTANCE))
      if not confirmed:
        self.pending, self.pending_stamp = value, stamp
        self.distance = 0.
        self.separated = False
        return
    elif self.deferred == value:
      return  # Repeated CAN frames are not independent signs.
    elif (self.deferred is None and self.limit - value >= highway_drop - 1e-6
          and min(self.start_ego, self.ego) >= HIGHWAY_SPEED and self.start_ego - self.ego < SLOWING_DELTA - 1e-6):
      # Decide once, before a cap could cause the very slowdown we are measuring.
      self.deferred = value
      self.deadline = self.last_update + HIGHWAY_GRACE
      self.pending, self.separated = None, False
      return

    self.deferred = None
    self.limit = value
    self.live = True
    self.pending, self.separated = None, False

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
    if self.units is None or stamp - self.last_units > TIMEOUT:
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
    self.ego = v_ego
    self._process(events, now, elapsed)
    if self.deferred is not None and now >= self.deadline:
      # A brief return to the held limit can veto the drop, never raise the limit.
      # Blanks or lost transport cannot erase an already qualified lower sign.
      if self.reading != self.limit or self.last_sign - self.since < RETURN_HOLD - 1e-6:
        self.limit = self.deferred
        self.live = self.reading == self.limit and self.last_sign - self.since >= HOLD
      self.deferred = None

  def _process(self, events, now, elapsed):
    if math.isfinite(elapsed) and not 0 <= elapsed <= 0.25:
      self._fault("planner_gap")
    if self.pending is not None:
      self.distance += abs(self.ego) * max(0., elapsed)

    # Compare CAN timestamps only with CAN timestamps. Local time detects a silent stream.
    newest = max((event.logMonoTime * 1e-9 for event in events), default=self.last_can)
    # Require a second advancing sample before accepting a new CAN clock epoch.
    if events and (newest < self.last_can - TIMEOUT or not math.isfinite(self.last_can) or
                   newest - self.last_can > now - self.last_arrival + TIMEOUT):
      if not 0 < newest - self.clock_candidate <= TIMEOUT:
        self.clock_candidate = newest
        self._fault("timeout")
        return
      # A previous epoch cannot qualify a sign or confirm a large drop.
      self.last_can = self.last_sign = self.last_units = -math.inf
      self.counter = self.units = self.pending = None
      self.distance = 0.
      self.separated = False
    self.clock_candidate = -math.inf
    if self.reading is not None and (now - self.last_arrival > TIMEOUT or newest - min(self.last_sign, self.last_units) > TIMEOUT):
      self._fault("timeout")
    if newest > self.last_can:
      self.last_arrival = now
    for event in events:
      stamp = event.logMonoTime * 1e-9
      if not event.valid or stamp <= self.last_can or newest - stamp > 0.25:
        self._fault("stale" if event.valid else "invalid_event")
        continue
      self.last_can = stamp
      for frame in event.can:
        if frame.src == 1 and frame.address in (self.tsr.address, self.cluster.address):
          self._frame(frame.address, frame.dat, stamp)


def setting(params, key, default, choices):
  value = params.get(key)
  return value if type(value) is type(default) and value in choices else default


def camera_mode(params):
  mode = setting(params, "SpeedLimitMode", 1, range(4))
  return 1 if mode == 2 else mode


def camera_offset(params):
  # Missing keys use Rivian defaults without changing other brands' defaults.
  if setting(params, "SpeedLimitOffsetType", 2, range(3)) != 2:
    return 0
  if setting(params, "RivPilotPersonalitySpeedOffset", True, (True, False)):
    return None
  return setting(params, "SpeedLimitValueOffset", 15, range(-30, 31))


class RivianSpeed:
  @staticmethod
  def create(cp, params):
    if cp.brand == "rivian":
      try:
        mode = camera_mode(params)
        if mode:
          return RivianSpeed(params, mode == 3 and cp.openpilotLongitudinalControl)
      except Exception:
        cloudlog.exception("Rivian camera initialization failed")
    return None

  def __init__(self, params, assist):
    self.assist = assist
    self.camera = CameraLimit()
    self.sock = messaging.sub_sock("can")
    self.first_update = True
    self.last_log = self.last_exception = -math.inf
    self.offset = camera_offset(params)
    self.profile_offsets = {name: read_gap(params, key) for name, key in SPEED.items()} if self.offset is None else {}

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

  def cap(self, cruise, personality):
    if not self.assist or not self.camera.limit:
      return cruise
    offset = self.offset
    if offset is None:
      offset = self.profile_offsets.get(profile_name(personality), 0)
    return min(cruise, self.camera.limit * (1 + offset / 100))
