import math
from collections import deque
import numpy as np

from opendbc.car import rate_limit
from opendbc.car.lateral import apply_driver_steer_torque_limits, common_fault_avoidance, get_max_angle_delta_vm, get_max_angle_vm
from opendbc.car.rivian.harness import HarnessControllerParams as CCP
from opendbc.car.rivian.torque_rt import TORQUE_PROBE, TORQUE_PROBE_FRAMES, TorqueRtLimiter
from opendbc.car.rivian.values import RivianFlags
from opendbc.car.vehicle_model import VehicleModel

# EPAS angle envelope (EPAS_High_Angle_Cmd_Err)
EPAS_FW_MAX_ANGLE_BP = [0.0, 2.78, 5.56, 8.33, 12.50, 16.67, 22.22, 27.78]  # m/s
EPAS_FW_MAX_ANGLE_V  = [500, 500,  250,  150,  85,    56,    40,    25]  # deg

# EPAS windowed rate limit (EPAS_High_Actual_Angle_Rate_Err)
EPAS_FW_RATE_BP = [5.56, 8.33, 12.50, 16.67]  # m/s
EPAS_FW_RATE_V  = [4.50, 1.50, 0.60,  0.18]  # deg/frame

EPAS_FW_ANGLE_MARGIN = 0.98
EPAS_FW_RATE_MARGIN  = 0.94

# final per-frame cap inside panda's jerk limit
PANDA_STEP_MARGIN = 0.9
# The panda refuses a step of more than MAX_ANGLE_RATE in the 0.1 deg units of the request. Stay a hair inside,
# so rounding the two angles to those units can never make the step one unit larger.
PANDA_MAX_STEP = CCP.ANGLE_LIMITS.MAX_ANGLE_RATE - 1e-6

MIN_TORQUE_FRAMES = 50
HANDOFF_EXIT_DEG = 15.0      # hand back to angle when the wheel is within this of the commanded angle
UNWIND_HANDOFF_RATE = 40.0  # max wheel speed in deg/s to hand back to angle
EAC_RECOVER_FRAMES = 15     # angle frames with the EPAS EAC not active before falling back to torque (~0.15s, normal activation is under 0.05s)

# Steering that comes back after a high angle pause (turn_pause.py) starts from where the wheel is and moves the
# angle request gently: no faster than this at first, then easing up to the usual limits. It ends early once the
# request has caught up with what is asked for.
REENTRY_STEP = 0.4            # deg per frame, the wheel speed the torque to angle handback allows (UNWIND_HANDOFF_RATE)
REENTRY_HOLD_FRAMES = 100     # 1 s at that rate
REENTRY_RELAX_FRAMES = 200    # then 2 s easing up to the panda's own ceiling

# blip the torque request bit at high angle so the EPAS does not latch ToiFlt
TOI_MAX_ANGLE_DEG = 90
TOI_MAX_ANGLE_FRAMES = 89        # frames held high before a blip (~0.9s)
TOI_BLIP_FRAMES = 2              # frames to release ACM_lkaActToi

# A latched EPAS ToiFlt does not time out: the EPAS has been seen ignoring torque for a long time while openpilot
# showed engaged. It clears shortly after any frame with the torque request low, so release the request for a blip
# once it has latched. Not while the
# panda is still refusing torque frames: the EPAS loses 0x120 again and the fault comes straight back.
TOI_CLEAR_LATCH_FRAMES = 3       # ToiFlt seen this many frames in a row before releasing
TOI_CLEAR_QUIET_FRAMES = 5       # and no panda refusal for this many frames
TOI_CLEAR_RETRY_FRAMES = 50      # at most one release every 0.5 s while it stays latched
# A release is itself a blip. Two blips inside one 250 ms panda interval leave its real-time reference older than
# TorqueRtLimiter allows for, and the resume is refused, so keep every release at least this far from any other blip.
TOI_CLEAR_BLIP_GAP_FRAMES = 30

