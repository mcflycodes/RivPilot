#!/usr/bin/env python3
import math
import numpy as np
from collections import deque
from typing import Any

import capnp
from openpilot.cereal import messaging, log, custom
from opendbc.car.structs import car
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL, Priority, config_realtime_process
from openpilot.common.swaglog import cloudlog
from openpilot.common.simple_kalman import KF1D

from opendbc.car import structs
from opendbc.car.hyundai.values import HyundaiFlags
from opendbc.sunnypilot.car.hyundai.values import HyundaiFlagsSP


# Default lead acceleration decay set to 50% at 1s
_LEAD_ACCEL_TAU = 1.5

# radar tracks
SPEED, ACCEL = 0, 1     # Kalman filter states enum

# stationary qualification parameters
V_EGO_STATIONARY = 4.   # no stationary object flag below this speed

RADAR_TO_CAMERA = 1.52  # RADAR is ~ 1.5m ahead from center of mesh frame


class KalmanParams:
  def __init__(self, dt: float):
    # Lead Kalman Filter params, calculating K from A, C, Q, R requires the control library.
    # hardcoding a lookup table to compute K for values of radar_ts between 0.01s and 0.2s
    assert dt > .01 and dt < .2, "Radar time step must be between .01s and 0.2s"
    self.A = [[1.0, dt], [0.0, 1.0]]
    self.C = [1.0, 0.0]
    #Q = np.matrix([[10., 0.0], [0.0, 100.]])
    #R = 1e3
    #K = np.matrix([[ 0.05705578], [ 0.03073241]])
    dts = [i * 0.01 for i in range(1, 21)]
    K0 = [0.12287673, 0.14556536, 0.16522756, 0.18281627, 0.1988689,  0.21372394,
          0.22761098, 0.24069424, 0.253096,   0.26491023, 0.27621103, 0.28705801,
          0.29750003, 0.30757767, 0.31732515, 0.32677158, 0.33594201, 0.34485814,
          0.35353899, 0.36200124]
    K1 = [0.29666309, 0.29330885, 0.29042818, 0.28787125, 0.28555364, 0.28342219,
          0.28144091, 0.27958406, 0.27783249, 0.27617149, 0.27458948, 0.27307714,
          0.27162685, 0.27023228, 0.26888809, 0.26758976, 0.26633338, 0.26511557,
          0.26393339, 0.26278425]
    self.K = [[np.interp(dt, dts, K0)], [np.interp(dt, dts, K1)]]


class Track:
  def __init__(self, identifier: int, v_lead: float, kalman_params: KalmanParams):
    self.short_range = False
    self.identifier = identifier
    self.cnt = 0
    self.aLeadTau = FirstOrderFilter(_LEAD_ACCEL_TAU, 0.45, DT_MDL)
    self.K_A = kalman_params.A
    self.K_C = kalman_params.C
    self.K_K = kalman_params.K
    self.kf = KF1D([[v_lead], [0.0]], self.K_A, self.K_C, self.K_K)

  def update(self, d_rel: float, y_rel: float, v_rel: float, v_lead: float):
    # relative values, copy
    self.dRel = d_rel   # LONG_DIST
    self.yRel = y_rel   # -LAT_DIST
    self.vRel = v_rel   # REL_SPEED
    self.vLead = v_lead

    # computed velocity and accelerations
    if self.cnt > 0:
      self.kf.update(self.vLead)

    self.vLeadK = float(self.kf.x[SPEED][0])
    self.aLeadK = float(self.kf.x[ACCEL][0])

    # Learn if constant acceleration
    if abs(self.aLeadK) < 0.5:
      self.aLeadTau.x = _LEAD_ACCEL_TAU
    else:
      self.aLeadTau.update(0.0)

    self.cnt += 1

  def get_RadarState(self, model_prob: float = 0.0):
    return {
      "dRel": float(self.dRel),
      "yRel": float(self.yRel),
      "vRel": float(self.vRel),
      "vLead": float(self.vLead),
      "vLeadK": float(self.vLeadK),
      "aLeadK": float(self.aLeadK),
      "aLeadTau": float(self.aLeadTau.x),
      "present": True,
      "modelProb": model_prob,
      "radar": True,
      "radarTrackId": self.identifier,
    }

  def potential_low_speed_lead(self, v_ego: float):
    # stop for stuff in front of you and low speed, even without model confirmation
    # Radar points closer than 0.75, are almost always glitches on toyota radars
    return not self.short_range and abs(self.yRel) < 1.0 and (v_ego < V_EGO_STATIONARY) and (0.75 < self.dRel < 25)

  def __str__(self):
    ret = f"x: {self.dRel:4.1f}  y: {self.yRel:4.1f}  v: {self.vRel:4.1f}  a: {self.aLeadK:4.1f}"
    return ret


