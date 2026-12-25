"""RivPilot: a parked choice of lane centering that a steering process finds lost, in the controller.

What was being added is taken out on the first frame after the reading that finds the choice no longer whole, and
nothing put back afterwards, the switch, its record or a setting of its own, is steered with again by that process:
only turning lane centering on while parked is a choice. The store is asked, once and without waiting, to hold lane
centering off for every other process. Synthetic model frames only (no drive data), on the stand-in store of
test_lane_centering.py, whose switch, record, hold and seven settings are files read as the real store's are."""
import math
import unittest

from openpilot.common.realtime import DT_CTRL
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import RELEASE_TAU, LaneCenteringController
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import CHOICE_KEY, HOLD_KEY, SELECTION_PATIENCE
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import TUNING, as_stored, put_file, store_busy as _store_busy
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_lane_centering import SETTLED, FakeParams, _model, _update, approx


def _eased_out(model, speed):
  """A controller with the same correction established, and what it adds on each of 300 frames after lane
  centering was stored off and the settings were read again."""
  controller = LaneCenteringController(FakeParams())
  controller.get_params()
  for _ in range(SETTLED):
    _update(controller, model, speed=speed)
  controller.params.values["LaneCenteringEnabled"] = False
  controller.get_params()
  return [_update(controller, model, speed=speed) for _ in range(300)], controller


class TestAChoiceThatIsLost(unittest.TestCase):
  def test_a_switch_that_goes_missing_is_not_an_off_and_putting_it_back_is_not_a_choice(self):
    # review follow-up, from a synthetic run at the reviewed head, 30 m/s and 0.30 m off the middle: with about a third of a m/s^2
    # established, the switch's file deleted, with its record or without, was eased out over 300 frames exactly as
    # an off somebody stored, and the switch put back beside its record was steered with again. A switch that is
    # not there is nobody's off: what was being added is gone on the first frame after the reading that finds it,
    # and neither the switch nor anything else put back selects it again in this process.
    # Two different stretches, measured apart: from the loss to the reading that finds it nothing has changed for
    # the controller, which reads the store at each settings refresh and, while a write is in progress, on the
    # frames after (the store busy stands in for no longer than its patience). From that reading on there is no
    # fade at all
    speed = 30.0
    model = _model(model_y=-0.3, path_std=0.9)
    patience = round(SELECTION_PATIENCE / DT_CTRL)
    eased, _ = _eased_out(model, speed)  # an off somebody stored, from the same established correction
    for record_kept in (True, False):
      for busy in (0, 30, patience + 20):  # frames a write is in progress for, from the refresh that follows the loss
        with self.subTest(record_kept=record_kept, busy_frames=busy):
          clock = [1000.0]  # the cycle's own, moved a frame at a time
          controller = LaneCenteringController(FakeParams(), cycle_time=clock[0])
          params, selection = controller.params, controller._selection
          assert selection is not None
          controller.get_params()

          def frame(controller=controller, clock=clock):
            clock[0] += DT_CTRL
            controller.cycle_time = clock[0]
            return _update(controller, model, speed=speed)

          settled = [frame() for _ in range(SETTLED)][-1]
          assert settled * speed ** 2 > 0.3 and controller.active
          put_file(params, "LaneCenteringEnabled", None)
          if not record_kept:
            put_file(params, CHOICE_KEY, None)
          # until a reading finds it: as before the loss, to the last bit. This stretch is detection, not a fade
          undetected = [frame() for _ in range(50)]
          assert all(out == approx(settled, rel=1e-6) for out in undetected) and controller.enabled and params.puts == []
          if busy:
            with _store_busy(params):
              controller.get_params()  # the refresh, with a write in progress: the settings read last stand in
              outs = [frame() for _ in range(busy)]
            # for as long as a busy store is waited out, whole, and after that not at all: as before this change
            stood = sum(out != 0.0 for out in outs)
            assert stood == min(busy, patience - 1), "the last frame inside a second of the refresh that found it busy"
            assert all(out == approx(settled, rel=1e-6) for out in outs[:stood]) and all(out == 0.0 for out in outs[stood:])
            # a store that is busy is not the choice lost: nothing is asked of the store for it
            assert params.puts == [] and not selection.lost and not controller.asked_to_hold
          else:
            controller.get_params()  # the refresh that finds it
          # detected: on the refresh, or on the first frame the store could be read after it
          after = [frame() for _ in range(300)]
          assert after[0] == 0.0 and controller.correction == 0.0 and not controller.active, "taken out on the first frame"
          assert all(out == 0.0 for out in after), "and no frame after that adds anything: there is no fade"
          assert not controller.enabled and controller.no_fade and selection.lost
          assert params.puts == [(HOLD_KEY, True, False)], "the store is asked to hold it off: once, and not waited for"
          # an off somebody stored is still adding nearly all of it on that frame, and some of it for a long while
          assert eased[0] * speed ** 2 > 0.3 and eased[99] > 0.0 and eased[0] == approx(settled * math.exp(-DT_CTRL / RELEASE_TAU), rel=1e-6)
          # the switch put back, beside its record or with the record put back too, and with nothing holding it off
          for put_back in ("the switch", "the switch and its record"):
            put_file(params, "LaneCenteringEnabled", b"1")
            put_file(params, HOLD_KEY, None)
            if put_back == "the switch and its record":
              put_file(params, CHOICE_KEY, b"1")
            assert lane_correction.centering_selected(params) == (record_kept or put_back != "the switch")
            controller.get_params()
            assert not controller.enabled and all(frame() == 0.0 for _ in range(300)), put_back
          assert params.puts == [(HOLD_KEY, True, False)]

  def test_a_setting_of_its_own_put_back_does_not_turn_it_on_again(self):
    # review finding: one of its seven settings missing or not usable selected nothing, and the record of the
    # parked choice stayed. The setting put back, the next refresh steered with lane centering again, with no
    # parked choice in between. The same for a controller that starts while the setting is not usable
    speed = 30.0
    model = _model(model_y=-0.3, path_std=0.9)
    for key, spoiled in (("LaneCenteringGain", None), ("LaneCenteringGain", b"5.0"), ("LaneCenteringDeadband", b"abc"), ("LaneCenteringSingleLine", b"2")):
      for started_with_it in (True, False):
        with self.subTest(key=key, spoiled=spoiled, started_with_it=started_with_it):
          params = FakeParams()
          back = as_stored(key, TUNING[key][0])  # as it was: FakeParams keeps each of the seven at its declared default
          if started_with_it:
            put_file(params, key, spoiled)
          controller = LaneCenteringController(params)
          controller.get_params()
          assert controller.enabled != started_with_it
          for _ in range(SETTLED):
            _update(controller, model, speed=speed)
          assert controller.active != started_with_it and (started_with_it or controller.correction * speed ** 2 > 0.3)
          put_file(params, key, spoiled)
          controller.get_params()
          assert not controller.enabled and _update(controller, model, speed=speed) == 0.0 and controller.correction == 0.0
          assert params.puts == [(HOLD_KEY, True, False)]
          put_file(params, key, back)
          put_file(params, HOLD_KEY, None)  # even with nothing holding it off
          assert lane_correction.centering_selected(params), "the store reads as the whole parked choice again"
          for _ in range(3):
            controller.get_params()
            assert not controller.enabled and all(_update(controller, model, speed=speed) == 0.0 for _ in range(150))
          assert params.puts == [(HOLD_KEY, True, False)]
