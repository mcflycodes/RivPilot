"""RivPilot: the replay harness gives every output of a step one log time. What the model process said about a
command names the command by its log time, so the harness has to carry that over, and must not make a statement
cover a command that controlsd would not have taken it for on the messages as they were published.

Nothing here publishes anything: the messages are built and handed over directly."""
import ast
import inspect
import json
import random
import subprocess
import sys
import textwrap
import unittest
from unittest import mock

import openpilot.cereal.messaging as messaging
from openpilot.selfdrive.test.process_replay import process_replay
from openpilot.selfdrive.test.process_replay.process_replay import ProcessContainer, StepRefused, StepTimes
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import CommandProofs, LaneCorrection, stamp_command

# What a statement says of its command. BLENDFUL is what the model process of a build that had Blendful said of a
# command that held some of it: no process of this build says it, and a log of such a build, replayed, still does
NONE, BLENDFUL, UNKNOWN = "none", "blendful", "unknown"


def command(log_time, frame=7, curvature=0.001):
  msg = messaging.new_message('modelV2')
  msg.logMonoTime = log_time
  msg.modelV2.frameId = frame
  msg.modelV2.timestampEof = frame * 50_000_000
  msg.modelV2.action.desiredCurvature = curvature
  return msg.as_reader()


def statement(about, log_time=None, names=None, says=NONE, valid=True):
  """What a model process says about that message: logged just before it and naming it, unless told otherwise."""
  sp = messaging.new_message('modelDataV2SP')
  sp.valid = valid
  sp.logMonoTime = max(about.logMonoTime - 1, 0) if log_time is None else log_time
  stamp_command(sp.modelDataV2SP, about.modelV2, about.logMonoTime if names is None else names, named=says != UNKNOWN)
  if says == BLENDFUL:
    sp.modelDataV2SP.command.laneCorrection = LaneCorrection.blendful
  return sp.as_reader()


class Controls:
  """controlsd's side: it takes in statements, and asks about the command it holds, which is the newest it read.
  `forgets_nothing` is one that keeps every statement it ever read instead of the last few: what the statements
  read so far say, with nothing lost to how many are kept."""
  def __init__(self, forgets_nothing=False):
    with mock.patch.object(lane_correction, "PROOFS_KEPT", 10**9 if forgets_nothing else lane_correction.PROOFS_KEPT):
      self.proofs = CommandProofs()
    self.holds, self.answers = None, []

  def ask(self):
    """One control frame. Before any command was read there is nothing to add to."""
    self.answers.append(self.holds is not None and self.proofs.says_none(self.holds.modelV2, self.holds.logMonoTime))

  def step(self, msgs, commands_first=False, lost=()):
    """The outputs of one step, read in one of the orders controlsd can read them in. `lost` are statements it never
    reads: it takes the newest one waiting each control frame."""
    statements = [m for i, m in enumerate(msgs) if m.which() == 'modelDataV2SP' and i not in lost]
    commands = [m for m in msgs if m.which() == 'modelV2']
    if commands_first:
      for m in commands:
        self.holds = m
        self.ask()
    for m in statements:
      self.proofs.add(m)
    self.ask()
    if not commands_first:
      for m in commands:
        self.holds = m
        self.ask()
    return self


def accepted(*steps):
  """What controlsd answers, ask by ask, for those steps as published."""
  controls = Controls()
  for msgs in steps:
    controls.step(msgs)
  return controls.answers


def accepted_retimed(*steps, start=5_000_000_000, every=50_000_000, times=None):
  """The same after the harness gave each step one log time."""
  controls, step_times = Controls(), StepTimes()
  for i, msgs in enumerate(steps):
    controls.step(step_times.retime(msgs, times[i] if times else start + i * every))
  return controls.answers


def outputs_before_any_input(start_time, msgs):
  """What a replayed process's container makes of outputs drained in a step that began at `start_time`."""
  container = ProcessContainer.__new__(ProcessContainer)
  container.rc, container.sockets, container.step_times = mock.Mock(), [messaging.SubSocket()], StepTimes()
  container.cfg = mock.Mock(processing_time=0.004)
  with mock.patch.object(process_replay.messaging, "drain_sock", return_value=list(msgs)):
    return container.get_output_msgs(start_time)


def refusals() -> dict:
  """Every way the harness has to stop a replay, each run once and judged with no assert statement, so that it can
  be asked of an interpreter that compiles assertions out (python -O). For each: whether the harness refused, and,
  if it did not, whether a replayed controlsd then let through a command it did not let through as published."""
  def run(steps, times, lost=None):
    controls, original, step_times = Controls(), Controls(), StepTimes()
    lost = lost or [set() for _ in steps]
    error = None
    try:
      for step, at, unread in zip(steps, times, lost, strict=True):
        original.step(step, lost=unread)
        controls.step(step_times.retime(step, at), lost=unread)
    except Exception as e:
      error = type(e).__name__
    more = error is None and any(now and not was for was, now in zip(original.answers, controls.answers, strict=True))
    return {"refused": error == "StepRefused", "error": error, "accepted_what_was_rejected_as_published": more}

  a, b = command(100), command(150)  # the same contents
  a7, b8 = command(100, frame=7), command(150, frame=8)
  old = command(1_000, frame=1)
  newer = [command(1_000 + 100 * i, frame=1 + i) for i in (1, 2, 3)]
  one_time = 5_000_000_000
  cases = {
    "a second command with the log time and contents of one a statement names": run([[statement(a), a], [b]], [200, 200]),
    "a statement that names one command and describes another, at that command's log time":
      run([[statement(a7), a7], [statement(b8, log_time=99, names=100), b8]], [200, 200], [{0}, set()]),
    "a statement logged after its command, at that command's log time": run([[statement(a), a], [statement(a, log_time=101)]], [200, 200]),
    "a statement about a command after one about a later message lost its name":
      run([[statement(old), old]] + [[statement(n)] for n in newer] + [[statement(old)]], [one_time] * 5, [{0}, set(), set(), set(), set()]),
    "a statement that would contradict one still kept, after one about a later message lost its name":
      run([[statement(old), old], [statement(command(1_100, frame=2))], [statement(old, says=BLENDFUL)]], [one_time] * 3, [set(), {0}, set()]),
  }
  for name, start_time in (("outputs in a step that no input gave a log time", -1), ("outputs in a step at log time zero", 0)):
    error = None
    try:
      outputs_before_any_input(start_time, [statement(a), a])
    except Exception as e:
      error = type(e).__name__
    cases[name] = {"refused": error == "StepRefused", "error": error, "accepted_what_was_rejected_as_published": False}
  return {"optimize": sys.flags.optimize, "debug": __debug__, "cases": cases}