def laplacian_pdf(x: float, mu: float, b: float):
  b = max(b, 1e-4)
  return math.exp(-abs(x-mu)/b)


def match_vision_to_track(v_ego: float, lead: capnp._DynamicStructReader, tracks: dict[int, Track]):
  offset_vision_dist = lead.x[0] - RADAR_TO_CAMERA

  def prob(c):
    prob_d = laplacian_pdf(c.dRel, offset_vision_dist, lead.xStd[0])
    prob_y = laplacian_pdf(c.yRel, -lead.y[0], lead.yStd[0])
    prob_v = laplacian_pdf(c.vRel + v_ego, lead.v[0], lead.vStd[0])

    # This isn't exactly right, but it's a good heuristic
    return prob_d * prob_y * prob_v

  track = max(tracks.values(), key=prob)

  # if no 'sane' match is found return -1
  # stationary radar points can be false positives
  dist_sane = abs(track.dRel - offset_vision_dist) < max([(offset_vision_dist)*.25, 5.0])
  vel_sane = (abs(track.vRel + v_ego - lead.v[0]) < 10) or (v_ego + track.vRel > 3)
  if dist_sane and vel_sane:
    return track
  else:
    return None


def get_RadarState_from_vision(lead_msg: capnp._DynamicStructReader, v_ego: float, model_v_ego: float, lead_prob: float):
  lead_v_rel_pred = lead_msg.v[0] - model_v_ego
  return {
    "dRel": float(lead_msg.x[0] - RADAR_TO_CAMERA),
    "yRel": float(-lead_msg.y[0]),
    "vRel": float(lead_v_rel_pred),
    "vLead": float(v_ego + lead_v_rel_pred),
    "vLeadK": float(v_ego + lead_v_rel_pred),
    "aLeadK": float(lead_msg.a[0]),
    "aLeadTau": 0.3,
    "modelProb": float(lead_prob),
    "present": True,
    "radar": False,
    "radarTrackId": -1,
  }


def get_lead(v_ego: float, ready: bool, tracks: dict[int, Track], lead_msg: capnp._DynamicStructReader,
             model_v_ego: float, lead_prob: float, CP: structs.CarParams, CP_SP: structs.CarParamsSP,
             low_speed_override: bool = True) -> dict[str, Any]:
  # Determine leads, this is where the essential logic happens
  if len(tracks) > 0 and ready and lead_prob > .5:
    track = match_vision_to_track(v_ego, lead_msg, tracks)
  else:
    track = None

  lead_dict = {'present': False}
  if track is not None:
    lead_dict = track.get_RadarState(lead_prob)
    lead_dict = get_custom_yrel(CP, CP_SP, lead_dict, lead_msg)
  elif (track is None) and ready and (lead_prob > .5):
    lead_dict = get_RadarState_from_vision(lead_msg, v_ego, model_v_ego, lead_prob)

  if low_speed_override:
    low_speed_tracks = [c for c in tracks.values() if c.potential_low_speed_lead(v_ego)]
    if len(low_speed_tracks) > 0:
      closest_track = min(low_speed_tracks, key=lambda c: c.dRel)

      # Only choose new track if it is actually closer than the previous one
      if (not lead_dict['present']) or (closest_track.dRel < lead_dict['dRel']):
        lead_dict = closest_track.get_RadarState()

  return lead_dict


def get_custom_yrel(CP: structs.CarParams, CP_SP: structs.CarParamsSP, lead_dict: dict[str, Any],
                    lead_msg: capnp._DynamicStructReader) -> dict[str, Any]:
  if CP.brand == "hyundai" and (CP_SP.flags & HyundaiFlagsSP.ENHANCED_SCC or
                                CP.flags & (HyundaiFlags.CANFD_CAMERA_SCC | HyundaiFlags.CAMERA_SCC)):
    lead_dict['yRel'] = float(-lead_msg.y[0])

  return lead_dict


def near_path(position, d_rel: float, y_rel: float) -> bool:
  # Project onto the model polyline in camera coordinates (right positive).
  x, y = np.asarray(position.x), np.asarray(position.y)
  if len(x) < 2 or len(x) != len(y) or x[-1] < max(3.0, d_rel + RADAR_TO_CAMERA):
    return False
  dx, dy = np.diff(x), np.diff(y)
  rx, ry = d_rel + RADAR_TO_CAMERA - x[:-1], -y_rel - y[:-1]
  u = np.clip((rx * dx + ry * dy) / np.maximum(dx**2 + dy**2, 1e-6), 0, 1)
  return bool(np.min(np.hypot(rx - u * dx, ry - u * dy)) <= min(3.0, 1.2 + 0.06 * d_rel))


