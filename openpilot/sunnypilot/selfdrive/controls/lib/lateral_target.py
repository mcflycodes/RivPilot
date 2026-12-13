"""
What controlsd applies to the selected lateral command before the curvature limits: lane centering, then
off-track compensation. One function, so the Rivian lane-change guard in selfdrived can compute the target
controlsd would steer to on the first resumed frame with the same code, and the two cannot diverge.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""


def shaped_target(command: float, lane_centering, offtrack, model_v2, CS, lat_active: bool, model_valid: bool) -> float:
  target = lane_centering.update(command, model_v2, CS.vEgo, bool(CS.leftBlinker or CS.rightBlinker), lat_active,
                                 model_valid, CS.steeringPressed)
  return offtrack.update(target, lat_active)
