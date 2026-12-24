"""RivPilot: what a model process says about the commands it publishes (controls/lib/lane_correction.py).

The main loops need camera frames and a model, so these run the parts that make the command, in the order the loops
run them: the real command code of both runtimes, the real Blendful, the real history and the real publishing.
Synthetic lanes only, no drive data.
"""
import inspect
import itertools
import time
from functools import partial

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.drive_helpers import lateral_timing
from openpilot.selfdrive.modeld.modeld import get_action_from_model as stock_action
from openpilot.sunnypilot.modeld_v2.blendful import Blendful
from openpilot.sunnypilot.modeld_v2.modeld import ModelState
from openpilot.sunnypilot.modeld_v2.tests.test_blendful import frame as lane
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import (BLENDFUL_KEY, CENTERING_KEY, BlendfulSwitch, CommandHistory,
                                                                          CommandProofs, publish_command)
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import SwitchFiles

TINYGRAD, STOCK = "tinygrad", "stock"
SPEED = 20.0
# What a build says with its commands. This one names the message. The one before it named the frame, the frame
# timestamp and the curvature but not the message. One from before any of this says nothing.
NAMED, UNNAMED, NOTHING = "named", "unnamed", "nothing"


class Settings(SwitchFiles):
  """The two switches as files, which is how a Rivian's model process reads them. Another car's reads the Blendful
  setting through the store."""
  def __init__(self, blendful=False, centering=True):
    self.keep({BLENDFUL_KEY: blendful, CENTERING_KEY: centering})

  def get(self, key, return_default=False):
    return self.values[key]

  def get_bool(self, key):
    return bool(self.values[key])


class Published:
  def __init__(self):
    self.sent = []

  def send(self, service, msg):
    self.sent.append(log.Event.from_bytes(msg.to_bytes()).__enter__())


class ModelProcess:
  """One model process, from its start: what sunnypilot/modeld_v2/modeld.py (tinygrad) or selfdrive/modeld/modeld.py
  (stock) does to the command on each model frame, and how it publishes it."""
  def __init__(self, runtime=TINYGRAD, brand="rivian", settings=None, first_frame=1, says=NAMED):
    self.runtime, self.brand, self.says = runtime, brand, says
    self.settings = settings or Settings()
    self.blendful = Blendful()
    self.blendful_enabled = False
    self.blendful_switch = BlendfulSwitch(self.settings, self.brand, 20, 0.0) if runtime == TINYGRAD else None
    self.history = CommandHistory()
    self.prev_action = log.ModelDataV2.Action()
    self.frames = 0
    self.frame_id = first_frame
    self.state = ModelState.__new__(ModelState)
    self.state.generation = 12
    self.state.MIN_LAT_CONTROL_SPEED = 0.3
    self.state.LONG_SMOOTH_SECONDS = 0.0

  def frame(self, v_ego=SPEED, center=0.0, command=0.0, model_v2_send=None, lat_active=True, measured=0.0, steady=True):
    """One model frame: `center` m is where the lane's middle is from the car, `command` the curvature the model
    asks for. Returns the two messages as controlsd would receive them, in the order they were sent."""
    sp_send = messaging.new_message('modelDataV2SP')
    model_v2_send = model_v2_send or messaging.new_message('modelV2')
    model_v2_send.logMonoTime = int(time.monotonic() * 1e9)  # a new message on every frame, as the loop makes one
    model_v2_send.valid = True
    sp_send.valid = model_v2_send.valid  # as both loops set it
    if self.blendful_switch is not None:
      if self.frames % 60 == 0:  # the loop's settings refresh
        self.blendful_switch.refresh(self.frames * 0.05)
      self.blendful_enabled = self.blendful_switch.frame(self.frames * 0.05)
    self.frames += 1
    output = {**lane(center=center), "action": np.array([[command * max(2.5, v_ego) ** 2, 0.0]])}
    if not lat_active:
      self.prev_action.desiredCurvature = measured
    delay, tau = lateral_timing(self.brand, v_ego, 0.15)
    if self.runtime == TINYGRAD:
      action = self.state.get_action_from_model(output, self.prev_action, delay, 0.2, v_ego, tau,
                                                partial(self.blendful.update, output, v_ego, steady, enabled=self.blendful_enabled))
      self.history.note(self.blendful_enabled, self.blendful.curvature)
    else:
      action = stock_action(output, self.prev_action, delay, 0.2, v_ego, tau)
    self.prev_action = action
    model_v2_send.modelV2.frameId = self.frame_id
    model_v2_send.modelV2.timestampEof = self.frame_id * 50_000_000
    model_v2_send.modelV2.action.desiredCurvature = action.desiredCurvature
    self.frame_id += 1
    pm = Published()
    if self.says == NAMED:
      publish_command(pm, model_v2_send, sp_send, self.history)  # the stock loop's history is never noted in
    else:
      if self.says == UNNAMED:
        command = sp_send.modelDataV2SP.command
        command.frameId, command.timestampEof = model_v2_send.modelV2.frameId, model_v2_send.modelV2.timestampEof
        command.desiredCurvature = model_v2_send.modelV2.action.desiredCurvature
        command.laneCorrection = "blendful" if self.history.blendful else "none"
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
  return proofs.free_of_blendful(published.modelV2, published.logMonoTime)