class RivianLeadHold:
  """Follow a confirmed lead across radar slot changes. Only vision matches renew the hold."""

  def __init__(self):
    self.matches = 0
    self.x = self.y = self.speed = 0.0
    self.last_update = self.last_match = self.last_radar = 0

  def update(self, now: int, v_ego: float, yaw_rate: float, position, tracks: dict[int, Track],
             matched: Track | None, lead: dict[str, Any]) -> dict[str, Any]:
    dt = (now - self.last_update) * 1e-9
    self.last_update = now
    if not 0 < dt <= 0.5 or now - self.last_match > 3_000_000_000 or now - self.last_radar > 500_000_000:
      self.matches = 0

    target = None
    if self.matches:
      # First-order rotation into the new ego frame. Radar y and yaw are left positive.
      angle = yaw_rate * dt
      x = self.x + (self.speed - v_ego) * dt
      self.x, self.y = x + self.y * angle, self.y - x * angle
      nearby = [t for t in tracks.values() if abs(t.dRel - self.x) < 2.5 and abs(t.yRel - self.y) < 2.0]
      candidates = [t for t in nearby if abs(t.vLead - self.speed) < 3.0]
      target = min(candidates, key=lambda t: abs(t.dRel - self.x) + abs(t.yRel - self.y), default=None)

      # Two beams can report the same vehicle. Prefer the vision match only when both
      # returns pass continuity and closely agree with each other.
      if (target is not None and matched is not None and matched.short_range != target.short_range and matched in candidates
          and abs(matched.dRel - target.dRel) < 1.0 and abs(matched.yRel - target.yRel) < 0.75
          and abs(matched.vLead - target.vLead) < 1.0):
        target = matched

      if nearby and target is None:
        # Conflicting velocity measurements are not a radar dropout.
        self.matches = 0

    # A different vision match must neither renew nor immediately displace a confirmed object.
    if matched is not None and (self.matches < 5 or matched is target):
      # Out-of-path vision matches may drive the normal lead, but cannot arm or renew a hold.
      if not near_path(position, matched.dRel, matched.yRel):
        self.matches = 0
        return lead
      self.matches = self.matches + 1 if matched is target else 1
      self.last_match = now
      target = matched
    elif self.matches < 5:
      self.matches = 0
      return lead

    if target is not None:
      self.x, self.y, self.speed = target.dRel, target.yRel, target.vLead
      self.last_radar = now
    if matched is not None and matched is target:
      return lead

    if not (0 <= v_ego <= 20 and abs(self.speed) <= 5 and self.x >= 0.5):
      if matched is None:
        self.matches = 0
      return lead
    # A noisy path can move across the object. Recheck every frame without renewing the timer.
    if not near_path(position, self.x, self.y):
      return lead
    # Never override a live vision lead. A nearer radar-only override also takes priority.
    if lead['present'] and (lead['modelProb'] > .5 or self.x >= lead['dRel'] - 1.0):
      return lead

    # Never fuse another object's model acceleration into the held radar lead.
    if target is not None:
      held = target.get_RadarState()
      held["radarTrackId"] = -2  # distinguish held leads in radarState logs
      return held
    # Brief radar dropout. Coast at constant speed without inheriting stale acceleration.
    return {"dRel": self.x, "yRel": self.y, "vRel": self.speed - v_ego, "vLead": self.speed, "vLeadK": self.speed,
            "aLeadK": 0.0, "aLeadTau": _LEAD_ACCEL_TAU, "present": True, "modelProb": 0.0, "radar": True, "radarTrackId": -2}