# The EPAS can also stop taking torque with no ToiFlt at all. When the driver overpowers it hard enough that
# EPAS_HandsOnLevel reaches 2 it drops ToiActive and ignores torque until the request is released and sent again
# (seen consistently on more than one truck). That state has lasted minutes with no alert,
# until a high-angle blip happened to re-arm it. Release the request the same way when the rack stops taking torque.
TOI_DROPOUT_FRAMES = 30          # rack not taking torque this long, after it had taken it on this torque stint
TOI_START_FRAMES = 150           # the EPAS can take about a second to start after a fresh request: wait longer
TOI_DROPOUT_WARN_FRAMES = 70     # still not taking torque this long after the release point: warn the driver
# keep the warning up at least this long: it turns lateral off, which ends the torque stint and would clear it the next frame
TOI_DROPOUT_WARN_HOLD_FRAMES = 300

# Above this wheel angle the rack is saturated most of the time; cap output so the
# controller can recover from saturation faster when geometry eases
HIGH_ANGLE_THRESHOLD_DEG = 90
HIGH_ANGLE_CAP_FRAC = 0.95

# angle-channel saturation warning: sustained frames where the model's commanded angle exceeds the
# deliverable envelope (tighter of the EPAS absolute limit and the VM lateral-accel limit) while
# genuinely turning -> the stock "Take Control / Turn Exceeds Steering Limit" alert. The torque
# controller's own saturation is discarded in angle mode, so the angle channel must judge this itself.
ANGLE_SAT_MIN_LAT_ACCEL = 1.0   # m/s^2, the "turning" gate (matches selfdrived)
ANGLE_SAT_FRAMES = 30           # ~0.3 s sustained before warning (100 Hz loop)


class _RateBudget:
  # sliding-window budget for the EPAS rate limit; history is CAN-quantized to 0.1 deg
  WINDOW_USER_FRAMES = 16
  WINDOW_TIME_S = 0.16

  def __init__(self):
    self.history = deque([0.0] * self.WINDOW_USER_FRAMES, maxlen=self.WINDOW_USER_FRAMES)

  def push(self, sent_angle: float) -> None:
    self.history.append(round(sent_angle * 10) / 10)

  def bounds(self, threshold_dps: float, margin: float):
    cmd_oldest = self.history[0]
    budget = threshold_dps * self.WINDOW_TIME_S * margin
    return cmd_oldest - budget, cmd_oldest + budget


def get_safety_CP():
  from opendbc.car.rivian.interface import CarInterface
  return CarInterface.get_non_essential_params("RIVIAN_R1")


def apply_steer_angle_limits_vm(apply_angle: float, apply_angle_last: float, v_ego_raw: float, steering_angle: float,
                                lat_active: bool, limits, VM: VehicleModel) -> float:
  """opendbc.car.lateral.apply_steer_angle_limits_vm with the lateral acceleration clip applied before the jerk
  limit instead of after it, so the angle sent never steps by more than the jerk limit the panda checks."""
  v_ego_raw = max(v_ego_raw, 1)

  max_angle = get_max_angle_vm(v_ego_raw, VM, limits)
  new_apply_angle = np.clip(apply_angle, -max_angle, max_angle)

  max_angle_delta = min(get_max_angle_delta_vm(v_ego_raw, VM, limits), limits.ANGLE_LIMITS.MAX_ANGLE_RATE)
  new_apply_angle = rate_limit(new_apply_angle, apply_angle_last, -max_angle_delta, max_angle_delta)

  # angle is current angle when inactive
  if not lat_active:
    new_apply_angle = steering_angle

  return float(np.clip(new_apply_angle, -limits.ANGLE_LIMITS.STEER_ANGLE_MAX, limits.ANGLE_LIMITS.STEER_ANGLE_MAX))