def curvatures(frames):
  return [published.modelV2.action.desiredCurvature for _, published in frames]


class TestCommandStatement(OpenpilotTestCase):
  def test_stock_runtime_says_none_about_every_command(self):
    assert "blendful" not in inspect.signature(stock_action).parameters  # it has no Blendful to run
    for blendful, centering in itertools.product((True, False), repeat=2):
      process = ModelProcess(STOCK, settings=Settings(blendful, centering))
      frames = process.run(200, center=0.5, command=0.001) + process.run(50, v_ego=0.1, center=0.5) + process.run(50, v_ego=3.0, center=0.5)
      assert all(s.modelDataV2SP.command.laneCorrection == "none" for s, _ in frames)
      assert all(accepted(s, p) for s, p in frames)

  def test_tinygrad_runtime_with_blendful_off_says_none(self):
    process = ModelProcess(TINYGRAD, settings=Settings(blendful=False, centering=True))
    frames = process.run(200, center=0.5, command=0.001) + process.run(50, v_ego=0.1, center=0.5) + process.run(50, v_ego=3.0, center=0.5)
    assert not process.history.blendful and process.blendful.curvature == 0.0
    assert all(s.modelDataV2SP.command.laneCorrection == "none" for s, _ in frames)
    assert all(accepted(s, p) for s, p in frames)
    # and its commands are the stock runtime's, bit for bit: nothing of Blendful is in them
    reference = ModelProcess(STOCK)
    same = reference.run(200, center=0.5, command=0.001) + reference.run(50, v_ego=0.1, center=0.5) + reference.run(50, v_ego=3.0, center=0.5)
    assert curvatures(frames) == curvatures(same)

  def test_blendful_says_so_from_the_first_frame_it_is_on(self):
    process = ModelProcess(TINYGRAD, settings=Settings(blendful=True, centering=False))
    statement, published = process.frame(center=0.0)
    # centered: it has added nothing yet, and already says Blendful
    assert process.blendful.curvature == 0.0
    assert statement.modelDataV2SP.command.laneCorrection == "blendful" and not accepted(statement, published)
    frames = process.run(300, center=0.5)
    assert process.blendful.curvature > 0.0, "pulls toward the lane's middle"
    assert not any(accepted(s, p) for s, p in frames)

  def test_both_on_runs_neither_on_a_rivian(self):
    both = ModelProcess(TINYGRAD, settings=Settings(blendful=True, centering=True))
    off = ModelProcess(TINYGRAD, settings=Settings(blendful=False, centering=False))
    a, b = both.run(300, center=0.5, command=0.001), off.run(300, center=0.5, command=0.001)
    assert not both.blendful_enabled and both.blendful.curvature == 0.0
    assert curvatures(a) == curvatures(b)
    assert all(s.modelDataV2SP.command.laneCorrection == "none" for s, _ in a)

  def test_another_car_runs_blendful_from_its_own_setting(self):
    # lane centering never runs there, and its stored value, on by default, does not hold Blendful back
    for centering in (True, False):
      process = ModelProcess(TINYGRAD, brand="toyota", settings=Settings(blendful=True, centering=centering))
      frames = process.run(300, center=0.5)
      assert process.blendful_enabled and process.blendful.curvature > 0.0
      assert curvatures(frames)[-1] > 0.0
      off = ModelProcess(TINYGRAD, brand="toyota", settings=Settings(blendful=False, centering=centering))
      assert curvatures(off.run(300, center=0.5))[-1] == 0.0

  def test_smoothing_carries_blendful_past_the_frame_it_is_turned_off(self):
    # A speed at which a Rivian's command is smoothed against the one before it, and Blendful still acts
    v_ego = 6.0
    assert lateral_timing("rivian", v_ego, 0.15)[1] > 0.1
    settings = Settings(blendful=True, centering=False)
    process, clean = ModelProcess(TINYGRAD, settings=settings), ModelProcess(TINYGRAD, settings=Settings(False, False))
    process.run(179, v_ego=v_ego, center=0.5)
    clean.run(179, v_ego=v_ego, center=0.5)
    assert process.blendful.curvature > 0.0 and process.prev_action.desiredCurvature > 0.0
    assert clean.prev_action.desiredCurvature == 0.0
    settings.values[BLENDFUL_KEY] = False  # turned off, and lane centering on: read at the next refresh
    settings.values[CENTERING_KEY] = True
    after, reference = process.run(120, v_ego=v_ego, center=0.5), clean.run(120, v_ego=v_ego, center=0.5)
    assert not process.blendful_enabled and process.blendful.curvature == 0.0, "Blendful itself is off and adds nothing"
    carried = [a != b for a, b in zip(curvatures(after), curvatures(reference), strict=True)]
    assert curvatures(after)[1] > 0.0 and curvatures(reference)[1] == 0.0  # the first frame it is off
    assert all(carried[:20]), "its old correction is still in the commands that follow"
    assert all(s.modelDataV2SP.command.laneCorrection == "blendful" for s, _ in after)
    assert not any(accepted(s, p) for s, p in after)

  def test_command_held_at_a_standstill_still_says_blendful(self):
    settings = Settings(blendful=True, centering=False)
    process = ModelProcess(TINYGRAD, settings=settings)
    process.run(300, center=0.5)
    held = process.prev_action.desiredCurvature
    assert held > 0.0
    settings.values[BLENDFUL_KEY], settings.values[CENTERING_KEY] = False, True
    stopped = process.run(200, v_ego=0.1, center=0.5)
    assert not process.blendful_enabled
    assert set(curvatures(stopped)) == {held}, "the command with Blendful in it, held frame after frame"
    assert not any(accepted(s, p) for s, p in stopped)

  def test_blendful_fading_out_still_says_blendful(self):
    process = ModelProcess(TINYGRAD, settings=Settings(blendful=True, centering=False))
    process.run(300, center=0.5)
    built = process.blendful.curvature
    fading = []
    for _ in range(400):  # a lane change: Blendful lets go of what it was adding, over time
      fading.append((process.frame(center=0.5, steady=False), process.blendful.curvature))
    assert built > fading[0][1] > 0.0 and abs(fading[-1][1]) < 1e-3 * built
    assert not any(accepted(s, p) for (s, p), _ in fading), "while it fades, and after it has all but gone"

  def test_not_engaged_follows_the_measured_curvature_and_keeps_its_history(self):
    process = ModelProcess(TINYGRAD, settings=Settings(blendful=True, centering=False))
    process.run(120, center=0.5)
    frames = process.run(50, center=0.5, lat_active=False, measured=0.0007)
    assert not any(accepted(s, p) for s, p in frames)
    clean = ModelProcess(TINYGRAD, settings=Settings(False, True))
    assert all(accepted(s, p) for s, p in clean.run(50, center=0.5, lat_active=False, measured=0.0007))

  def test_a_restarted_process_starts_clean_and_an_old_statement_does_not_cover_it(self):
    settings = Settings(blendful=True, centering=False)
    first = ModelProcess(TINYGRAD, settings=settings)
    old = first.run(200, center=0.5)
    settings.values[BLENDFUL_KEY], settings.values[CENTERING_KEY] = False, True
    assert not accepted(*first.frame(center=0.5)), "the process that ran it goes on saying so"
    second = ModelProcess(TINYGRAD, settings=settings, first_frame=1)  # frame ids start over
    new = second.run(200, center=0.5)
    assert all(accepted(s, p) for s, p in new)
    # controlsd across the restart: what it kept from the first process covers nothing of the second, and back
    proofs = CommandProofs()
    for statement, _ in old[-2:]:
      proofs.add(statement)
    assert not proofs.free_of_blendful(new[0][1].modelV2, new[0][1].logMonoTime)
    proofs = CommandProofs()
    for statement, _ in new[-2:]:
      proofs.add(statement)
    assert not any(proofs.free_of_blendful(published.modelV2, published.logMonoTime) for _, published in old)
    # the other way: clean, restarted into Blendful
    settings.values[BLENDFUL_KEY], settings.values[CENTERING_KEY] = True, False
    third = ModelProcess(TINYGRAD, settings=settings, first_frame=1)
    assert not any(accepted(s, p) for s, p in third.run(100, center=0.5))

  def test_switching_runtime_is_a_new_process(self):
    settings = Settings(blendful=True, centering=False)
    tinygrad = ModelProcess(TINYGRAD, settings=settings)
    assert not any(accepted(s, p) for s, p in tinygrad.run(100, center=0.5))
    stock = ModelProcess(STOCK, settings=settings)  # the Default model: Blendful stays stored on and cannot run
    assert all(accepted(s, p) for s, p in stock.run(100, center=0.5))

  def test_statement_is_about_exactly_the_command_published_with_it(self):
    for runtime in (TINYGRAD, STOCK):
      process = ModelProcess(runtime)
      frames = process.run(20, center=0.3, command=0.002)
      for (statement, published), (_, later) in itertools.pairwise(frames):
        assert statement.logMonoTime < published.logMonoTime
        assert accepted(statement, published)
        assert not accepted(statement, later)

  def test_a_process_restarted_into_blendful_that_reuses_a_frame_is_not_covered_by_what_was_said_before(self):
    # A process that never ran Blendful said none about frame 500. It is replaced by one running Blendful, which
    # publishes frame 500 again with the same frame timestamp and, centered in its lane, the same curvature.
    # controlsd reads that command before the new process's own statement: the old statement must not cover it.
    for runtime in (TINYGRAD, STOCK):
      clean = ModelProcess(runtime, settings=Settings(blendful=False, centering=True), first_frame=499)
      clean.frame(center=0.0)
      said, first = clean.frame(center=0.0)
      assert said.modelDataV2SP.command.laneCorrection == "none" and accepted(said, first)
      blendful = ModelProcess(TINYGRAD, settings=Settings(blendful=True, centering=False), first_frame=500)
      own, second = blendful.frame(center=0.0)
      assert blendful.blendful_enabled and own.modelDataV2SP.command.laneCorrection == "blendful"
      same = ("frameId", "timestampEof")
      assert all(getattr(second.modelV2, f) == getattr(first.modelV2, f) for f in same)
      assert second.modelV2.action.desiredCurvature == first.modelV2.action.desiredCurvature == 0.0
      assert second.logMonoTime > first.logMonoTime, "the same contents, in a message made later"
      proofs = CommandProofs()
      proofs.add(said)
      assert proofs.free_of_blendful(first.modelV2, first.logMonoTime)
      for _ in range(5):  # read on five control frames before anything new is said
        assert not proofs.free_of_blendful(second.modelV2, second.logMonoTime)
      proofs.add(own)
      assert not proofs.free_of_blendful(second.modelV2, second.logMonoTime)

  def test_what_an_older_build_says_covers_nothing(self):
    # The build before this one named the frame, the frame timestamp and the curvature, but not the message. One
    # from before any of this says nothing about its commands. Neither is taken as leave to add lane centering,
    # from either runtime, with Blendful never having run.
    for runtime, says in itertools.product((STOCK, TINYGRAD), (UNNAMED, NOTHING)):
      with self.subTest(runtime=runtime, says=says):
        process = ModelProcess(runtime, settings=Settings(blendful=False, centering=True), says=says)
        frames = process.run(100, center=0.3, command=0.001) + process.run(20, v_ego=0.1) + process.run(20, v_ego=3.0)
        assert not process.history.blendful
        for statement, published in frames:
          assert statement.valid and statement.logMonoTime < published.logMonoTime
          assert statement.modelDataV2SP.command.logMonoTime == 0
          assert statement.modelDataV2SP.command.laneCorrection == ("none" if says == UNNAMED else "unknown")
          if says == UNNAMED:
            assert statement.modelDataV2SP.command.frameId == published.modelV2.frameId
          assert not accepted(statement, published)
        # and nothing held from such a build covers a command of this one
        current = ModelProcess(runtime, settings=Settings(blendful=False, centering=True), first_frame=process.frame_id - 1)
        own, published = current.frame(v_ego=3.0)
        proofs = CommandProofs()
        proofs.add(frames[-1][0])
        assert not proofs.free_of_blendful(published.modelV2, published.logMonoTime)
        assert accepted(own, published)

  def test_a_frame_the_model_marks_invalid_carries_no_usable_statement(self):
    for runtime in (TINYGRAD, STOCK):
      process = ModelProcess(runtime)
      statement, published = process.frame(center=0.3)
      builder = statement.as_builder()
      builder.valid = False  # what both loops send with a frame whose modelV2 is not valid
      proofs = CommandProofs()
      proofs.add(builder.as_reader())
      assert not proofs.free_of_blendful(published.modelV2, published.logMonoTime)
