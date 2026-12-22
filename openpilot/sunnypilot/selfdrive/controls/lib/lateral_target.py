"""
What controlsd applies to the selected lateral command before the curvature limits: lane centering.
One function, so a replay or a test computes the target controlsd would steer to with the same code.

Ported from AdventurePilot (Geomglot), without its off-track compensation step. See ATTRIBUTION.md.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""


def shaped_target(command: float, lane_centering, model_v2, CS, lat_active: bool, model_valid: bool) -> float:
  return lane_centering.update(command, model_v2, CS.vEgo, bool(CS.leftBlinker or CS.rightBlinker), lat_active,
                               model_valid, CS.steeringPressed)
