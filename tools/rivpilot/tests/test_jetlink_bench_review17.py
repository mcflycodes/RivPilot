"""Regressions from the twenty-third review of the offline JetLink bench. The stand-in decided whether its answer
came within the wait by comparing float milliseconds, and a wait in seconds times a thousand is not always the
milliseconds it was typed as: `--hold 0.00112 --synthetic-latency-ms 1.12` left every frame without a reply. It is
decided on whole microseconds, as every threshold of the loop is.

Everything here is offline: this tool's stand-in in the test's own process, on a clock that moves only when
something sleeps."""
import dataclasses
from typing import Any
from unittest import mock

from tools.rivpilot.jetlink_bench import cli, pins, runner, timing
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, SyntheticBackend
from tools.rivpilot.tests.test_jetlink_bench import Case, FakeClock
from tools.rivpilot.tests.test_jetlink_bench_review3 import quiet_main

THRESHOLDS = dataclasses.replace(timing.Thresholds.from_pins(pins.load()), rate_hz=0.0)   # unpaced: no slot is passed over, every frame is sent
# a wait, as the text given to --hold in seconds, and its whole microseconds. For several of these the float seconds
# times a thousand is not the float milliseconds of the same text (0.00112 s is 1.1199999999999999 ms)
HOLDS = (('0.00112', 1120), ('0.00113', 1130), ('0.0011', 1100), ('0.0029', 2900), ('0.0057', 5700), ('0.0401', 40100), ('0.05', 50000), ('0.2', 200000),
         ('0.201', 201000), ('1.001', 1001000))


def answered(hold_s: float, latency_ms: float, n: int = 3) -> list[timing.Frame]:
  """Frames of an unpaced stand-in run, each answer taking `latency_ms`, waited for `hold_s`."""
  clock = FakeClock()
  frames, _outputs = runner.run(SyntheticBackend(lambda i: latency_ms, sleep=clock.sleep), runner.SyntheticSource(SYNTHETIC_LAYOUT, n),
                                THRESHOLDS, n, hold_s=hold_s, clock=clock, sleep=clock.sleep)
  return frames


class TestTheStandInsWaitIsDecidedOnWholeMicroseconds(Case):
  def test_the_float_conversion_this_came_from(self):
    self.assertNotEqual(0.00112 * 1e3, 1.12)   # what the comparison was made on
    self.assertEqual((round(0.00112 * 1e6), timing.whole_us(1.12)), (1120, 1120))

  def test_an_answer_that_takes_the_wait_itself_and_its_neighbors(self):
    for text, us in HOLDS:
      hold = float(text)
      self.assertEqual(round(hold * 1e6), us, text)
      for took_us, back in ((us - 1, True), (us, True), (us + 1, False)):
        for latency in (took_us / 1e3, float(f"{took_us / 1e3:.3f}")):   # worked out, and as it would be typed
          frames = answered(hold, latency)
          self.assertEqual(len(frames), 3)
          for frame in frames:
            self.assertIs(frame.status != timing.MISSING, back, (text, took_us, frame.status))
            if back:
              self.assertEqual((timing.whole_us(frame.latency_ms or 0.0), frame.waited_ms), (took_us, None), (text, took_us))
            else:
              self.assertEqual((frame.latency_ms, timing.whole_us(frame.waited_ms or 0.0)), (None, us), (text, took_us))

  def test_floats_of_one_microsecond_are_one_time(self):
    for text, us in HOLDS:
      for nudge, back in ((-0.0004, True), (0.0004, True), (0.0006, False)):
        frames = answered(float(text), us / 1e3 + nudge)
        self.assertIs(all(f.status != timing.MISSING for f in frames), back, (text, nudge))
        self.assertIs(all(f.status == timing.MISSING for f in frames), not back, (text, nudge))

  def test_a_frame_made_to_go_missing_still_does(self):
    clock = FakeClock()
    frames, _outputs = runner.run(SyntheticBackend(lambda i: 1.0, {1: 'missing'}, sleep=clock.sleep), runner.SyntheticSource(SYNTHETIC_LAYOUT, 3),
                                  THRESHOLDS, 3, hold_s=0.00112, clock=clock, sleep=clock.sleep)
    self.assertEqual([f.status for f in frames], [timing.OK, timing.MISSING, timing.OK])
    self.assertEqual(timing.whole_us(frames[1].waited_ms or 0.0), 1120)


class TestTheCommand(Case):
  def benched(self, hold: str, latency: str) -> tuple[Any, str]:
    clock, real, real_run = FakeClock(), cli.SyntheticBackend, runner.run

    def run(*args: Any, **kwargs: Any) -> Any:
      return real_run(*args, clock=clock, sleep=clock.sleep, **kwargs)
    with mock.patch.object(cli, 'SyntheticBackend', lambda latency_ms: real(latency_ms, sleep=clock.sleep)), mock.patch.object(runner, 'run', run):
      return quiet_main('bench', '--backend', 'synthetic', '--rate', '0', '--n', '5', '--warmup', '1', '--hold', hold, '--synthetic-latency-ms', latency)

  def test_the_arguments_reported_and_their_neighbors(self):
    for hold, latency, back in (('0.00112', '1.12', True), ('0.00112', '1.119', True), ('0.00112', '1.121', False), ('0.00113', '1.13', True),
                                ('0.0029', '2.9', True), ('0.0029', '2.901', False), ('0.2', '200', True), ('0.2', '200.001', False)):
      code, said = self.benched(hold, latency)
      self.assertEqual(code, 0 if back else 1, (hold, latency, said))
      if back:
        self.assertNotIn('got no reply', said, (hold, latency))
      else:
        self.assert_in('5 frames got no reply in the time the bench waited', said)


if __name__ == '__main__':
  import unittest
  unittest.main()
