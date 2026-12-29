#ifndef SAFETY_MODES_RIVIAN_H
#define SAFETY_MODES_RIVIAN_H

#include "opendbc/safety/declarations.h"

static uint8_t rivian_get_counter(const CANPacket_t *msg) {
  // Signal: ESP_Status_Counter, VDM_PropStatus_Counter
  return msg->data[1] & 0xFU;
}

static uint32_t rivian_get_checksum(const CANPacket_t *msg) {
  return msg->data[0];
}

static uint8_t rivian_checksum(const CANPacket_t *msg, uint8_t poly, uint8_t xor_output) {
  uint32_t len = GET_LEN(msg);

  uint8_t crc = 0;
  // Skip the checksum byte
  for (uint32_t i = 1U; i < len; i++) {
    crc = crc8_update(crc, msg->data[i], poly);
  }
  return crc ^ xor_output;
}

static uint32_t rivian_compute_checksum(const CANPacket_t *msg) {
  uint8_t chksum = 0;
  if (msg->addr == 0x208U) {
    chksum = rivian_checksum(msg, 0x1D, 0xB1);
  }
  if (msg->addr == 0x150U) {
    chksum = rivian_checksum(msg, 0x1D, 0x9A);
  }
  if (msg->addr == 0x380U) {
    chksum = rivian_checksum(msg, 0x1D, 0x1E);
  }
  if (msg->addr == 0x38FU) {
    chksum = rivian_checksum(msg, 0x1D, 0x37);
  }
  if (msg->addr == 0x100U) {
    chksum = rivian_checksum(msg, 0x1D, 0x5F);
  }
  if (msg->addr == 0x390U) {
    chksum = rivian_checksum(msg, 0x1D, 0xC2);
  }
  if (msg->addr == 0x162U) {
    chksum = rivian_checksum(msg, 0x1D, 0xD1);
  }
  return chksum;
}

// RivPilot: the xnor angle harness cuts the stock ACM's ACM_Status (0x100) and ACM_SteeringControl (0x110)
// on the way to the car and openpilot sends its own. Stalk authorization also applies to stock steering.
static bool rivian_angle_harness(void) {
  const uint16_t FLAG_RIVIAN_ANGLE_CONTROL = 4U;
  return GET_FLAG(safety_setup.current_safety_param, FLAG_RIVIAN_ANGLE_CONTROL);
}

static bool rivian_staged_stalk(void) {
  return rivian_angle_harness() && GET_FLAG(safety_setup.alternative_experience, ALT_EXP_RIVIAN_STAGED_STALK);
}

// Angle harness: the torque request is released for up to this many frames (zero torque, request bit low) to
// stop the EPAS latching a torque overlay fault, then resumes at the torque it had. The torque memory is held
// through such a release so the resume is not a rate violation, but only this long and not back to back.
#define RIVIAN_MAX_RELEASE_FRAMES 2
#define RIVIAN_MIN_FRAMES_BETWEEN_RELEASES 2

// RivPilot MADS, angle harness only: steering may be on without ACC.
//   granted by: the ACM entering ACC, or the driver pushing the stalk up one detent while ACC is off
//   ended by:   the brake pedal (if set so), an invalid or missing rx message, two speed sources that disagree,
//               or openpilot not reporting steering engaged for a few seconds (safety.h)
// Whether the brake ends it, suspends it while pressed, or leaves it alone is the driver's setting.
//
// The ACC stalk is also the gear selector. A stalk movement is a request to steer only if it began in Drive,
// with no other gear asked for, and above walking pace. One that began otherwise is a gear selection for as
// long as the stalk is held, whatever the truck does meanwhile: it has to come back to idle first.
// openpilot applies the same rule a little more strictly (car/rivian/stalk.py, 5 mph), so that it never
// counts on a permission the panda did not give.
#define RIVIAN_STALK_MIN_SPEED 2000  // 2 m/s, in vehicle_speed units
#define RIVIAN_STALK_FRAME_GAP_US 50000U
#define RIVIAN_STALK_UP_REARM_US 750000U
#define RIVIAN_STALK_UP_CLICK_US 1000000U
#define RIVIAN_STALK_ACM_ENGAGE_US 500000U