class RadarD:
  def __init__(self, CP: structs.CarParams, CP_SP: structs.CarParams, delay: float = 0.0):
    self.CP = CP
    self.CP_SP = CP_SP

    self.current_time = 0.0
    self.hold = RivianLeadHold() if CP.brand == "rivian" else None
    self.tracks: dict[int, Track] = {}
    self.kalman_params = KalmanParams(DT_MDL)
    self.lead_prob_filters = [FirstOrderFilter(0.0, 0.2, DT_MDL) for _ in range(2)]

    self.v_ego = 0.0
    self.v_ego_hist = deque([0.0], maxlen=int(round(delay / DT_MDL))+1)
    self.last_v_ego_frame = -1

    self.radar_state: capnp._DynamicStructBuilder | None = None
    self.radar_state_valid = False

    self.ready = False

  def update(self, sm: messaging.SubMaster, rr: car.RadarData):
    self.ready = sm.seen['modelV2']

    if sm.recv_frame['carState'] != self.last_v_ego_frame:
      self.v_ego = sm['carState'].vEgo
      self.v_ego_hist.append(self.v_ego)
      self.last_v_ego_frame = sm.recv_frame['carState']

    ar_pts = {pt.trackId: pt for pt in rr.points}

    # *** remove missing points from meta data ***
    for ids in list(self.tracks.keys()):
      if ids not in ar_pts:
        self.tracks.pop(ids, None)

    # *** compute the tracks ***
    for ids in ar_pts:
      rpt = ar_pts[ids]

      # align v_ego by a fixed time to align it with the radar measurement
      v_lead = rpt.vRel + self.v_ego_hist[0]

      # create the track if it doesn't exist or it's a new track
      if ids not in self.tracks:
        self.tracks[ids] = Track(ids, v_lead, self.kalman_params)
      self.tracks[ids].update(rpt.dRel, rpt.yRel, rpt.vRel, v_lead)

      if self.hold is not None:
        self.tracks[ids].short_range = rpt.deprecated.measured

    # *** publish radarState ***
    self.radar_state_valid = sm.all_checks()
    self.radar_state = log.RadarState.new_message()
    self.radar_state.mdMonoTime = sm.logMonoTime['modelV2']
    self.radar_state.radarErrors = rr.errors

    if len(sm['modelV2'].velocity.x):
      model_v_ego = sm['modelV2'].velocity.x[0]
    else:
      model_v_ego = self.v_ego
    leads_v3 = sm['modelV2'].leadsV3
    if len(leads_v3) > 1:
      for i in range(2):
        # Asymmetric filter on lead prob to keep lead when uncertain
        lead_prob = leads_v3[i].prob
        if lead_prob > self.lead_prob_filters[i].x:
          self.lead_prob_filters[i].x = lead_prob
        else:
          self.lead_prob_filters[i].update(lead_prob)

      prob = self.lead_prob_filters[0].x
      lead = get_lead(self.v_ego, self.ready, self.tracks, leads_v3[0], model_v_ego, prob, self.CP, self.CP_SP)
      if self.hold is not None:
        errors = rr.errors
        healthy = self.radar_state_valid and not (errors.canError or errors.radarFault or errors.wrongConfig or errors.radarUnavailableTemporary)
        if healthy and self.CP.steerRatio > 0 and self.CP.wheelbase > 0 and math.isfinite(sm["carState"].steeringAngleDeg):
          # The low-speed radar-only override has zero model probability and cannot confirm a lead.
          matched = self.tracks[lead['radarTrackId']] if lead.get('radar') and lead['modelProb'] > .5 else None
          yaw_rate = self.v_ego * math.tan(math.radians(sm['carState'].steeringAngleDeg) / self.CP.steerRatio) / self.CP.wheelbase
          lead = self.hold.update(sm.logMonoTime['modelV2'], self.v_ego, yaw_rate, sm['modelV2'].position, self.tracks, matched, lead)
        else:
          self.hold.matches = 0
      self.radar_state.leadOne = lead
      self.radar_state.leadTwo = get_lead(self.v_ego, self.ready, self.tracks, leads_v3[1], model_v_ego, self.lead_prob_filters[1].x,
                                          self.CP, self.CP_SP, low_speed_override=False)
    elif self.hold is not None:
      self.hold.matches = 0

  def publish(self, pm: messaging.PubMaster):
    assert self.radar_state is not None

    radar_msg = messaging.new_message("radarState")
    radar_msg.valid = self.radar_state_valid
    radar_msg.radarState = self.radar_state
    pm.send("radarState", radar_msg)


# fuses camera and radar data for best lead detection
def main() -> None:
  config_realtime_process(6, Priority.CTRL_LOW)

  # wait for stats about the car to come in from controls
  cloudlog.info("radard is waiting for CarParams")
  CP = messaging.log_from_bytes(Params().get("CarParams", block=True), car.CarParams)
  cloudlog.info("radard got CarParams")

  cloudlog.info("radard is waiting for CarParamsSP")
  CP_SP = messaging.log_from_bytes(Params().get("CarParamsSP", block=True), custom.CarParamsSP)
  cloudlog.info("radard got CarParamsSP")

  # *** setup messaging
  sm = messaging.SubMaster(['modelV2', 'carState', 'radarTracks'], poll='modelV2')
  pm = messaging.PubMaster(['radarState'])

  RD = RadarD(CP, CP_SP, CP.radarDelay)

  while 1:
    sm.update()

    RD.update(sm, sm['radarTracks'])
    RD.publish(pm)


if __name__ == "__main__":
  main()
