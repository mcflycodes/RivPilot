"""Regressions from the twenty-fourth review of the offline JetLink bench. `--hold` (seconds) and
`--synthetic-latency-ms` were floats of two units, held against each other after a multiplication each: the same time
written both ways could be two times. Each is now read from its digits into whole microseconds, an exact half going to
the even one, and a time no clock can count is refused by the parser. And a result path was held to the length a
name may have for its last name only: a directory still to be made, under another still to be made, was found too
long after the run. Every name to be made is now held to it before anything is asked of anyone.

Everything here is offline: this tool's stand-in in the test's own process on a clock that moves only when
something sleeps, and paths under a temporary directory."""
import argparse
import decimal
import os
import tempfile
from pathlib import Path
from typing import Any
from unittest import mock

from tools.rivpilot.jetlink_bench import cli, private, runner
from tools.rivpilot.tests.test_jetlink_bench import Case, FakeClock
from tools.rivpilot.tests.test_jetlink_bench_review3 import quiet_main


def half_even(halves: int) -> int:
  """The whole number nearest `halves` halves, an exact half going to the even one: worked out on integers."""
  whole, odd = divmod(halves, 2)
  return whole + (odd and whole % 2)


def bench(*argv: str) -> tuple[Any, str, int]:
  """A stand-in run through the real command on a made-up clock: the exit code, what was said, and how many
  backends were made."""
  clock, real, real_run, made = FakeClock(), cli.SyntheticBackend, runner.run, []

  def backend(latency_ms: Any) -> Any:
    made.append(1)
    return real(latency_ms, sleep=clock.sleep)

  def run(*args: Any, **kwargs: Any) -> Any:
    return real_run(*args, clock=clock, sleep=clock.sleep, **kwargs)
  with mock.patch.object(cli, 'SyntheticBackend', backend), mock.patch.object(runner, 'run', run):
    try:
      code, said = quiet_main('bench', '--backend', 'synthetic', '--rate', '0', '--n', '4', '--warmup', '1', *argv)
    except SystemExit as e:
      code, said = e.code, ''
  if isinstance(code, str):   # the command stopped with its reason
    code, said = 2, code
  return code, said, len(made)