class ExternalController:
  def __init__(self, CP):
    self.CP = CP
    self.steer_ratio = CP.steerRatio
    self.wheelbase = CP.wheelbase
    # Two vehicle models. Every limit is worked out on the safety model, which matches the panda and never sees a
    # VIN, so it stays on 3.08 m. The angle actually asked for comes from the car's own model, so an R1T (3.45 m from
    # its VIN) gets the angle its longer wheelbase needs; the limits then cap it as before. Identical on an R1S.
    self.VM = VehicleModel(get_safety_CP())
    self.VM_cmd = VehicleModel(CP)
    # without angle hardware this collapses to a plain torque controller: torque_active
    # is pinned while lateral is active and the angle channel never engages
    self.angle_supported = bool(CP.flags & RivianFlags.ANGLE_HARNESS)
    self.gen2 = bool(CP.flags & RivianFlags.GEN2)

    # hands-on
    self.wheel_touch_cnt = 0
    self.torsion_cnt = 0
    self.torsion_sign = 0
    self.hands_on = False

    # cooperative torque mode
    self.torque_active = False
    self.torque_active_frames = 0
    self.lat_active_last = False
    self.eac_dead_frames = 0

    # angle command
    self.apply_angle_last = 0.0
    self.angle_credit_us = 0
    self.angle_ts_us = 0
    self.angle_active = False
    self.angle_saturated = False
    self.angle_sat_frames = 0
    self.rate_budget = _RateBudget()
    self.reentry_frames = REENTRY_HOLD_FRAMES + REENTRY_RELAX_FRAMES  # frames steered since a high angle pause ended
    # liveParameters, pushed in from card
    self.roll = 0.0
    self.angle_offset_deg = 0.0

    # cooperative torque
    self.apply_torque_last = 0   # rate-limiter memory; frozen through a blip
    self.torque_cmd = 0          # what actually goes on the wire (0 during a blip)
    # decoupled from torque_active so a blip does not flip angle or feature mode
    self.toi_angle_limit_counter = 0
    self.toi_blip_frames = 0     # frames of the current high angle blip sent so far
    self.toi_act_cmd = False     # sent into ACM_lkaActToi, low for 2 frames during a blip
    self.rt_limiter = TorqueRtLimiter()  # keeps requests inside the panda's real-time check
    self.torque_refused = False  # the panda refused a torque frame: it has zeroed its torque memory
    self.torque_probe_frames = 0  # a probe went out this many frames ago or less (counts down)
    self.torque_probe_enabled = False  # set by the controller: only with MADS, which is what acts on the answer
    # releasing the torque request to clear a latched EPAS ToiFlt
    self.toi_fault_frames = 0
    self.frames_since_refusal = TOI_CLEAR_QUIET_FRAMES
    self.toi_clear_frames = 0    # release frames still to send
    self.toi_clear_cooldown = 0
    # the EPAS not taking the torque we request, with or without ToiFlt
    self.toi_seen_active = False  # the EPAS has taken torque since the torque channel came on
    self.toi_inactive_frames = 0
    self.toi_dropout_warn = False  # releases have not brought it back: carstate reports a steering fault
    self.toi_dropout_warn_hold = 0

  def start_reentry(self):
    """Steering is about to come back after a high angle pause: bring the angle request in gently."""
    self.reentry_frames = 0

  def _reentry_step(self) -> float:
    relax = (self.reentry_frames - REENTRY_HOLD_FRAMES) / REENTRY_RELAX_FRAMES
    return REENTRY_STEP + (PANDA_MAX_STEP - REENTRY_STEP) * float(np.clip(relax, 0.0, 1.0))

  @staticmethod
  def _epas_max_angle(v_ego_raw: float) -> float:
    return float(np.interp(v_ego_raw, EPAS_FW_MAX_ANGLE_BP, EPAS_FW_MAX_ANGLE_V)) * EPAS_FW_ANGLE_MARGIN

  def angle_envelope(self, v_ego_raw: float) -> float:
    """The largest wheel angle the angle channel may ask for at this speed: the tighter of the EPAS's own range and
    the lateral acceleration limit, which binds above ~8 m/s and is what the panda enforces. An angle request
    starts from where the wheel is, so the channel must not start with the wheel outside it."""
    return min(self._epas_max_angle(v_ego_raw), get_max_angle_vm(max(v_ego_raw, 1.0), self.VM, CCP))

  def _angle_can_start(self, CS) -> bool:
    """The first angle request is rate limited from the last angle sent, which while off is the wheel a frame ago.
    Both that and the wheel now have to be inside the envelope: a moving wheel that has only just come inside
    would otherwise start the request from outside, and the panda limits the rate from that same last angle, so
    the request cannot be started anywhere else."""
    return max(abs(CS.out.steeringAngleDeg), abs(self.apply_angle_last)) < self.angle_envelope(CS.out.vEgoRaw)

  def update(self, CS, lat_active: bool, actuators, now_nanos, angle_paused: bool = False):
    """angle_paused: the angle channel is resting (turn_pause.py), so steering, if any, is on the torque channel."""
    self._update_hands_on(CS)
    desired_angle = math.degrees(self.VM_cmd.get_steer_from_curvature(-float(actuators.curvature), CS.out.vEgo, self.roll)) + self.angle_offset_deg
    self._update_torque_active(CS, lat_active, desired_angle, actuators, angle_paused)
    desired_lat_accel = float(actuators.curvature) * CS.out.vEgo ** 2
    now_us = now_nanos // 1000
    self.angle_credit_us = min(20000, self.angle_credit_us + max(0, now_us - self.angle_ts_us))
    self.angle_ts_us = now_us
    self._update_angle(CS, lat_active, desired_angle, desired_lat_accel)
    self._update_torque(CS, actuators)

  def _update_wheel_touched(self, wheel_touched, wheel_touched_min_count):
    self.wheel_touch_cnt += 1 if wheel_touched else -1
    self.wheel_touch_cnt = int(np.clip(self.wheel_touch_cnt, 0, wheel_touched_min_count * 2 + 1))
    return self.wheel_touch_cnt > wheel_touched_min_count

  def _update_torsion(self, torque, torque_threshold, torsion_min_count):
    abs_torque = abs(torque)
    pressed = abs_torque > torque_threshold
    sign = int(np.sign(torque))
    # reset on sign flip, opposing torque applications shouldn't accumulate
    if pressed and self.torsion_sign and sign != self.torsion_sign:
      self.torsion_cnt = 0
    else:
      self.torsion_cnt += max(1, math.ceil(abs_torque / torque_threshold)) if pressed else -1
      self.torsion_cnt = int(np.clip(self.torsion_cnt, 0, torsion_min_count * 2 + 1))
    if pressed:
      self.torsion_sign = sign
    return self.torsion_cnt > torsion_min_count

  def _update_hands_on(self, CS):
    # hands-on if any of: capacitive sensor, EPAS-side level, or torsion bar
    # GEN2 (2025+) has no SCCM_WheelTouch on the bus (carstate leaves it None)
    if not self.gen2 and CS.sccm_wheel_touch is not None:
      calibration = CS.sccm_wheel_touch["SCCM_WheelTouch_Calibration"]
      wheel_touch = self._update_wheel_touched(CS.sccm_wheel_touch["SCCM_WheelTouch_CapacitiveValue"] > calibration * 0.9, 25)
    else:
      wheel_touch = False
    torsion = self._update_torsion(CS.out.steeringTorque, 4.0, 9)
    self.hands_on = wheel_touch or torsion or CS.hands_on_level > 1

  def _update_torque_active(self, CS, lat_active: bool, desired_angle: float, actuators, angle_paused: bool = False):
    self.torque_active_frames = self.torque_active_frames + 1 if self.torque_active else 0

    # torque-only hardware: no angle channel to fall back on, torque is the only lateral channel
    if not self.angle_supported:
      self.torque_active = lat_active
      self.eac_dead_frames = 0
      self.lat_active_last = lat_active
      return

    # EPAS available and no published EacErrorCode
    epas_ready = CS.eac_status == 1 and CS.eac_error_code == 0
    # is the EPAS actually steering on angle
    eac_active = CS.eac_status == 2
    # how far the wheel is from the angle openpilot wants
    gap = abs(desired_angle - CS.out.steeringAngleDeg)

    if not lat_active:
      self.torque_active = False
    # the angle channel is resting after the wheel passed the high angle limit: torque carries the turn
    elif angle_paused:
      self.torque_active = True
    # enter torque the moment the driver touches the wheel, which is when the EPAS drops angle control
    elif self.hands_on and CS.out.steeringPressed:
      self.torque_active = True
    # EPAS lost angle and won't recover, torque re-arms it
    elif self.eac_dead_frames >= EAC_RECOVER_FRAMES:
      self.torque_active = True
    # fresh engage while EPAS is not ready yet, or with the wheel where an angle request could not start
    elif not self.lat_active_last and not (epas_ready and self._angle_can_start(CS)):
      self.torque_active = True
    # hand back to angle once hands off and the wheel is settled near the commanded angle
    elif self.torque_active and self.torque_active_frames >= MIN_TORQUE_FRAMES and not self.hands_on and epas_ready:
      in_envelope = self._angle_can_start(CS)
      # only once the wheel motion fits the EPAS rate budget
      thr_dps = float(np.interp(CS.out.vEgoRaw, EPAS_FW_RATE_BP, EPAS_FW_RATE_V)) * 100.0
      lo, hi = self.rate_budget.bounds(thr_dps, EPAS_FW_RATE_MARGIN)
      rate_settled = lo <= CS.out.steeringAngleDeg <= hi and abs(CS.out.steeringRateDeg) < UNWIND_HANDOFF_RATE
      if in_envelope and rate_settled and gap < HANDOFF_EXIT_DEG:
        self.torque_active = False

    # count consecutive frames we are trying to steer on angle but the EPAS EAC is not active
    if lat_active and not self.torque_active and not eac_active:
      self.eac_dead_frames += 1
    else:
      self.eac_dead_frames = 0

    self.lat_active_last = lat_active

  def _update_angle(self, CS, lat_active: bool, desired_angle: float, desired_lat_accel: float):
    self.angle_active = lat_active and not self.torque_active

    apply_angle = desired_angle
    saturated = False

    # use future v_ego so the jerk limit ramps the angle down before the lat-accel envelope shrinks
    v_lookahead = max(CS.out.vEgoRaw + max(CS.out.aEgo, 0.0), 1.0)
    apply_angle = apply_steer_angle_limits_vm(apply_angle, self.apply_angle_last, v_lookahead,
                                              CS.out.steeringAngleDeg, self.angle_active, CCP, self.VM)

    if self.angle_active:
      # EPAS absolute envelope
      fw_max = self._epas_max_angle(CS.out.vEgoRaw)
      # deliverable steady-state angle is the tighter of the EPAS absolute limit and the VM lateral-
      # accel limit. Commanding past it while genuinely turning means the wheel can't reach the model's
      # line -> saturation.
      angle_max = self.angle_envelope(CS.out.vEgoRaw)
      turning = abs(desired_lat_accel) > ANGLE_SAT_MIN_LAT_ACCEL
      saturated = turning and abs(desired_angle) > angle_max
      apply_angle = float(np.clip(apply_angle, -fw_max, fw_max))

      # EPAS windowed rate budget
      thr_dps = float(np.interp(CS.out.vEgoRaw, EPAS_FW_RATE_BP, EPAS_FW_RATE_V)) * 100.0
      lo, hi = self.rate_budget.bounds(thr_dps, EPAS_FW_RATE_MARGIN)
      apply_angle = float(np.clip(apply_angle, lo, hi))

      # panda's per-frame limits: the vehicle model's jerk limit, and the fixed ceiling that binds at low speed
      step = min(get_max_angle_delta_vm(max(CS.out.vEgoRaw, 1.0), self.VM, CCP) * PANDA_STEP_MARGIN, PANDA_MAX_STEP)
      if self.reentry_frames < REENTRY_HOLD_FRAMES + REENTRY_RELAX_FRAMES:
        reentry_step = self._reentry_step()
        caught_up = abs(apply_angle - self.apply_angle_last) <= reentry_step
        step = min(step, reentry_step)
        # past the hold, a request that has caught up needs no more easing
        if caught_up and self.reentry_frames >= REENTRY_HOLD_FRAMES:
          self.reentry_frames = REENTRY_HOLD_FRAMES + REENTRY_RELAX_FRAMES
        else:
          self.reentry_frames += 1
      apply_angle = float(np.clip(apply_angle, self.apply_angle_last - step, self.apply_angle_last + step))
      # Charge the actual packed displacement in tenths of a degree, as in rivian.h.
      last = math.floor((self.apply_angle_last + 1638.4) / 0.1 + 0.5) - 16384
      delta = math.floor((apply_angle + 1638.4) / 0.1 + 0.5) - 16384 - last
      available = self.angle_credit_us // 400
      if abs(delta) > available:
        delta = available if delta > 0 else -available
        apply_angle = (last + delta) / 10
      self.angle_credit_us -= abs(delta) * 400

    # debounce so a transient clamp/slew doesn't warn; counter resets whenever not saturated
    # (includes angle inactive and a handoff to the torque channel)
    self.angle_sat_frames = self.angle_sat_frames + 1 if saturated else 0
    self.angle_saturated = self.angle_sat_frames >= ANGLE_SAT_FRAMES

    self.apply_angle_last = apply_angle
    self.rate_budget.push(apply_angle)

  def notify_torque_refused(self):
    """The panda refused a 0x120 frame (echoed back on bus 192). On a refusal it zeroes its rate-limit and
    real-time memory, and refuses every request that is not within one rate step of zero, so the request must
    restart from zero or the refusals never end."""
    self.torque_refused = True

  def _update_toi_dropout(self, CS) -> bool:
    """True once the EPAS has not been taking the torque we request for long enough to release the request."""
    rack_active = getattr(CS, "toi_active", True)
    self.toi_seen_active = self.toi_seen_active or rack_active
    if rack_active or not self.torque_active or getattr(CS, "eac_status", 0) == 2:
      self.toi_inactive_frames = 0
    elif self.toi_act_cmd:
      # counts only frames that followed a sent request; our own release frames hold the count
      self.toi_inactive_frames += 1
    limit = TOI_DROPOUT_FRAMES if self.toi_seen_active else TOI_START_FRAMES
    if self.toi_inactive_frames >= limit + TOI_DROPOUT_WARN_FRAMES:
      self.toi_dropout_warn_hold = TOI_DROPOUT_WARN_HOLD_FRAMES
    elif rack_active:
      self.toi_dropout_warn_hold = 0
    self._count_down_toi_dropout_warn()
    return self.toi_inactive_frames >= limit

  def _count_down_toi_dropout_warn(self):
    # the warning outlives the torque stint it was raised in, and clears early only once the EPAS takes torque again
    self.toi_dropout_warn = self.toi_dropout_warn_hold > 0
    self.toi_dropout_warn_hold = max(self.toi_dropout_warn_hold - 1, 0)

  def _toi_clear_release(self, CS, toi_act: bool) -> bool:
    """True on the frames where the torque request must be released to clear a latched EPAS ToiFlt, or to re-arm an EPAS
    that stopped taking torque without one. The release goes out as a blip (torque 0, request low), which the panda
    accepts at any time: it is not a steer_req mismatch."""
    self.toi_fault_frames = self.toi_fault_frames + 1 if getattr(CS, "toi_fault", False) else 0
    self.toi_clear_cooldown = max(self.toi_clear_cooldown - 1, 0)
    dropout = self._update_toi_dropout(CS)
    if (self.toi_clear_frames == 0 and self.toi_clear_cooldown == 0 and (self.toi_fault_frames >= TOI_CLEAR_LATCH_FRAMES or dropout) and
        self.frames_since_refusal >= TOI_CLEAR_QUIET_FRAMES and toi_act and
        self.rt_limiter.frames_since_blip >= TOI_CLEAR_BLIP_GAP_FRAMES):
      self.toi_clear_frames = TOI_BLIP_FRAMES
      self.toi_clear_cooldown = TOI_CLEAR_RETRY_FRAMES
      # the release also serves the high-angle blip, so restart that count: the next one is a full interval away
      self.toi_angle_limit_counter = 0
    if self.toi_clear_frames > 0:
      self.toi_clear_frames -= 1
      return True
    return False

  def _update_torque(self, CS, actuators):
    if not self.torque_active:
      self.apply_torque_last = 0
      self.torque_cmd = 0
      self.toi_act_cmd = False
      self.toi_angle_limit_counter = 0
      self.toi_blip_frames = 0
      self.rt_limiter.reset()
      self.torque_refused = False
      self.torque_probe_frames = max(self.torque_probe_frames - 1, 0)
      self.toi_fault_frames = 0
      self.toi_clear_frames = 0
      self.toi_clear_cooldown = 0
      self.toi_seen_active = False
      self.toi_inactive_frames = 0
      self._count_down_toi_dropout_warn()
      return

    probe = self.torque_refused and self.torque_probe_enabled
    self.torque_probe_frames = max(self.torque_probe_frames - 1, 0)
    if self.torque_refused:
      self.apply_torque_last = 0
      self.rt_limiter.refused()
      self.torque_refused = False
      self.frames_since_refusal = 0
    else:
      self.frames_since_refusal = min(self.frames_since_refusal + 1, TOI_CLEAR_QUIET_FRAMES)

    v_ego = CS.out.vEgoRaw
    steer_max = round(float(np.interp(v_ego, CCP.STEER_MAX_LOOKUP[0], CCP.STEER_MAX_LOOKUP[1])))
    new_torque = int(round(float(actuators.torque) * steer_max))
    apply_torque = apply_driver_steer_torque_limits(new_torque, self.apply_torque_last,
                                                    CS.out.steeringTorque, CCP, steer_max)

    if abs(CS.out.steeringAngleDeg) > HIGH_ANGLE_THRESHOLD_DEG:
      cap = int(round(steer_max * HIGH_ANGLE_CAP_FRAC))
      apply_torque = max(-cap, min(cap, apply_torque))
    apply_torque = self.rt_limiter.limit(apply_torque)
    if probe:
      apply_torque = TORQUE_PROBE if CS.out.steeringTorque >= 0 else -TORQUE_PROBE

    # blip the torque request when held at high angle so the EPAS does not latch ToiFlt.
    # apply_torque_last is FROZEN through the blip so torque resumes at the pre-blip value
    # (no assist sawtooth); the panda holds last torque for its rate limit through a
    # tolerated steer_req cut, so the resume passes safety (dev-shipped behavior).
    self.toi_angle_limit_counter, toi_act = common_fault_avoidance(
      abs(CS.out.steeringAngleDeg) >= TOI_MAX_ANGLE_DEG, self.torque_active,
      self.toi_angle_limit_counter, TOI_MAX_ANGLE_FRAMES, TOI_BLIP_FRAMES)
    # a blip that has started runs its full length, even if the wheel comes back inside the angle meanwhile
    if not toi_act:
      self.toi_blip_frames += 1
    elif 0 < self.toi_blip_frames < TOI_BLIP_FRAMES:
      self.toi_blip_frames += 1
      toi_act = False
    else:
      self.toi_blip_frames = 0
    if self._toi_clear_release(CS, toi_act):
      toi_act = False
    self.toi_act_cmd = toi_act
    if toi_act:
      self.apply_torque_last = apply_torque
      self.torque_cmd = apply_torque
      self.rt_limiter.sent(apply_torque)
      if probe:
        self.torque_probe_frames = TORQUE_PROBE_FRAMES
    else:
      self.torque_cmd = 0
      self.rt_limiter.blip()