// Angle harness: how fast the angle request may move, in the 0.1 deg units of the request. One frame may move it
// by no more than this, however much time has passed: the rate openpilot limits itself to (2.5 deg per 10 ms
// frame, HarnessControllerParams.ANGLE_LIMITS.MAX_ANGLE_RATE).
#define RIVIAN_MAX_ANGLE_DELTA 25U
// And each unit it moves costs this much time that has really passed: the same rate.
#define RIVIAN_ANGLE_UNIT_US 400U
// Time not yet spent on movement is kept, up to two frame periods: a frame that comes late and the one after
// it may both move by a full frame's worth. Beyond that, movement is bounded by the time that really passed,
// however many frames arrive in it.
#define RIVIAN_ANGLE_CREDIT_MAX_US 20000U

static uint32_t rivian_min_u32(uint32_t a, uint32_t b) {
  return (a < b) ? a : b;
}

static bool rivian_torque_release_allowed(int desired_torque, bool steer_req) {
  const bool release = rivian_angle_harness() && (safety.controls_allowed || safety.controls_allowed_lateral) && !steer_req &&
                       (desired_torque == 0) && (safety.desired_torque_last != 0);
  const bool continuing = safety.invalid_steer_req_count > 0;
  const bool allowed = release && (safety.invalid_steer_req_count < RIVIAN_MAX_RELEASE_FRAMES) &&
                       (continuing || (safety.valid_steer_req_count >= RIVIAN_MIN_FRAMES_BETWEEN_RELEASES));
  if (allowed) {
    safety.invalid_steer_req_count += 1;
    safety.valid_steer_req_count = 0;
  }
  return allowed;
}

// Angle harness: openpilot relays the VDM's VDM_AdasSts (0x162) to the ACM, so it can withhold the driver's ACC
// request or tell the ACM the driver canceled. VDM_UserAdasRequest in it is the ACC stalk:
//   0 = idle, 1 = up one detent (cancel), 2 = up two, 3 = down one and 4 = down two (ACC on, resume)
// Idle and cancel may always be relayed: they can only withhold or end ACC. Any other request may be relayed
// only while the stalk itself, on a checked frame from the VDM, made that same request this recently. openpilot
// can then delay a request by no more than this and can never make one up.
#define RIVIAN_STALK_REQUEST_MAX 4U
#define RIVIAN_STALK_REQUEST_MAX_AGE 200000U  // us

static uint8_t rivian_stalk_request(const CANPacket_t *msg) {
  return msg->data[7] & 0x7U;
}

// A request the stalk made too long ago is forgotten for good, not just found too old when asked about: the
// timer is 32 bits of microseconds and comes around again after a little over an hour.
static void rivian_expire_stalk_request(uint8_t request) {
  const uint32_t age = safety_get_ts_elapsed(safety_ts, safety.rivian_stalk_request_ts[request]);
  if (age > RIVIAN_STALK_REQUEST_MAX_AGE) {
    safety.rivian_stalk_request_seen[request] = false;
  }
}

// On every checked frame received and before every relayed request is judged
static void rivian_expire_stalk_requests(void) {
  rivian_expire_stalk_request(2U);
  rivian_expire_stalk_request(3U);
  rivian_expire_stalk_request(4U);
}

// Apply after the native MADS transition, before any TX can use a new grant.
// A brake release can resume a paused session only while the host still owns it.
static void rivian_check_brake_grant(void) {
  if (rivian_angle_harness()) {
    if (safety.m_mads_state.disengage_lateral_on_brake && safety.brake_pressed) {
      mads_exit_controls(MADS_DISENGAGE_REASON_BRAKE);
      safety.m_mads_state.controls_requested_lateral = false;
    }
    if (safety.m_mads_state.pause_lateral_on_brake && (safety.m_mads_state.braking.transition == MADS_EDGE_FALLING) &&
        !safety.heartbeat_engaged_mads) {
      mads_exit_controls(MADS_DISENGAGE_REASON_HEARTBEAT_ENGAGED_MISMATCH);
      safety.m_mads_state.controls_requested_lateral = false;
    }
  }
}

static void rivian_forget_requests(void) {
  safety.rivian_stalk_request_seen[2] = false;
  safety.rivian_stalk_request_seen[3] = false;
  safety.rivian_stalk_request_seen[4] = false;
  safety.rivian_stalk_down_armed = false;
  safety.rivian_stalk_neutral = false;
  safety.rivian_stalk_up_pending = false;
  safety.rivian_stalk_wait_acc = false;
  safety.rivian_stalk_wait_speed = false;
  mads_exit_controls(MADS_DISENGAGE_REASON_LAG);
  safety.m_mads_state.controls_requested_lateral = false;
}