class TestRefusalsAreNotAssertions(unittest.TestCase):
  """The harness's refusals are what keeps a replayed controlsd from adding lane centering to a command the
  statements as published did not clear. An assert statement is compiled out by python -O, so none of them is one."""

  def test_every_refusal_is_raised_here(self):
    report = refusals()
    assert len(report["cases"]) == 7
    for name, case in report["cases"].items():
      with self.subTest(name):
        assert case == {"refused": True, "error": "StepRefused", "accepted_what_was_rejected_as_published": False}

  def test_every_refusal_is_raised_with_assertions_compiled_out(self):
    code = "import json; from openpilot.selfdrive.test.process_replay import test_step_times; print(json.dumps(test_step_times.refusals()))"
    out = subprocess.run([sys.executable, "-O", "-c", code], capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-3000:]
    report = json.loads(out.stdout.strip().splitlines()[-1])
    assert report["optimize"] == 1 and report["debug"] is False, "assertions were not compiled out in the child"
    assert len(report["cases"]) == 7
    for name, case in report["cases"].items():
      with self.subTest(name):
        assert case == {"refused": True, "error": "StepRefused", "accepted_what_was_rejected_as_published": False}, case

  def test_no_assert_statement_is_left_where_the_harness_refuses(self):
    def statements(of, kind):
      return [node for node in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(of)))) if isinstance(node, kind)]

    assert statements(StepTimes, ast.Assert) == [], "an assert in StepTimes, which python -O would compile out"
    assert [node.exc.func.id for node in statements(StepTimes, ast.Raise)] == ["StepRefused"] * 4
    # the one left in the container is about its having been started, and decides nothing about a log time
    assert [ast.unparse(node) for node in statements(ProcessContainer.get_output_msgs, ast.Assert)] == ["assert self.rc and self.sockets"]
    assert [node.exc.func.id for node in statements(ProcessContainer.get_output_msgs, ast.Raise)] == ["StepRefused"]

  def test_outputs_get_a_log_time_only_from_an_input(self):
    a = command(100)
    for start_time in (-1, 0, -5_000_000_000):
      with self.assertRaisesRegex(StepRefused, "start_time must be positive"):
        outputs_before_any_input(start_time, [statement(a), a])
      assert outputs_before_any_input(start_time, []) == [], "no outputs: nothing to give a log time to"
    out = outputs_before_any_input(1_000_000_000, [statement(a), a])
    assert [m.logMonoTime for m in out] == [1_004_000_000] * 2 and out[0].modelDataV2SP.command.logMonoTime == 1_004_000_000

  def test_a_refusal_is_not_an_assertion_error(self):
    assert not issubclass(StepRefused, AssertionError) and issubclass(StepRefused, Exception)


