"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from opendbc.car.rivian.harness_carstate import HarnessCarState
from opendbc.car.rivian.values import RivianFlags
from opendbc.sunnypilot.car.rivian.values import RivianFlagsSP


class CarStateExt:
  def __init__(self, CP, CP_SP):
    detected = CP.flags & RivianFlags.ANGLE_HARNESS or CP_SP.flags & RivianFlagsSP.LONGITUDINAL_HARNESS_UPGRADE
    self.harness = HarnessCarState(CP, CP_SP) if detected else None

  get_parser = staticmethod(HarnessCarState.get_can_parsers)