static bool rivian_relayed_stalk_request_allowed(uint8_t request) {
  bool allowed = request <= 1U;
  if (!allowed && (request <= RIVIAN_STALK_REQUEST_MAX)) {
    rivian_expire_stalk_requests();
    allowed = safety.rivian_stalk_request_seen[request];
  }
  return allowed;
}

static bool rivian_get_quality_flag_valid(const CANPacket_t *msg) {
  bool valid = false;
  if (msg->addr == 0x208U) {
    valid = ((msg->data[3] >> 3) & 0x3U) == 0x1U;  // ESP_Vehicle_Speed_Q
  }
  if (msg->addr == 0x150U) {
    valid = (msg->data[1] >> 6) == 0x1U;  // VDM_VehicleSpeedQ
  }
  if (msg->addr == 0x38FU) {
    valid = ((msg->data[2] >> 5) & 0x3U) == 0x1U;  // iBESP2_BrakePedalApplied_Q
  }
  return valid;
}

static bool rivian_staged_lateral_request(uint8_t request, uint8_t counter, bool admissible) {
  const bool fresh = (safety_get_ts_elapsed(safety_ts, safety.rivian_stalk_last_ts) <= RIVIAN_STALK_FRAME_GAP_US) &&
                     (counter == ((safety.rivian_stalk_counter + 1U) % 15U));
  const bool from_neutral = fresh && safety.rivian_stalk_neutral;
  const bool down_armed = from_neutral || (fresh && safety.rivian_stalk_down_armed);

  if (request == 2U) {
    safety.rivian_stalk_wait_up = true;
    safety.rivian_stalk_wait_acc = false;
    safety.rivian_stalk_wait_speed = false;
    mads_exit_controls(MADS_DISENGAGE_REASON_STEERING_DISENGAGE);
  } else if (from_neutral && (safety_get_ts_elapsed(safety_ts, safety.rivian_stalk_neutral_ts) >= RIVIAN_STALK_UP_REARM_US)) {
    safety.rivian_stalk_wait_up = false;
  } else if ((request == 0U) && !from_neutral) {
    safety.rivian_stalk_neutral_ts = safety_ts;
  } else {
  }

  const bool eligible = admissible && !safety.rivian_stalk_suppressed && !safety.brake_pressed;
  const bool up_lat = (request == 1U) && from_neutral && !safety.rivian_stalk_wait_up;
  const bool down_lat = (request == 4U) && down_armed;
  // The host confirms a light click on release to distinguish it from a full up pull.
  // Refresh provisional permission on that release if the MADS heartbeat let it expire.
  const bool up_release = (request == 0U) && fresh && safety.rivian_stalk_up_pending && !safety.controls_allowed_lateral &&
                          (safety_get_ts_elapsed(safety_ts, safety.rivian_stalk_up_press_ts) < RIVIAN_STALK_UP_CLICK_US);
  if ((request != 1U) || !fresh || !eligible) {
    safety.rivian_stalk_up_pending = false;
  } else if (up_lat) {
    safety.rivian_stalk_up_pending = true;
    safety.rivian_stalk_up_press_ts = safety_ts;
  } else {
  }
  const bool stopped_acc = !admissible && safety.rivian_in_drive && safety.cruise_engaged_prev && !safety.brake_pressed;
  if (down_lat && stopped_acc) {
    safety.rivian_stalk_wait_speed = true;
  }
  if (down_lat && eligible && !safety.cruise_engaged_prev) {
    safety.rivian_stalk_wait_acc = true;
    safety.rivian_stalk_down_press_ts = safety_ts;
  }
  // At an ACC hold the physical click arms MADS without giving motor permission. Once
  // the host acknowledges the paused session, grant only after the measured speed is safe.
  const bool resume_lat = safety.rivian_stalk_wait_speed && admissible && safety.heartbeat_engaged_mads;
  if (resume_lat) {
    safety.rivian_stalk_wait_speed = false;
  }
  safety.rivian_stalk_down_armed = (request == 3U) && down_armed && (eligible || stopped_acc);
  safety.rivian_stalk_neutral = (request == 0U) && (counter != 15U) && safety.rivian_in_drive;
  safety.rivian_stalk_counter = counter;
  safety.rivian_stalk_last_ts = safety_ts;
  return resume_lat || (eligible && (up_lat || up_release || down_lat));
}