class TestStepTimes(unittest.TestCase):
  def test_a_step_keeps_the_statement_naming_its_command(self):
    c = command(100)
    other = messaging.new_message('drivingModelData').as_reader()
    for says in (NONE, BLENDFUL, UNKNOWN):
      out = StepTimes().retime([statement(c, says=says), c, other], 7_000_000_000)
      assert [m.which() for m in out] == ['modelDataV2SP', 'modelV2', 'drivingModelData']
      assert all(m.logMonoTime == 7_000_000_000 for m in out)
      assert out[0].modelDataV2SP.command.logMonoTime == 7_000_000_000
      assert out[0].modelDataV2SP.command.laneCorrection == says and out[0].valid
      assert accepted(out) == [False, says == NONE] == accepted([statement(c, says=says), c])
    assert accepted_retimed([statement(c, valid=False), c]) == [False, False], "what the statement's event says of itself is left alone"

  def test_a_statement_logged_after_its_command_stays_late(self):
    # statement at 101 about the command at 100: both get one log time, and it must not stop being late by that
    c = command(100)
    for log_time in (101, 100 + 10**9, 0):
      with self.subTest(log_time=log_time):
        step = [statement(c, log_time=log_time), c]
        assert accepted(step) == [False, False]
        out = StepTimes().retime(step, 200)
        assert out[0].modelDataV2SP.command.logMonoTime == 0, "it names nothing afterwards"
        assert accepted(out) == [False, False] == accepted_retimed(step)
    # and beside one that was in time: on the messages as published the command is unknown, and it stays so
    step = [statement(c), statement(c, log_time=101), c]
    assert accepted(step) == [False, False] == accepted_retimed(step)
    assert accepted([statement(c, log_time=100), c]) == [False, True] == accepted_retimed([statement(c, log_time=100), c]), "at the same time is in time"

  def test_zero_log_times_name_nothing(self):
    zero = command(0)
    for step in ([statement(zero, log_time=5, names=0), zero],  # a command with no log time, a statement naming none
                 [statement(zero, log_time=0, names=0), zero],
                 [statement(command(100), names=0), command(100)],  # an older build's statement: it names no message
                 [statement(command(100), log_time=0), command(100)]):  # a statement with no log time of its own
      with self.subTest(step=[(m.which(), m.logMonoTime) for m in step]):
        assert accepted(step) == [False, False]
        out = StepTimes().retime(step, 200)
        assert out[0].modelDataV2SP.command.logMonoTime == 0
        assert accepted(out) == [False, False]
    # the harness itself never gives a log time of zero: it refuses a step with outputs before any input was seen

  def test_two_commands_in_one_step_are_never_told_apart_by_a_statement(self):
    a, b = command(100), command(150)  # the same frame id, timestamp and curvature, published twice
    for step, as_published in (([statement(a), a, b], [False, True, False]),  # nothing said about the second
                               ([statement(a), a, statement(b, says=BLENDFUL), b], [False, True, False]),
                               ([statement(a), statement(b), a, b], [False, True, True]),
                               ([statement(a), a, command(150, frame=8)], [False, True, False])):
      with self.subTest(step=[(m.which(), m.logMonoTime) for m in step]):
        assert accepted(step) == as_published
        out = StepTimes().retime(step, 200)
        assert all(m.modelDataV2SP.command.logMonoTime == 0 for m in out if m.which() == 'modelDataV2SP')
        assert accepted(out) == [False, False, False], "one log time for two commands: no statement says which it meant"
    # two events with the very same log time: one message, as far as anything can tell, and still not kept
    step = [statement(a), a, command(100)]
    assert accepted_retimed(step) == [False, False, False]

  def test_two_statements_about_one_command(self):
    c = command(100)
    for second, agree in ((statement(c), True), (statement(c, says=BLENDFUL), False), (statement(c, says=UNKNOWN), False),
                          (statement(command(100, frame=8), names=100), False), (statement(c, valid=False), False)):
      step = [statement(c), second, c]
      assert accepted(step) == [False, agree] == accepted_retimed(step)

  def test_a_command_that_reuses_a_log_time_or_goes_back_is_not_named(self):
    a = command(100)
    # an older log time: its statement names nothing afterwards, and the command is not covered
    older = command(90, frame=8)
    steps = ([statement(a), a], [statement(older), older])
    assert accepted(*steps) == [False, True, True, False] == accepted_retimed(*steps)
    # the same log time with other contents: as published its statement disagrees with the first one's, about the
    # one message that log time names, and makes it unknown. It does the same afterwards, and covers neither
    again = command(100, frame=8)
    steps = ([statement(a), a], [statement(again), again])
    assert accepted(*steps) == [False, True, False, False] == accepted_retimed(*steps)
    # and with nothing said of its own it is simply not covered
    steps = ([statement(a), a], [again])
    assert accepted_retimed(*steps) == [False, True, True, False]

  def test_a_statement_seen_before_its_command_is_not_taken_up_later(self):
    # a first statement about a command arrives a step early and is dropped. A second one, with the command, must
    # not stand alone for it: the two may have disagreed
    c = command(100)
    for early in (BLENDFUL, NONE):
      steps = ([statement(c, says=early)], [statement(c), c])
      assert accepted(*steps) == [False, False, early == NONE]
      assert accepted_retimed(*steps) == [False, False, False]

  def test_steps_given_one_log_time(self):
    a, b = command(100), command(150)  # the same contents
    first = [statement(a), a]
    # a second command with the same contents in the same log time is the first one, as far as controlsd can tell,
    # and the statement is already out: the replay stops
    for second in ([b], [statement(b, says=BLENDFUL), b], [statement(b), b]):
      with self.assertRaisesRegex(StepRefused, "log time and contents"):
        accepted_retimed(first, second, times=[200, 200])
    # with other contents it is simply not covered
    other = command(150, frame=8)
    assert accepted_retimed(first, [statement(other), other], times=[200, 200]) == [False, True, True, False]
    # and in a later log time the same contents are another message
    assert accepted_retimed(first, [b], times=[200, 201]) == [False, True, True, False]
    assert accepted_retimed(first, [statement(b), b], times=[200, 201]) == [False, True, True, True]
    assert accepted_retimed(first, [statement(b, says=BLENDFUL), b], times=[200, 201]) == [False, True, True, False]

  def test_a_statement_that_names_one_command_and_describes_another(self):
    # Two steps given one log time. The first holds command A, frame 7, and a statement that names A's log time
    # but describes frame 8, as clean. The second holds command B, frame 8, and nothing said about it. As published
    # the statement covers neither: it names A and is not about A's contents, and B has another log time. Given one
    # log time, B would have the log time it names and the contents it describes.
    a, b = command(100, frame=7), command(150, frame=8)
    misdescribed = statement(b, log_time=99, names=100)
    assert (misdescribed.modelDataV2SP.command.logMonoTime, misdescribed.modelDataV2SP.command.frameId) == (100, 8)
    for second in ([b], [b, command(160, frame=8)]):
      for times in ([200, 200], [200, 201]):
        with self.subTest(second=len(second), times=times):
          steps = ([misdescribed, a], second)
          assert not any(accepted(*steps))
          assert not any(accepted_retimed(*steps, times=times)), "a statement that was about no command covers one afterwards"
    out = StepTimes().retime([misdescribed, a], 200)
    assert out[0].modelDataV2SP.command.logMonoTime == 0, "it names nothing afterwards"
    # any part of the contents: the frame id, the frame timestamp, the curvature
    for other in (command(100, frame=8), command(100, curvature=0.002)):
      assert StepTimes().retime([statement(other), command(100)], 200)[0].modelDataV2SP.command.logMonoTime == 0
    wrong_timestamp = statement(a).as_builder()
    wrong_timestamp.modelDataV2SP.command.timestampEof += 1
    assert StepTimes().retime([wrong_timestamp.as_reader(), a], 200)[0].modelDataV2SP.command.logMonoTime == 0
    # beside a statement that does describe A: as published the two disagree and A is unknown. Neither is kept
    steps = ([statement(a), misdescribed, a], [b])
    assert not any(accepted(*steps)) and not any(accepted_retimed(*steps, times=[200, 200]))
    assert all(m.modelDataV2SP.command.logMonoTime == 0 for m in StepTimes().retime(steps[0], 200)[:2])

  def test_a_misdescribing_statement_that_arrives_in_the_step_after(self):
    # A is named by a good statement, which controlsd happens never to read. In the next step comes a statement
    # that names A, in time, and describes frame 8 as clean, with command B, frame 8, and nothing said about B.
    a, b = command(100, frame=7), command(150, frame=8)
    misdescribed = statement(b, log_time=99, names=100)
    first, second = [statement(a), a], [misdescribed, b]
    as_published = Controls().step(first, lost={0}).step(second)
    assert not any(as_published.answers)
    # in a later log time it stays about A's log time and is late there: nothing is covered by it
    step_times, controls = StepTimes(), Controls()
    controls.step(step_times.retime(first, 200), lost={0})
    out = step_times.retime(second, 201)
    assert (out[0].modelDataV2SP.command.logMonoTime, out[0].logMonoTime) == (200, 201)
    assert not any(controls.step(out).answers)
    # in the same log time nothing would mark it, and B is right there: the replay stops
    step_times = StepTimes()
    step_times.retime(first, 200)
    with self.assertRaisesRegex(StepRefused, "describes other contents"):
      step_times.retime(second, 200)
    with self.assertRaisesRegex(StepRefused, "describes other contents"):
      accepted_retimed(first, [misdescribed], times=[200, 200])

  def test_statements_that_describe_their_own_commands_are_carried_over(self):
    # the same shapes with nothing wrong in them: each command is covered by its own statement and by no other
    a, b = command(100, frame=7), command(150, frame=8)
    assert accepted_retimed([statement(a), a], [statement(b), b], times=[200, 201]) == [False, True, True, True]
    assert accepted([statement(a), a], [statement(b), b]) == [False, True, True, True]
    out = StepTimes().retime([statement(a), a], 200)
    assert (out[0].modelDataV2SP.command.logMonoTime, out[0].modelDataV2SP.command.frameId, out[1].modelV2.frameId) == (200, 7, 7)
    # given one log time, A keeps its statement and B, with nothing said about it, is not covered
    assert accepted_retimed([statement(a), a], [b], times=[200, 200]) == [False, True, True, False]
    # a second, identical statement about A in the next step, in time, in the same log time: A as before
    assert accepted_retimed([statement(a), a], [statement(a)], times=[200, 200]) == [False, True, True]
    # and one that says Blendful is still Blendful
    assert accepted_retimed([statement(a, says=BLENDFUL), a], [statement(b), b], times=[200, 201]) == [False, False, False, True]

  def test_a_statement_that_arrives_a_step_after_its_command(self):
    a = command(100)
    first = [statement(a), a]
    # on the messages as published it makes the command unknown: it was logged after it, or it disagrees
    for late in (statement(a, log_time=101), statement(a, log_time=101, says=BLENDFUL), statement(a, says=BLENDFUL)):
      assert accepted(first, [late]) == [False, True, False]
      assert accepted_retimed(first, [late]) == [False, True, False]
      step_times = StepTimes()
      step_times.retime(first, 200)
      out = step_times.retime([late], 300)
      assert out[0].modelDataV2SP.command.logMonoTime == 200 and out[0].logMonoTime == 300, "still about that command, and late"
    # in the same log time as its command it could not be kept late
    with self.assertRaisesRegex(StepRefused, "logged after"):
      accepted_retimed(first, [statement(a, log_time=101)], times=[200, 200])
    # one that was in time is judged as published: the same again changes nothing, another makes it unknown
    assert accepted_retimed(first, [statement(a)], times=[200, 200]) == [False, True, True] == accepted(first, [statement(a)])
    assert accepted_retimed(first, [statement(a, says=BLENDFUL)], times=[200, 200]) == [False, True, False]
    # and long after, it is about nothing that is still followed
    steps = [first] + [[statement(command(100 + 10 * i, frame=7 + i)), command(100 + 10 * i, frame=7 + i)] for i in range(1, 8)]
    step_times = StepTimes()
    for i, step in enumerate(steps):
      step_times.retime(step, 200 + i)
    assert step_times.retime([statement(a, log_time=101)], 300)[0].modelDataV2SP.command.logMonoTime == 0

  def test_statements_that_come_to_name_nothing_still_push_out_older_ones(self):
    # controlsd keeps the last two statements it read. As published, the statement about A and then two about
    # commands it never reads leave nothing kept about A, and A, still the command it holds, is corrected no more.
    # After the harness the two name nothing. They take a place each all the same: what was kept about A is not
    # kept longer in a replay than it was on the road
    assert lane_correction.PROOFS_KEPT == 2
    a = command(100)
    for same_contents in (False, True):
      with self.subTest(same_contents=same_contents):
        b, c = command(160, frame=8), command(220, frame=8 if same_contents else 9)
        steps = ([statement(a), a], [statement(b)], [statement(c)], [])
        assert accepted(*steps) == [False, True, True, False, False]
        assert accepted_retimed(*steps) == [False, True, True, False, False]
        out = StepTimes()
        out.retime(steps[0], 5_000_000_000)
        assert [m.modelDataV2SP.command.logMonoTime for step in steps[1:3] for m in out.retime(step, 5_050_000_000)] == [0, 0]
    # one such statement leaves the one about A kept, in a replay as on the road
    steps = ([statement(a), a], [statement(command(160, frame=8))], [])
    assert accepted(*steps) == [False, True, True, True] == accepted_retimed(*steps)

  # --- review follow-up: a command the statements contradict each other about stays unknown, whatever is between them

  def test_two_statements_that_differ_about_the_command_with_others_between_them(self):
    # One step: a statement that A holds Blendful, two about B, which is no command of the step, one that calls A
    # clean, and A. As published the two about A differ, so A is unknown. Given one log time, the two about B name
    # nothing and take a place each among the two statements controlsd keeps, the first about A is pushed out, and
    # the one that calls A clean must not be left standing alone
    assert lane_correction.PROOFS_KEPT == 2
    a = command(100)
    for b_at in (90, 160):
      for between in ("the same statement twice", "two about one message", "two about two messages", "one", "three"):
        b = command(b_at, frame=8)
        others = {"the same statement twice": [statement(b)] * 2, "two about one message": [statement(b), statement(b)],
                  "two about two messages": [statement(b), statement(command(b_at + 5, frame=9))], "one": [statement(b)],
                  "three": [statement(command(b_at + i, frame=8 + i)) for i in range(3)]}[between]
        for first, last in ((BLENDFUL, NONE), (NONE, BLENDFUL), (UNKNOWN, NONE), (NONE, UNKNOWN), (BLENDFUL, BLENDFUL)):
          for commands_first in (False, True):
            with self.subTest(b_at=b_at, between=between, first=first, last=last, commands_first=commands_first):
              step = [statement(a, says=first), *others, statement(a, says=last), a]
              published = Controls().step(step, commands_first).answers
              assert not any(published), "as published, A is never let through"
              step_times = StepTimes()
              out = step_times.retime(step, 5_000_000_000)
              assert not any(Controls().step(out, commands_first).answers), "the harness let a rejected command through"
              assert not any(Controls(forgets_nothing=True).step(out, commands_first).answers)
              if first != last:
                assert [m.modelDataV2SP.command.logMonoTime for m in out[:-1]] == [0] * (len(step) - 1), "none of them names A afterwards"
                # nor does a later one about A: nothing said about it is carried over
                later = step_times.retime([statement(a)], 5_050_000_000)
                assert later[0].modelDataV2SP.command.logMonoTime == 0
    # the valid mark of a statement's own event is part of what it says: one marked invalid beside one that is not
    step = [statement(a, valid=False), statement(command(90, frame=8)), statement(command(90, frame=8)), statement(a), a]
    assert accepted(step) == [False, False] == accepted_retimed(step)
    # statements that agree go on naming it, with others between them or not
    for step in ([statement(a), statement(a), a], [statement(a), a], [statement(a, says=BLENDFUL), statement(a, says=BLENDFUL), a]):
      out = StepTimes().retime(step, 5_000_000_000)
      assert [m.modelDataV2SP.command.logMonoTime for m in out[:-1]] == [5_000_000_000] * (len(step) - 1)
      assert accepted(step) == accepted_retimed(step) == [False, step[0].modelDataV2SP.command.laneCorrection == NONE]
    step = [statement(a), statement(command(90, frame=8)), statement(a), a]
    assert accepted(step) == [False, True] == accepted_retimed(step), "one statement between two that agree pushes nothing out"

  def test_a_statement_pushed_out_is_not_forgotten_when_a_later_one_about_its_command_arrives(self):
    # Step by step: A, said to hold Blendful. Two statements about other messages. Then one that calls A clean,
    # in time by its own log time. controlsd keeps two statements, and the first is gone by then
    a, b, c = command(100), command(160, frame=8), command(220, frame=9)
    for first, last in ((BLENDFUL, NONE), (UNKNOWN, NONE), (NONE, BLENDFUL)):
      for times in (None, [200, 200, 200, 200], [200, 200, 201, 201], [200, 201, 201, 201]):
        with self.subTest(first=first, last=last, times=times):
          steps = ([statement(a, says=first), a], [statement(b)], [statement(c)], [statement(a, says=last)])
          published = accepted(*steps)
          assert not any(published[1:]) or first == NONE, published
          assert published[-1] is False, "the command the first statement said holds Blendful, or did not vouch for"
          try:
            replayed = accepted_retimed(*steps, times=times)
          except StepRefused:
            continue  # the replay stopped: nothing was let through
          assert not replayed[-1] and all(was or not now for was, now in zip(published, replayed, strict=True))
    # with every statement kept, as published, the answer is the same: nothing is gained from the two-statement memory
    everything = Controls(forgets_nothing=True)
    for step in ([statement(a, says=BLENDFUL), a], [statement(b)], [statement(c)], [statement(a)]):
      everything.step(step)
    assert not any(everything.answers)

  def test_contradicted_and_crowded_out_statements_never_gain_from_the_harness(self):
    # Steps made to crowd the two statements controlsd keeps: several statements about the step's command that
    # may differ, with statements about messages that are no command of the step among them, the same one more
    # than once, late ones, ones never read, steps given one log time. Ask for ask: nothing is accepted after the
    # harness that was rejected as published, or that the statements as published, none forgotten, did not say
    asks = accepted_after = accepted_before = stopped = differing = crowded = 0
    for seed in range(500):
      rng = random.Random(10_000 + seed)
      original, everything, controls, step_times = Controls(), Controls(forgets_nothing=True), Controls(), StepTimes()
      clock, given, late, history = 1_000, 5_000_000_000, [], []
      for _ in range(30):
        given += rng.choice([0, 1] + [50_000_000] * 8)
        clock += rng.randint(20, 60)
        c = command(clock, frame=rng.choice((7, len(history), len(history))), curvature=rng.choice((0.001, 0.002)))
        says = [rng.choice((NONE, NONE, NONE, BLENDFUL, UNKNOWN)) for _ in range(rng.choice((1, 1, 2, 2, 3)))]
        if rng.random() < 0.6:
          says = says[:1] * len(says)  # they agree, as a model process's do
        differing += len(set(says)) > 1
        about_it = [statement(c, says=said, valid=rng.random() < 0.97) for said in says]
        strays = [statement(command(clock + rng.choice((-15, -10, 5, 10)), frame=rng.choice((8, 9, len(history) + 1))),
                            names=rng.choice((None, None, None, 0)), says=rng.choice((NONE, NONE, BLENDFUL)))
                  for _ in range(rng.choice((0, 0, 1, 1, 2)))]
        if strays and rng.random() < 0.5:
          strays += [rng.choice(strays) for _ in range(rng.choice((1, 1, 2)))]  # the same one again
        crowded += len(strays) >= 2 and len(about_it) >= 2
        if history and rng.random() < 0.1:
          strays.append(statement(rng.choice(history[-3:]), says=rng.choice((NONE, NONE, BLENDFUL))))  # about an earlier command
        statements = late + about_it[:1]
        late = []
        for said in strays + about_it[1:]:
          statements.insert(rng.randint(1, len(statements)) if rng.random() < 0.3 else len(statements), said)
        if rng.random() < 0.1 and len(statements) > 1:
          late.append(statements.pop(rng.randrange(len(statements))))
        step = statements + [c]
        history.append(c)
        commands_first = rng.random() < 0.2
        lost = {i for i in range(len(step)) if rng.random() < 0.04}
        try:
          retimed = step_times.retime(step, given)
        except StepRefused:
          stopped += 1
          break
        before = len(original.answers)
        original.step(step, commands_first, lost)
        everything.step(step, commands_first, lost)
        controls.step(retimed, commands_first, lost)
        assert len(original.answers) == len(controls.answers) == len(everything.answers)
        for was, said, now in zip(original.answers[before:], everything.answers[before:], controls.answers[before:], strict=True):
          assert was or not now, f"seed {seed}: accepted after the harness what controlsd rejected as published"
          assert said or not now, f"seed {seed}: accepted after the harness what the statements as published did not say"
          assert said or not was, f"seed {seed}: accepted as published what the statements, none forgotten, did not say"
      asks += len(controls.answers)
      accepted_after += sum(controls.answers)
      accepted_before += sum(original.answers)
    counts = (asks, accepted_after, accepted_before, stopped, differing, crowded)
    assert asks > 20000 and accepted_after > 2000 and accepted_before >= accepted_after and differing > 1000 and crowded > 500, counts

  # --- review follow-up: a statement that lost its name leaves no mark in controlsd, so nothing about that message
  # --- or an older one is carried over at the command's own log time after it

  def test_a_statement_about_a_command_older_than_one_that_lost_its_name_stops_the_replay(self):
    # Every step is given one log time. controlsd never reads the first statement about A. Then three statements
    # about messages newer than A, in steps of their own with no command: they name no command of a step, so they
    # lose their names. Then a second, clean statement about A. As published the third pushes the first out of the
    # two controlsd keeps and leaves its mark, newer than A, so the statement about A counts as nothing said. With
    # their names lost there is no mark, and at one log time the statement about A is not late either
    a = command(1_000, frame=1)
    newer = [command(1_000 + 100 * i, frame=1 + i) for i in (1, 2, 3)]
    steps = [[statement(a), a]] + [[statement(n)] for n in newer] + [[statement(a)]]
    lost = [{0}, set(), set(), set(), set()]

    def answers(steps, lost, retime):
      controls, step_times = Controls(), StepTimes()
      for step, unread in zip(steps, lost, strict=True):
        controls.step(retime(step_times, step), lost=unread)
      return controls, step_times

    original, _ = answers(steps, lost, lambda step_times, step: step)
    assert not any(original.answers), "as published A is never let through"
    assert original.proofs._forgotten == newer[1].logMonoTime > a.logMonoTime, "the mark that leaves A unknown"
    # at one log time, up to the last step: nothing let through, and the three have lost their names
    before, step_times = answers(steps[:-1], lost[:-1], lambda step_times, step: step_times.retime(step, 5_000_000_000))
    assert not any(before.answers) and step_times._dropped == newer[2].logMonoTime
    # the last step cannot be carried over: the replay stops
    with self.assertRaisesRegex(StepRefused, "after one about it or a later message lost its name"):
      step_times.retime(steps[-1], 5_000_000_000)
    # and it did not matter how many there were, or whether controlsd read them: one is enough to stop it
    for count in (1, 2, 3):
      _, step_times = answers(steps[:1 + count], lost[:1 + count], lambda step_times, step: step_times.retime(step, 5_000_000_000))
      with self.assertRaises(StepRefused):
        step_times.retime(steps[-1], 5_000_000_000)
    # each step with a log time of its own: the second statement about A is late, the command is unknown from there
    # on, and nothing has to stop
    times = iter(range(5_000_000_000, 6_000_000_000, 50_000_000))
    spaced, _ = answers(steps, lost, lambda step_times, step: step_times.retime(step, next(times)))
    assert not any(spaced.answers)
    late = StepTimes()
    late.retime(steps[0], 5_000_000_000)
    late.retime(steps[1], 5_000_000_000)
    kept = late.retime(steps[-1], 5_050_000_000)[0]
    assert kept.modelDataV2SP.command.logMonoTime == 5_000_000_000 < kept.logMonoTime, "kept about A, and late"

  def test_a_statement_that_would_contradict_one_still_kept_is_not_made_to_name_nothing(self):
    # The other way to get it wrong. A clean statement about A is read. One about a newer message is published and
    # never read by controlsd, and loses its name. Then a statement that A holds Blendful: as published it
    # contradicts the one kept, and A is unknown. With its name taken away it would contradict nothing, and A would
    # stand. So that is not what happens to it: the replay stops
    a = command(1_000, frame=1)
    steps = [[statement(a), a], [statement(command(1_100, frame=2))], [statement(a, says=BLENDFUL)]]
    lost = [set(), {0}, set()]
    original = Controls()
    for step, unread in zip(steps, lost, strict=True):
      original.step(step, lost=unread)
    assert original.answers == [False, True, True, False], "let through, until the second statement about it"
    controls, step_times = Controls(), StepTimes()
    for step, unread in zip(steps[:2], lost[:2], strict=True):
      controls.step(step_times.retime(step, 5_000_000_000), lost=unread)
    assert controls.answers == [False, True, True]
    with self.assertRaisesRegex(StepRefused, "after one about it or a later message lost its name"):
      step_times.retime(steps[2], 5_000_000_000)
    # in a step of a later log time it is late, which leaves A unknown as it was as published
    controls.step(step_times.retime(steps[2], 5_050_000_000))
    assert controls.answers == original.answers

  def test_a_second_statement_about_a_command_is_still_carried_over_at_one_log_time(self):
    # the valid case beside it: nothing lost its name in between, so the statement that arrives a step later, with
    # the first never read, is the one that lets the command through, as published and after
    a = command(1_000, frame=1)
    for between in ([], [[statement(command(900, frame=0))]]):  # nothing, or one about a message older than A
      with self.subTest(between=len(between)):
        steps = [[statement(a), a]] + between + [[statement(a)]]
        lost = [{0}] + [set()] * (len(steps) - 1)
        original, controls, step_times = Controls(), Controls(), StepTimes()
        for step, unread in zip(steps, lost, strict=True):
          original.step(step, lost=unread)
          controls.step(step_times.retime(step, 5_000_000_000), lost=unread)
        assert original.answers == controls.answers and original.answers[-1] is True and not any(original.answers[:-1])
        assert controls.holds is not None and controls.holds.logMonoTime == 5_000_000_000

  def test_steps_with_no_command_never_let_the_harness_accept_more(self):
    # Steps with a command and steps with none, many of them given one log time: statements about messages that are
    # no command of any step, newer and older than the commands, statements about earlier commands again, and
    # statements controlsd never reads. Ask for ask, nothing is accepted after the harness that was rejected as
    # published
    asks = accepted_after = accepted_before = stopped = alone = again = 0
    for seed in range(600):
      rng = random.Random(50_000 + seed)
      original, controls, step_times = Controls(), Controls(), StepTimes()
      clock, given, history = 1_000, 5_000_000_000, []
      for _ in range(40):
        given += rng.choice([0, 0, 0, 50_000_000])
        clock += rng.randint(20, 60)
        step = []
        if history and rng.random() < 0.15:
          again += 1
          step.append(statement(rng.choice(history[-3:]), says=rng.choice((NONE, NONE, NONE, BLENDFUL))))  # about an earlier command
        for _ in range(rng.choice((0, 0, 0, 0, 1, 2, 3))):  # about messages that are no command of any step
          step.append(statement(command(clock + rng.choice((-45, -15, 5, 10, 15)), frame=rng.choice((8, 9, len(history) + 1))),
                                says=rng.choice((NONE, NONE, BLENDFUL))))
        if rng.random() < 0.5:
          c = command(clock, frame=len(history))
          step = step[:1] + [statement(c, says=rng.choice((NONE, NONE, NONE, BLENDFUL, UNKNOWN)))] + step[1:] + [c]
          history.append(c)
        else:
          alone += 1
        lost = {i for i in range(len(step)) if rng.random() < 0.3}
        try:
          retimed = step_times.retime(step, given)
        except StepRefused:
          stopped += 1
          break
        before = len(original.answers)
        original.step(step, lost=lost)
        controls.step(retimed, lost=lost)
        assert len(original.answers) == len(controls.answers)
        for was, now in zip(original.answers[before:], controls.answers[before:], strict=True):
          assert was or not now, f"seed {seed}: accepted after the harness what controlsd rejected as published"
      asks += len(controls.answers)
      accepted_after += sum(controls.answers)
      accepted_before += sum(original.answers)
    counts = (asks, accepted_after, accepted_before, stopped, alone, again)
    assert asks > 5000 and accepted_after > 500 and accepted_before >= accepted_after and alone > 2000 and again > 500 and stopped > 50, counts

  def test_a_step_with_no_command_names_nothing(self):
    c = command(100)
    out = StepTimes().retime([statement(c)], 200)
    assert out[0].modelDataV2SP.command.logMonoTime == 0 and out[0].logMonoTime == 200
    assert StepTimes().retime([], 200) == []
    assert [m.logMonoTime for m in StepTimes().retime([messaging.new_message('drivingModelData').as_reader()], 200)] == [200]

  def test_every_frame_of_a_long_run_is_carried_over(self):
    # A model process as it publishes, frame after frame: every command is named by its own statement before and
    # after, the ones a build running Blendful said held it are still said to, and nothing is said for a frame that
    # said nothing
    for blendful_from in (None, 0, 700):
      step_times, controls, original = StepTimes(), Controls(), Controls()
      expected = []
      for frame in range(2000):
        c = command(1_000_000_000 + frame * 50_000_000, frame=frame, curvature=0.0001 * (frame % 50))
        says = UNKNOWN if frame % 97 == 96 else BLENDFUL if blendful_from is not None and frame >= blendful_from else NONE
        step = [statement(c, says=says), c]
        original.step(step)
        controls.step(step_times.retime(step, 9_000_000_000 + frame * 50_000_000))
        expected += [frame > 0 and says == NONE and (frame - 1) % 97 != 96 and (blendful_from is None or frame - 1 < blendful_from),
                     says == NONE]
      # the first answer of each pair is for the command before, asked again once this frame's statement was read
      assert controls.answers == original.answers
      assert controls.answers[1::2] == expected[1::2]
      assert sum(controls.answers[1::2]) == (0 if blendful_from == 0 else len([f for f in range(blendful_from or 2000) if f % 97 != 96]))

  def test_giving_steps_one_log_time_never_accepts_what_was_rejected_as_published(self):
    # Anything a model process could send, and worse: late, early, doubled, disagreeing and misnamed statements,
    # commands that repeat contents or log times, zero log times, several commands in a step, steps given the same
    # log time, statements controlsd never reads, either reading order. Ask for ask, controlsd may only accept
    # after the harness what it accepted on the messages as published, keeping the last two statements on both
    # sides as controlsd does. And what it accepted must also be what the statements read so far said of that
    # command as published, with none forgotten: a replay gains nothing from what the two-statement memory drops.
    asks = accepted_after = accepted_before = stopped = 0
    for seed in range(600):
      rng = random.Random(seed)
      original, everything, controls, step_times = Controls(), Controls(forgets_nothing=True), Controls(), StepTimes()
      clock, given, late = 1_000, 5_000_000_000, []
      history = []  # commands so far
      for _ in range(40):
        given += rng.choice([0, 0, 1] + [50_000_000] * 9)
        statements, commands = late, []
        late = []
        for _ in range(rng.choice((1, 1, 1, 1, 1, 0, 2))):
          clock += rng.randint(1, 60)
          log_time = rng.choice([clock] * 12 + [0, history[-1].logMonoTime if history else clock, clock - rng.randint(1, 200)])
          c = command(max(log_time, 0), frame=rng.choice((7, 8, len(history), len(history), len(history))), curvature=rng.choice((0.001, 0.001, 0.002)))
          for _ in range(rng.choice((1, 1, 1, 1, 0, 2))):
            about = c
            if rng.random() < 0.15:  # it describes other contents than its command's: often those of the next command
              about = command(c.logMonoTime, frame=rng.choice((7, 8, len(history) + 1, len(history) + 1)), curvature=rng.choice((0.001, 0.002)))
            names = rng.choice([None] * 12 + [0, clock + 5, history[-1].logMonoTime if history else 0])
            said = statement(about, log_time=rng.choice([max(c.logMonoTime - 1, 0)] * 10 + [c.logMonoTime, c.logMonoTime + 1, 0]), names=names,
                             says=rng.choice((NONE, NONE, NONE, NONE, BLENDFUL, UNKNOWN)), valid=rng.random() < 0.95)
            (late if rng.random() < 0.08 else statements).append(said)
          if history and rng.random() < 0.05:  # one more about an earlier command
            statements.append(statement(rng.choice(history[-3:]), log_time=rng.choice((None, clock)), says=rng.choice((NONE, BLENDFUL))))
          commands.append(c)
          history.append(c)
        step = statements + commands
        if rng.random() < 0.1:
          rng.shuffle(step)
        commands_first = rng.random() < 0.2
        lost = {i for i in range(len(step)) if rng.random() < 0.05}
        try:
          retimed = step_times.retime(step, given)
        except StepRefused:
          stopped += 1
          break
        before, after = len(original.answers), len(controls.answers)
        original.step(step, commands_first, lost)
        everything.step(step, commands_first, lost)
        controls.step(retimed, commands_first, lost)
        assert before == after and len(original.answers) == len(controls.answers) == len(everything.answers)
        for was, said, now in zip(original.answers[before:], everything.answers[before:], controls.answers[after:], strict=True):
          assert was or not now, f"seed {seed}: accepted after the harness what controlsd rejected as published"
          assert said or not now, f"seed {seed}: accepted after the harness what the statements as published did not say"
        assert all(m.logMonoTime == given for m in retimed)
      asks += len(controls.answers)
      accepted_after += sum(controls.answers)
      accepted_before += sum(original.answers)
    # the comparison is not an empty one: plenty is accepted on both sides, and some replays were stopped
    counts = (asks, accepted_after, accepted_before, stopped)
    assert asks > 30000 and accepted_after > 3000 and accepted_before >= accepted_after and 20 < stopped < 300, counts
