"""RivPilot: what a model process says about the commands it publishes (controls/lib/lane_correction.py).

The main loops need camera frames and a model, so these run the parts that make the command, in the order the loops
run them: the real command code of both runtimes, the real history and the real publishing. No model process of
this build adds anything to the model's own steering. Each says so with every command, and controlsd adds lane
centering to nothing else: not to a command nothing is said about, and not to one a build that had Blendful said
held some of it, as its logs still do. Synthetic commands only, no drive data.
"""
import inspect
import itertools
import math
import time

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.drive_helpers import lateral_timing
from openpilot.selfdrive.modeld.modeld import get_action_from_model as stock_action
from openpilot.sunnypilot.modeld_v2.modeld import ModelState
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import CommandHistory, CommandProofs, publish_command
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import publish_as_a_build_with_blendful

TINYGRAD, STOCK = "tinygrad", "stock"
SPEED = 20.0
# What a build says with its commands. This one names the message and says none. The one before the message was
# named gave the frame, the frame timestamp and the curvature but not the message. One from before any of this says
# nothing. One that had Blendful, running it, named the message and said the command held Blendful.
NAMED, UNNAMED, NOTHING, EARLIER_WITH_BLENDFUL = "named", "unnamed", "nothing", "an earlier build running Blendful"


class Published:
  def __init__(self):
    self.sent = []

  def send(self, service, msg):
    self.sent.append(log.Event.from_bytes(msg.to_bytes()).__enter__())


class ModelProcess:
  """One model process, from its start: what sunnypilot/modeld_v2/modeld.py (tinygrad) or selfdrive/modeld/modeld.py
  (stock) does to the command on each model frame, and how it publishes it. `says` is the build it is of. For one
  that ran Blendful, `added` is the curvature its Blendful put into every command."""
  def __init__(self, runtime=TINYGRAD, brand="rivian", first_frame=1, says=NAMED, added=0.0):
    self.runtime, self.brand, self.says, self.added = runtime, brand, says, added
    self.history = CommandHistory()
    self.prev_action = log.ModelDataV2.Action()
    self.frame_id = first_frame
    self.state = ModelState.__new__(ModelState)
    self.state.generation = 12
    self.state.MIN_LAT_CONTROL_SPEED = 0.3
    self.state.LONG_SMOOTH_SECONDS = 0.0

  def frame(self, v_ego=SPEED, command=0.0, model_v2_send=None, lat_active=True, measured=0.0):
    """One model frame: `command` is the curvature the model asks for. Returns the two messages as controlsd would
    receive them, in the order they were sent."""
    sp_send = messaging.new_message('modelDataV2SP')
    model_v2_send = model_v2_send or messaging.new_message('modelV2')
    model_v2_send.logMonoTime = int(time.monotonic() * 1e9)  # a new message on every frame, as the loop makes one
    model_v2_send.valid = True
    sp_send.valid = model_v2_send.valid  # as both loops set it
    output = {"action": np.array([[command * max(2.5, v_ego) ** 2, 0.0]])}
    if not lat_active:
      self.prev_action.desiredCurvature = measured
    delay, tau = lateral_timing(self.brand, v_ego, 0.15)
    if self.runtime == TINYGRAD:
      action = self.state.get_action_from_model(output, self.prev_action, delay, 0.2, v_ego, tau)
    else:
      action = stock_action(output, self.prev_action, delay, 0.2, v_ego, tau)
    self.prev_action = action
    model_v2_send.modelV2.frameId = self.frame_id
    model_v2_send.modelV2.timestampEof = self.frame_id * 50_000_000
    model_v2_send.modelV2.action.desiredCurvature = action.desiredCurvature + (self.added if self.says == EARLIER_WITH_BLENDFUL else 0.0)
    self.frame_id += 1
    pm = Published()
    if self.says == NAMED:
      publish_command(pm, model_v2_send, sp_send, self.history)
    elif self.says == EARLIER_WITH_BLENDFUL:
      publish_as_a_build_with_blendful(pm, model_v2_send, sp_send)
    else:
      if self.says == UNNAMED:
        said = sp_send.modelDataV2SP.command
        said.frameId, said.timestampEof = model_v2_send.modelV2.frameId, model_v2_send.modelV2.timestampEof
        said.desiredCurvature = model_v2_send.modelV2.action.desiredCurvature
        said.laneCorrection = "none"
      sp_send.logMonoTime = model_v2_send.logMonoTime - 1
      pm.send('modelDataV2SP', sp_send)
      pm.send('modelV2', model_v2_send)
    statement, published = pm.sent
    assert statement.which() == 'modelDataV2SP' and published.which() == 'modelV2'
    return statement, published

  def run(self, frames, **kwargs):
    return [self.frame(**kwargs) for _ in range(frames)]