static void rivian_rx_hook(const CANPacket_t *msg) {
  rivian_expire_stalk_requests();
  if (safety.rivian_stalk_wait_acc &&
      (safety_get_ts_elapsed(safety_ts, safety.rivian_stalk_down_press_ts) > RIVIAN_STALK_ACM_ENGAGE_US)) {
    safety.rivian_stalk_wait_acc = false;
  }

  // Vehicle speed
  if (msg_matches(msg, 0x208U, 0U)) {
    float speed = (float)GET_BYTES_BE(msg, 6, 2) * 0.01f;
    safety.vehicle_moving = speed > 0.0f;
    UPDATE_VEHICLE_SPEED(speed * KPH_TO_MS);
  }

  // Gas pressed and second speed source for variable torque limit
  if (msg_matches(msg, 0x150U, 0U)) {
    safety.gas_pressed = (msg->data[3] | (msg->data[4] & 0xC0U)) != 0U;

    // VDM_Prndl_Status is Drive and VDM_Prndl_Request is none or Drive
    const uint8_t prndl_status = msg->data[2] & 0xFU;
    const uint8_t prndl_request = msg->data[2] >> 4U;
    safety.rivian_in_drive = (prndl_status == 4U) && ((prndl_request == 0U) || (prndl_request == 4U));
    if (!safety.rivian_in_drive) {
      safety.rivian_stalk_wait_acc = false;
      safety.rivian_stalk_wait_speed = false;
    }

    // Disable controls if speeds from VDM and ESP ECUs are too far apart.
    float vdm_speed = (float)GET_BYTES_BE(msg, 5, 2) * 0.01f * KPH_TO_MS;
    speed_mismatch_check(vdm_speed);
  }

  // Driver torque
  if (msg_matches(msg, 0x380U, 0U)) {
    int torque_driver_new = from_offset(GET_BYTES_BE(msg, 2, 2) >> 4, 2050);
    update_sample(&safety.torque_driver, torque_driver_new);
  }

  // Measured steering angle, only used with the angle harness
  if (rivian_angle_harness() && msg_matches(msg, 0x390U, 0U)) {
    // EPAS_InternalSas, in the 0.1 deg units of the angle request
    int angle_meas_new = ((msg->data[5] << 6) | (msg->data[6] >> 2)) - 8192U;
    update_sample(&safety.angle_meas, angle_meas_new);
  }

  // Brake pressed
  if (msg_matches(msg, 0x38fU, 0U)) {
    const bool brake_pressed = GET_BIT(msg, 23U);
    safety.brake_pressed = brake_pressed;
    if (brake_pressed) {
      safety.rivian_stalk_wait_acc = false;
      safety.rivian_stalk_wait_speed = false;
    }
  }

  // Cruise state
  if (msg_matches(msg, 0x100U, 2U)) {
    const uint8_t feature_status = msg->data[2] >> 5U;
    const bool cruise_engaged = feature_status == 1U;
    pcm_cruise_check(cruise_engaged);
    if (rivian_staged_stalk()) {
      if (cruise_engaged && safety.rivian_stalk_wait_acc) {
        // Refresh a genuine DOWN_2 grant if the ACM responded after the pre-engagement heartbeat expired it.
        if (safety.vehicle_speed.min < RIVIAN_STALK_MIN_SPEED) {
          safety.rivian_stalk_wait_speed = true;
        } else if (!safety.controls_allowed_lateral) {
          safety.mads_button_press = MADS_BUTTON_PRESSED;
        } else {
          // An existing grant needs no refresh.
        }
        safety.rivian_stalk_wait_acc = false;
      }
      if (!cruise_engaged) {
        safety.rivian_stalk_wait_speed = false;
      }
    }
  }

  // The physical stalk, checked for both steering modes
  if (msg_matches(msg, 0x162U, 0U)) {
    const uint8_t request = rivian_stalk_request(msg);
    safety.rivian_stalk_request_seen[request] = true;
    safety.rivian_stalk_request_ts[request] = safety_ts;

    const bool admissible = safety.rivian_in_drive && (safety.vehicle_speed.min >= RIVIAN_STALK_MIN_SPEED);
    if (request == 0U) {
      safety.rivian_stalk_suppressed = false;
    } else if (!admissible) {
      safety.rivian_stalk_suppressed = true;
    } else {
      // a request, unless this movement of the stalk already counted as a gear selection
    }

    // MADS: one detent up while ACC is off asks for steering without ACC. With ACC on the same movement
    // cancels ACC and is no request.
    const bool stalk_up = (request == 1U) && !safety.rivian_stalk_suppressed;
    bool request_lat = rivian_angle_harness() && stalk_up && !safety.rivian_stalk_up_prev &&
                       !safety.cruise_engaged_prev && !(safety.brake_pressed && safety.m_mads_state.disengage_lateral_on_brake);
    if (rivian_staged_stalk()) {
      request_lat = rivian_staged_lateral_request(request, rivian_get_counter(msg), admissible);
    }
    safety.mads_button_press = request_lat ? MADS_BUTTON_PRESSED : MADS_BUTTON_NOT_PRESSED;
    safety.rivian_stalk_up_prev = stalk_up;
  }
}