class TestATimeIsItsDigitsInWholeMicroseconds(Case):
  def test_the_tie_this_came_from(self):
    self.assertNotEqual(round(0.0010075 * 1e6), round(1.0075 * 1e3))   # what the two floats made of one time
    self.assertEqual((cli.micros('0.0010075', 6, '--hold').us, cli.micros('1.0075', 3, '--synthetic-latency-ms').us), (1008, 1008))

  def test_every_half_microsecond_in_both_units_and_every_way_of_writing_it(self):
    for halves in (*range(4200), *range(99990, 100012), *range(399990, 400012), 2 * 10**9 + 1, 2 * 10**12 + 3):
      us, expected = decimal.Decimal(halves) / 2, half_even(halves)
      texts = {6: (f"{us.scaleb(-6):f}", f"{us.scaleb(-6):e}", f"{us:f}e-6", f"  {us.scaleb(-6):f}0 "),
               3: (f"{us.scaleb(-3):f}", f"{us.scaleb(-3):E}", f"{us:f}e-3", f"+{us.scaleb(-3):f}")}
      for exponent, written in texts.items():
        for text in written:
          value = cli.micros(text, exponent, '--x')
          self.assertEqual(value.us, expected, (halves, exponent, text))
          self.assertEqual(round(float(value) * 10**exponent), expected, (halves, exponent, text))   # and the float the loop is handed is that count

  def test_either_side_of_a_half(self):
    for whole in (0, 1, 2, 7, 1007, 1008, 199999, 200000):
      for part, up in (('4999999999999999999', False), ('5000000000000000001', True), ('49', False), ('51', True)):
        for exponent in (6, 3):
          text = f"{decimal.Decimal(f'{whole}.{part}').scaleb(-exponent):f}"   # more digits than a float holds: read as written
          self.assertEqual(cli.micros(text, exponent, '--x').us, whole + up, text)

  def test_what_is_no_time_is_refused_by_name(self):
    for text, why in (('1e308', 'more time than can be counted'), ('1e300', 'more time than can be counted'), ('1e999999', 'more time than can be counted'),
                      (str(cli.MAX_US + 1) + 'e-{}', 'more time than can be counted'), ('1e99999999999999999999', 'not a number'), ('nan',
                          'not a finite number'),
                      ('inf', 'not a finite number'), ('-inf', 'not a finite number'), ('abc', 'not a number'), ('', 'not a number'), ('0x10', 'not a number'),
                      ('-1', 'out of range'), ('-0.0000001', 'out of range'), ('-1e-300', 'out of range'), ('-1e-999999', 'out of range')):
      for exponent in (6, 3):
        with self.assertRaises(ValueError) as caught:
          cli.micros(text.format(exponent), exponent, '--x')
        self.assert_in(why, str(caught.exception))
    self.assertEqual(cli.MAX_US, (2**63 - 1) // 1000)
    self.assertEqual(cli.micros('1e9', 6, '--x').us, 10**15)   # thirty years and more is a time
    self.assertEqual(cli.micros('0', 3, '--x').us, 0)
    self.assertEqual((cli.micros('0.0004', 3, '--x').us, cli.micros('1e-999999', 3, '--x').us), (0, 0))
    for text in ('0', '0.0000005', '4e-7', '1e-320'):   # a wait has to be one: half a microsecond goes to none
      with self.assertRaises(ValueError) as caught:
        cli.micros(text, 6, '--hold', least=1)
      self.assert_in('it must be at least 1', str(caught.exception))
    self.assertEqual(cli.micros('0.0000015', 6, '--hold', least=1).us, 2)

  def test_a_value_built_by_hand_is_read_the_same(self):
    self.assertEqual(cli._micros_of(0.0010075, 6, '--hold', least=1).us, 1008)
    self.assertEqual(cli._micros_of(1.0075, 3, '--synthetic-latency-ms').us, 1008)
    self.assertEqual(cli._micros_of(30.0, 3, '--synthetic-latency-ms').us, 30000)
    kept = cli.micros('0.2', 6, '--hold')
    self.assertIs(cli._micros_of(kept, 6, '--hold'), kept)
    for value in (1e300, float('nan'), -1.0, 0.0):
      with self.assertRaises(SystemExit):
        cli._micros_of(value, 6, '--hold', least=1)

  def test_the_parser_refuses_before_anything_is_made(self):
    for argv, why in ((('--synthetic-latency-ms', '1e308'), 'more time than can be counted'), (('--hold', '1e300'), 'more time than can be counted'),
                      (('--hold', '1e308'), 'more time than can be counted'), (('--hold', '0.0000005'), 'it must be at least 1'),
                      (('--hold', '1e-320'), 'it must be at least 1'), (('--synthetic-latency-ms', '-0.001'), 'a time is not negative')):
      code, said, made = bench(*argv)
      self.assertEqual((code, made), (2, 0), (argv, said))
      self.assert_in(why, said)
    self.assertIsInstance(cli._time(6, '--hold')('0.2'), cli.Micros)
    with self.assertRaises(argparse.ArgumentTypeError):
      cli._time(6, '--hold')('1e308')

  def test_the_command_holds_one_against_the_other_as_counts(self):
    # the wait in seconds, the answer in milliseconds, and whether the answer is back in the wait
    for hold, latency, back in (('0.0010075', '1.0075', True), ('0.0010075', '1.0085', True), ('0.0010075', '1.00851', False),
                                ('0.0010065', '1.0065', True), ('0.0010065', '1.0075', False), ('0.0010085', '1.0075', True),
                                ('0.0000015', '0.0025', True), ('0.0000015', '0.0026', False), ('1007.5e-6', '10075e-4', True),
                                ('0.00112', '1.12', True), ('0.00112', '1.121', False), ('0.2', '200', True), ('0.2', '200.0005', True),
                                ('0.2', '200.00051', False)):
      code, said, made = bench('--hold', hold, '--synthetic-latency-ms', latency)
      self.assertEqual((code, made), (0 if back else 1, 1), (hold, latency, said))
      self.assertIs('got no reply' in said, not back, (hold, latency))


class TestEveryNameToBeMadeFits(Case):
  def setUp(self):
    self._dir = tempfile.TemporaryDirectory()
    self.addCleanup(self._dir.cleanup)
    self.d = Path(self._dir.name).resolve()
    self.limit = os.pathconf(self.d, 'PC_NAME_MAX')
    self.spare = self.limit - len(os.fsencode(private.partial_path(self.d / 'x').name)) + 1   # the longest file name whose partial fits

  def cases(self) -> list[tuple[str, Path, str | None]]:
    """A path, and what stops it being written (None: nothing does). é is two bytes."""
    d, limit, spare = self.d, self.limit, self.spare
    self.assertEqual(limit % 2, 1)
    wide, wide_over = 'é' * (limit // 2) + 'n', 'é' * (limit // 2 + 1)
    self.assertEqual((len(os.fsencode(wide)), len(os.fsencode(wide_over)), len(wide_over) < limit), (limit, limit + 1, True))
    directory, name = 'a directory to be made for it has a name of', 'it is written first as .NAME.PID.partial'
    return [
      ('a missing parent, then a directory of the limit', d / 'a' / ('n' * limit) / 'r.json', None),
      ('a missing parent, then a directory one byte over', d / 'b' / ('n' * (limit + 1)) / 'r.json', directory),
      ('a directory one byte over under what exists', d / ('n' * (limit + 1)) / 'r.json', 'File name too long'),
      ('two missing parents, then one byte over', d / 'c' / 'c' / ('n' * (limit + 1)) / 'r.json', directory),
      ('one byte over, then more to make', d / 'e' / ('n' * (limit + 1)) / 'f' / 'g' / 'r.json', directory),
      ('the limit three times over', d / ('n' * limit) / ('m' * limit) / ('k' * limit) / 'r.json', None),
      ('the limit twice, then one byte over', d / ('n' * limit) / ('m' * limit) / ('k' * (limit + 1)) / 'r.json', directory),
      ('two-byte letters to the limit', d / 'h' / wide / 'r.json', None),
      ('two-byte letters one byte over, in fewer letters than the limit', d / 'i' / wide_over / 'r.json', directory),
      ('a missing parent, then a file name of 256 bytes', d / 'j' / ('n' * (limit + 1)), name),
      ('a missing parent, then a file name whose partial is one byte over', d / 'k' / ('n' * (spare + 1)), name),
      ('a missing parent, then a file name whose partial is the limit', d / 'l' / ('n' * spare), None),
      ('the same in two-byte letters, one byte over', d / 'm' / ('é' * (spare // 2 + 1)), name),
      ('a long directory and a long file name, each fitting', d / 'o' / ('n' * limit) / ('n' * spare), None),
      ('a long directory that fits and a file name that does not', d / 'p' / ('n' * limit) / ('n' * (spare + 1)), name),
    ]

  def test_asked_of_the_check_itself(self):
    for what, path, why in self.cases():
      try:
        blocked = private.unwritable(path)
      except OSError as e:   # a name too long under what exists cannot even be asked about, and that is said
        blocked = str(e)
      if why is None:
        self.assertIsNone(blocked, what)
      else:
        self.assert_in(why, str(blocked))
    self.assertEqual(list(self.d.iterdir()), [])   # asking makes nothing

  def test_the_command_refuses_before_any_backend_and_makes_nothing(self):
    for flag in ('--out', '--save-outputs'):
      for what, path, why in self.cases():
        if why is None:
          continue
        code, said, made = bench(flag, str(path))
        self.assertEqual((code, made), (2, 0), (flag, what))
        self.assert_in(why, said)
        self.assertEqual(list(self.d.iterdir()), [], (flag, what))

  def test_what_fits_is_written(self):
    for index, (what, path, why) in enumerate(self.cases()):
      if why is not None:
        continue
      flag = ('--out', '--save-outputs')[index % 2]
      code, said, made = bench(flag, str(path))
      self.assertEqual((code, made, path.is_file()), (0, 1, True), (flag, what, said[-300:]))


if __name__ == '__main__':
  import unittest
  unittest.main()