def accepted(statement, published):
  """Whether controlsd, holding this statement, would add lane centering to this command."""
  proofs = CommandProofs()
  proofs.add(statement)
  return proofs.says_none(published.modelV2, published.logMonoTime)


def curvatures(frames):
  return [published.modelV2.action.desiredCurvature for _, published in frames]


def drive(process):
  """A stretch at speed, a stop, and a crawl: the three ways a command is made."""
  return process.run(200, command=0.001) + process.run(50, v_ego=0.1) + process.run(50, v_ego=3.0, command=-0.002)


class TestCommandStatement(OpenpilotTestCase):
  def test_neither_runtime_has_anything_to_add_to_the_models_command(self):
    # the Default model's process and the one that runs every other model take the same six things and nothing else
    wanted = ["model_output", "prev_action", "lat_action_t", "long_action_t", "v_ego", "lat_smoothing"]
    assert list(inspect.signature(stock_action).parameters) == wanted
    assert list(inspect.signature(ModelState.get_action_from_model).parameters) == ["self", *wanted]

  def test_both_runtimes_say_none_about_every_command(self):
    for runtime in (STOCK, TINYGRAD):
      with self.subTest(runtime=runtime):
        frames = drive(ModelProcess(runtime))
        assert all(s.modelDataV2SP.command.laneCorrection == "none" for s, _ in frames)
        assert all(accepted(s, p) for s, p in frames)

  def test_both_runtimes_make_the_same_command_from_the_same_model_output(self):
    # bit for bit: the runtime that could run Blendful makes the Default model's command, with nothing in it
    assert curvatures(drive(ModelProcess(TINYGRAD))) == curvatures(drive(ModelProcess(STOCK)))

  def test_the_command_is_the_models_own(self):
    # It settles on exactly what the model asks for, and is zero for as long as the model asks for none: nothing
    # pulls it toward anything else. At a speed where a Rivian's command is smoothed against the one before it
    v_ego = 5.0
    assert lateral_timing("rivian", v_ego, 0.15)[1] > 0.1
    for runtime in (STOCK, TINYGRAD):
      with self.subTest(runtime=runtime):
        process = ModelProcess(runtime)
        assert set(curvatures(process.run(300, v_ego=v_ego, command=0.0))) == {0.0}
        settled = curvatures(process.run(600, v_ego=v_ego, command=0.001))
        assert 0.0 < settled[0] < 0.0005, "smoothed"
        assert all(before <= after <= 0.001 + 1e-12 for before, after in itertools.pairwise(settled)), "toward it, never past"
        assert math.isclose(settled[-1], 0.001, rel_tol=1e-6)
        back = curvatures(process.run(600, v_ego=v_ego, command=0.0))
        assert all(0.0 <= after <= before for before, after in itertools.pairwise(back)) and back[-1] < 1e-12

  def test_a_command_held_at_a_standstill_is_still_said_to_hold_nothing(self):
    for runtime in (STOCK, TINYGRAD):
      process = ModelProcess(runtime)
      process.run(300, command=0.001)
      held = process.prev_action.desiredCurvature
      assert held > 0.0
      stopped = process.run(200, v_ego=0.1, command=0.0)
      assert set(curvatures(stopped)) == {held}, "the command from before the stop, held frame after frame"
      assert all(accepted(s, p) for s, p in stopped)

  def test_not_engaged_follows_the_measured_curvature(self):
    for runtime in (STOCK, TINYGRAD):
      process = ModelProcess(runtime)
      process.run(120, command=0.001)
      frames = process.run(50, lat_active=False, measured=0.0007)
      assert all(s.modelDataV2SP.command.laneCorrection == "none" and accepted(s, p) for s, p in frames)

  def test_a_restarted_process_is_not_covered_by_what_the_one_before_it_said(self):
    for runtime in (STOCK, TINYGRAD):
      first = ModelProcess(runtime)
      old = first.run(200, command=0.001)
      second = ModelProcess(runtime, first_frame=1)  # frame ids start over
      new = second.run(200, command=0.001)
      assert all(accepted(s, p) for s, p in new)
      assert curvatures(old) == curvatures(new), "the same frames and the same commands, in messages made later"
      # controlsd across the restart: what it kept from the first process covers nothing of the second, and back
      proofs = CommandProofs()
      for statement, _ in old[-2:]:
        proofs.add(statement)
      assert not any(proofs.says_none(published.modelV2, published.logMonoTime) for _, published in new)
      proofs = CommandProofs()
      for statement, _ in new[-2:]:
        proofs.add(statement)
      assert not any(proofs.says_none(published.modelV2, published.logMonoTime) for _, published in old)

  def test_statement_is_about_exactly_the_command_published_with_it(self):
    for runtime in (TINYGRAD, STOCK):
      process = ModelProcess(runtime)
      frames = process.run(20, command=0.002)
      for (statement, published), (_, later) in itertools.pairwise(frames):
        assert statement.logMonoTime < published.logMonoTime
        assert accepted(statement, published)
        assert not accepted(statement, later)

  def test_what_a_build_running_blendful_said_is_never_accepted(self):
    # Its logs hold such statements, and a replay feeds them to controlsd: no lane centering on those commands,
    # from the first frame, whether its Blendful had added anything yet or not
    for runtime, added in itertools.product((TINYGRAD, STOCK), (0.0, 0.0003)):
      with self.subTest(runtime=runtime, added=added):
        process = ModelProcess(runtime, says=EARLIER_WITH_BLENDFUL, added=added)
        frames = drive(process)
        for statement, published in frames:
          assert statement.modelDataV2SP.command.laneCorrection == "blendful"
          assert statement.modelDataV2SP.command.logMonoTime == published.logMonoTime, "named, as this build names it"
          assert not accepted(statement, published)

  def test_a_command_of_a_build_running_blendful_that_reuses_a_frame_is_not_covered_by_what_was_said_before(self):
    # A process of this build said none about frame 500. It is followed, in what controlsd is fed, by one of a
    # build running Blendful that publishes frame 500 again with the same frame timestamp and the same curvature.
    # controlsd reads that command before that process's own statement: the old statement must not cover it.
    for runtime in (TINYGRAD, STOCK):
      clean = ModelProcess(runtime, first_frame=499)
      clean.frame()
      said, first = clean.frame()
      assert said.modelDataV2SP.command.laneCorrection == "none" and accepted(said, first)
      earlier = ModelProcess(TINYGRAD, first_frame=500, says=EARLIER_WITH_BLENDFUL)
      own, second = earlier.frame()
      assert own.modelDataV2SP.command.laneCorrection == "blendful"
      same = ("frameId", "timestampEof")
      assert all(getattr(second.modelV2, f) == getattr(first.modelV2, f) for f in same)
      assert second.modelV2.action.desiredCurvature == first.modelV2.action.desiredCurvature == 0.0
      assert second.logMonoTime > first.logMonoTime, "the same contents, in a message made later"
      proofs = CommandProofs()
      proofs.add(said)
      assert proofs.says_none(first.modelV2, first.logMonoTime)
      for _ in range(5):  # read on five control frames before anything new is said
        assert not proofs.says_none(second.modelV2, second.logMonoTime)
      proofs.add(own)
      assert not proofs.says_none(second.modelV2, second.logMonoTime)
      # and the other way round: this build's process after it is taken at its own word, and only that
      after = ModelProcess(runtime, first_frame=500)
      own_now, third = after.frame()
      proofs = CommandProofs()
      proofs.add(own)
      assert not proofs.says_none(third.modelV2, third.logMonoTime)
      proofs.add(own_now)
      assert proofs.says_none(third.modelV2, third.logMonoTime)

  def test_what_an_older_build_says_covers_nothing(self):
    # The build before the message was named gave the frame, the frame timestamp and the curvature, but not the
    # message. One from before any of this says nothing about its commands. Neither is taken as leave to add lane
    # centering, from either runtime.
    for runtime, says in itertools.product((STOCK, TINYGRAD), (UNNAMED, NOTHING)):
      with self.subTest(runtime=runtime, says=says):
        process = ModelProcess(runtime, says=says)
        frames = process.run(100, command=0.001) + process.run(20, v_ego=0.1) + process.run(20, v_ego=3.0)
        for statement, published in frames:
          assert statement.valid and statement.logMonoTime < published.logMonoTime
          assert statement.modelDataV2SP.command.logMonoTime == 0
          assert statement.modelDataV2SP.command.laneCorrection == ("none" if says == UNNAMED else "unknown")
          if says == UNNAMED:
            assert statement.modelDataV2SP.command.frameId == published.modelV2.frameId
          assert not accepted(statement, published)
        # and nothing held from such a build covers a command of this one
        current = ModelProcess(runtime, first_frame=process.frame_id - 1)
        own, published = current.frame(v_ego=3.0)
        proofs = CommandProofs()
        proofs.add(frames[-1][0])
        assert not proofs.says_none(published.modelV2, published.logMonoTime)
        assert accepted(own, published)

  def test_a_frame_the_model_marks_invalid_carries_no_usable_statement(self):
    for runtime in (TINYGRAD, STOCK):
      process = ModelProcess(runtime)
      statement, published = process.frame(command=0.001)
      builder = statement.as_builder()
      builder.valid = False  # what both loops send with a frame whose modelV2 is not valid
      proofs = CommandProofs()
      proofs.add(builder.as_reader())
      assert not proofs.says_none(published.modelV2, published.logMonoTime)