static bool rivian_tx_hook(const CANPacket_t *msg) {
  // Rivian utilizes more torque at low speed to maintain the same lateral accel
  const TorqueSteeringLimits RIVIAN_STEERING_LIMITS = {
    .max_torque = 350,
    .dynamic_max_torque = true,
    .max_torque_lookup = {
      {9.f, 17.f, 17.f},
      {350.0f, 250.0f, 250.0f},
    },
    .max_rate_up = 3,
    .max_rate_down = 5,
    .max_rt_delta = 125,
    .driver_torque_multiplier = 2,
    .driver_torque_allowance = 100,
    .type = TorqueDriverLimited,
  };

  const AngleSteeringLimits RIVIAN_ANGLE_STEERING_LIMITS = {
    .max_angle = 5000,  // 500 deg
    .angle_deg_to_can = 10,
    .frequency = 100U,
  };

  // the platform's 3.08 m wheelbase for every truck: the panda never sees a VIN
  const AngleSteeringParams RIVIAN_ANGLE_STEERING_PARAMS = {
    .slip_factor = -0.0005445721739802007,
    .steer_ratio = 15.2,
    .wheelbase = 3.08,
  };

  const LongitudinalLimits RIVIAN_LONG_LIMITS = {
    .max_accel = 200,
    .min_accel = -350,
    .inactive_accel = 0,
  };

  bool tx = true;
  // In staged mode ACC permission alone must never authorize lateral actuation.
  const bool lateral_blocked = rivian_staged_stalk() && !safety.controls_allowed_lateral;

  // Angle steering control, only in the TX list with the angle harness
  if (msg_matches(msg, 0x110U, 0U)) {
    int desired_angle = ((msg->data[2] << 7) | (msg->data[3] >> 1)) - 16384U;
    bool eac_enabled = ((msg->data[1] >> 4) & 0x3U) != 0U;

    // The vehicle model's jerk limit allows an ever larger step as speed falls, and the check shared with other
    // cars counts frames over a quarter of a second, not the time between them. So the movement of the request
    // is paid for in time that has really passed (RIVIAN_ANGLE_UNIT_US). A timer that came around makes the
    // time passed look shorter, never longer.
    const uint32_t elapsed = safety_get_ts_elapsed(safety_ts, safety.rivian_angle_ts_last);
    safety.rivian_angle_ts_last = safety_ts;
    uint32_t credit = safety.rivian_angle_credit + rivian_min_u32(elapsed, RIVIAN_ANGLE_CREDIT_MAX_US);
    credit = rivian_min_u32(credit, RIVIAN_ANGLE_CREDIT_MAX_US);

    const int delta = (desired_angle > safety.desired_angle_last) ? (desired_angle - safety.desired_angle_last) :
                                                                    (safety.desired_angle_last - desired_angle);
    const uint32_t moved = eac_enabled ? (uint32_t)delta : 0U;
    const uint32_t cost = moved * RIVIAN_ANGLE_UNIT_US;
    const bool rate_ceiling_violation = (moved > RIVIAN_MAX_ANGLE_DELTA) || (cost > credit);

    if (steer_angle_cmd_checks_vm(desired_angle, eac_enabled, RIVIAN_ANGLE_STEERING_LIMITS, RIVIAN_ANGLE_STEERING_PARAMS)) {
      tx = false;
    }
    if (eac_enabled && lateral_blocked) {
      tx = false;
    }

    if (rate_ceiling_violation) {
      // as for any other violation: the next request is measured from where the wheel is
      safety.desired_angle_last = safety_clamp_int(safety.angle_meas.values[0], -RIVIAN_ANGLE_STEERING_LIMITS.max_angle,
                                                   RIVIAN_ANGLE_STEERING_LIMITS.max_angle);
      tx = false;
    }

    // the vehicle model limits are far above the EPAS's own range at low speed, cap the request there as well
    if (eac_enabled && safety_max_limit_check(desired_angle, RIVIAN_ANGLE_STEERING_LIMITS.max_angle, -RIVIAN_ANGLE_STEERING_LIMITS.max_angle)) {
      tx = false;
    }

    // only a request that was accepted has moved anything
    safety.rivian_angle_credit = tx ? (credit - cost) : credit;
  }

  // ACM status sent in place of the stock ACM's, only in the TX list with the angle harness.
  // 0 = off and 1 = ACC mirror the stock ACM. 2 = HWP is what lets the EPAS accept the angle request.
  if (msg_matches(msg, 0x100U, 0U)) {
    const uint8_t feature_status = msg->data[2] >> 5U;
    if ((feature_status > 2U) || ((feature_status == 2U) && (lateral_blocked || !(safety.controls_allowed || safety.controls_allowed_lateral)))) {
      tx = false;
    }
  }

  // Steering control
  if (msg_matches(msg, 0x120U, 0U)) {
    int desired_torque = from_offset(GET_BYTES_BE(msg, 2, 2) >> 5U, 1024);
    bool steer_req = GET_BIT(msg, 28U);

    if (lateral_blocked && ((desired_torque != 0) || steer_req)) {
      tx = false;
    } else if (!rivian_torque_release_allowed(desired_torque, steer_req)) {
      if (steer_torque_cmd_checks(desired_torque, steer_req, RIVIAN_STEERING_LIMITS)) {
        tx = false;
      } else if (steer_req) {
        safety.valid_steer_req_count = safety_min_int(safety.valid_steer_req_count + 1, RIVIAN_MIN_FRAMES_BETWEEN_RELEASES);
        safety.invalid_steer_req_count = 0;
      } else {
        // idle or ramped to zero: nothing to hold
      }
    } else {
      // Preserve the torque memory during an authorized release.
    }
  }

  // Both stock and angle paths relay the physical stalk to the ACM.
  if (msg_matches(msg, 0x162U, 2U)) {
    if (!rivian_relayed_stalk_request_allowed(rivian_stalk_request(msg))) {
      tx = false;
    }
  }

  // Longitudinal control
  if (msg_matches(msg, 0x160U, 0U)) {
    int raw_accel = from_offset(GET_BYTES_BE(msg, 2, 2) >> 5U, 1024);
    if (longitudinal_accel_checks(raw_accel, RIVIAN_LONG_LIMITS)) {
      tx = false;
    }
  }

  return tx;
}

static safety_config rivian_init(uint16_t param) {
  // SCCM_WheelTouch: for hiding hold wheel alert
  // VDM_AdasSts: for canceling stock ACC
  // 0x120 = ACM_lkaHbaCmd, 0x321 = SCCM_WheelTouch, 0x162 = VDM_AdasSts
  static const CanMsg RIVIAN_TX_MSGS[] = {
    {0x120, 0, 8, .check_relay = true},
    {0x321, 2, 7, .check_relay = true},
    {0x162, 2, 8, .check_relay = true},
  };
#ifdef ALLOW_DEBUG
  // 0x160 = ACM_longitudinalRequest
  static const CanMsg RIVIAN_LONG_TX_MSGS[] = {
    {0x120, 0, 8, .check_relay = true},
    {0x321, 2, 7, .check_relay = true},
    {0x160, 0, 5, .check_relay = true},
  };
#endif

  // RivPilot, angle harness: 0x100 = ACM_Status and 0x110 = ACM_SteeringControl replace the stock ACM's.
  // VDM_AdasSts stays relayed by openpilot under openpilot longitudinal too, so an ACC request can be withheld
  // from the ACM while openpilot would refuse to engage.
  static const CanMsg RIVIAN_ANGLE_TX_MSGS[] = {
    {0x100, 0, 8, .check_relay = true},
    {0x110, 0, 8, .check_relay = true},
    {0x120, 0, 8, .check_relay = true},
    {0x321, 2, 7, .check_relay = true},
    {0x162, 2, 8, .check_relay = true},
  };
#ifdef ALLOW_DEBUG
  static const CanMsg RIVIAN_ANGLE_LONG_TX_MSGS[] = {
    {0x100, 0, 8, .check_relay = true},
    {0x110, 0, 8, .check_relay = true},
    {0x120, 0, 8, .check_relay = true},
    {0x321, 2, 7, .check_relay = true},
    {0x160, 0, 5, .check_relay = true},
    {0x162, 2, 8, .check_relay = true},
  };
#endif

  static const RxCheck rivian_rx_checks[] = {
    {.msg = {{0x208, 0, 8, 50U, .max_counter = 14U}, { 0 }, { 0 }}},   // ESP_Status (speed)
    {.msg = {{0x150, 0, 7, 50U, .max_counter = 14U}, { 0 }, { 0 }}},   // VDM_PropStatus (gas pedal & 2nd speed)
    {.msg = {{0x38f, 0, 6, 50U, .max_counter = 14U}, { 0 }, { 0 }}},   // iBESP2 (brakes)
    {.msg = {{0x380, 0, 5, 100U, .max_counter = 14U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  // EPAS_SystemStatus (driver torque)
    {.msg = {{0x100, 2, 8, 100U, .max_counter = 14U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  // ACM_Status (cruise state)
    {.msg = {{0x162, 0, 8, 100U, .max_counter = 14U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  // VDM_AdasSts (stalk)
  };

  static const RxCheck rivian_angle_rx_checks[] = {
    {.msg = {{0x208, 0, 8, 50U, .max_counter = 14U}, { 0 }, { 0 }}},   // ESP_Status (speed)
    {.msg = {{0x150, 0, 7, 50U, .max_counter = 14U}, { 0 }, { 0 }}},   // VDM_PropStatus (gas pedal & 2nd speed)
    {.msg = {{0x38f, 0, 6, 50U, .max_counter = 14U}, { 0 }, { 0 }}},   // iBESP2 (brakes)
    {.msg = {{0x380, 0, 5, 100U, .max_counter = 14U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  // EPAS_SystemStatus (driver torque)
    {.msg = {{0x390, 0, 7, 100U, .max_counter = 14U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  // EPAS_AdasStatus (measured angle)
    {.msg = {{0x100, 2, 8, 100U, .max_counter = 14U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  // ACM_Status (cruise state)
    {.msg = {{0x162, 0, 8, 100U, .max_counter = 14U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  // VDM_AdasSts (stalk)
  };

  safety_config ret = BUILD_SAFETY_CFG(rivian_rx_checks, RIVIAN_TX_MSGS);

  const uint16_t FLAG_RIVIAN_ANGLE_CONTROL = 4U;
  const bool angle_harness = GET_FLAG(param, FLAG_RIVIAN_ANGLE_CONTROL);
  if (safety.m_mads_state.disengage_lateral_on_brake) {
    safety.m_mads_state.pause_lateral_on_brake = false;
  }

  if (angle_harness) {
    ret = BUILD_SAFETY_CFG(rivian_angle_rx_checks, RIVIAN_ANGLE_TX_MSGS);
  }

  #ifdef ALLOW_DEBUG
    const uint16_t FLAG_RIVIAN_LONG_CONTROL = 1U;
    if (GET_FLAG(param, FLAG_RIVIAN_LONG_CONTROL)) {
      if (angle_harness) {
        ret = BUILD_SAFETY_CFG(rivian_angle_rx_checks, RIVIAN_ANGLE_LONG_TX_MSGS);
      } else {
        ret = BUILD_SAFETY_CFG(rivian_rx_checks, RIVIAN_LONG_TX_MSGS);
      }
    }
  #endif

  // Never downgrade an unsupported request to a different TX allowlist.
  if (((param & ~5U) != 0U) || (safety_setup.current_safety_param_sp != 0U)
#ifndef ALLOW_DEBUG
      || GET_FLAG(param, 1U)
#endif
     ) {
    ret.tx_msgs_len = 0;
  }
  return ret;
}

static const safety_hooks rivian_hooks = {
  .init = rivian_init,
  .rx = rivian_rx_hook,
  .tx = rivian_tx_hook,
  .get_counter = rivian_get_counter,
  .get_checksum = rivian_get_checksum,
  .compute_checksum = rivian_compute_checksum,
  .get_quality_flag_valid = rivian_get_quality_flag_valid,
};

#endif  // SAFETY_MODES_RIVIAN_H
