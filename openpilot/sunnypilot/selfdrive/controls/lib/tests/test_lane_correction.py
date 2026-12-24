"""RivPilot: Blendful and lane centering are never in the same Rivian steering command. The settings rule, what the
model process says about each command it publishes, and what controlsd accepts as said about the command it reads."""
import itertools
import math
import struct

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.cereal import custom, log
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import (BLENDFUL, BLENDFUL_KEY, CENTERING, CENTERING_KEY, NONE,
                                                                          CommandHistory, CommandProofs, LaneCorrection,
                                                                          blendful_selected, centering_selected, in_conflict,
                                                                          may_turn_on, publish_command, selected, selection,
                                                                          stamp_command, stored)


class FakeParams:
  def __init__(self, blendful=False, centering=True, unreadable=()):
    self.values = {BLENDFUL_KEY: blendful, CENTERING_KEY: centering}
    self.unreadable = set(unreadable)
    self.writes = 0

  def get(self, key, return_default=False):
    if key in self.unreadable:
      raise OSError("unreadable")
    return self.values[key]

  def get_bool(self, key):
    return bool(self.get(key))

  def put(self, *args, **kwargs):
    self.writes += 1

  put_bool = put_nonblocking = put_bool_nonblocking = remove = put


class FakePubMaster:
  def __init__(self):
    self.sent = []

  def send(self, service, msg):
    self.sent.append((service, msg.to_bytes()))


def command(frame=1, curvature=0.001, timestamp=None):
  msg = messaging.new_message('modelV2')
  msg.modelV2.frameId = frame
  msg.modelV2.timestampEof = frame * 50_000_000 if timestamp is None else timestamp
  msg.modelV2.action.desiredCurvature = curvature
  return msg


def statement(model_v2_msg, blendful_history=False):
  sp = messaging.new_message('modelDataV2SP')
  stamp_command(sp.modelDataV2SP, model_v2_msg.modelV2, blendful_history)
  return sp


class TestSettings(OpenpilotTestCase):
  def test_only_one_plain_on_and_one_plain_off_selects_anything(self):
    values = (True, False, None, 1, 0, "1", "0", b"1", 1.0)
    for blendful, centering in itertools.product(values, repeat=2):
      with self.subTest(blendful=blendful, centering=centering):
        if blendful is True and centering is False:
          assert selected(blendful, centering) == BLENDFUL
        elif centering is True and blendful is False:
          assert selected(blendful, centering) == CENTERING
        else:
          assert selected(blendful, centering) == NONE

  def test_each_stored_pair(self):
    for blendful, centering, expected in ((False, True, CENTERING), (True, False, BLENDFUL), (True, True, NONE), (False, False, NONE)):
      with self.subTest(blendful=blendful, centering=centering):
        params = FakeParams(blendful, centering)
        assert selection(params) == expected
        assert centering_selected(params) == (expected == CENTERING)
        assert blendful_selected(params, "rivian") == (expected == BLENDFUL)
        assert in_conflict(params) == (blendful and centering)

  def test_a_setting_that_cannot_be_read_selects_nothing(self):
    for unreadable in ((BLENDFUL_KEY,), (CENTERING_KEY,), (BLENDFUL_KEY, CENTERING_KEY)):
      for blendful, centering in itertools.product((True, False), repeat=2):
        with self.subTest(unreadable=unreadable, blendful=blendful, centering=centering):
          params = FakeParams(blendful, centering, unreadable)
          assert None in stored(params)
          assert selection(params) == NONE
          assert not centering_selected(params)
          assert not blendful_selected(params, "rivian")
          assert not in_conflict(params)

  def test_a_value_that_is_not_a_bool_selects_nothing(self):
    for bad in (None, 1, "1", b"1"):
      for key in (BLENDFUL_KEY, CENTERING_KEY):
        with self.subTest(bad=bad, key=key):
          params = FakeParams(blendful=False, centering=False)
          params.values[lane_correction.other(key)] = False
          params.values[key] = bad
          assert selection(params) == NONE

  def test_the_real_store_with_its_declared_defaults(self):
    # A fresh install: lane centering is declared on and Blendful off, so lane centering is the one selected
    params = Params()
    assert stored(params) == (False, True)
    assert selection(params) == CENTERING
    params.put_bool(BLENDFUL_KEY, True, block=True)
    # A device that already had Blendful on meets the new lane centering default: both on, so neither, until the
    # driver turns one off. Nothing is rewritten to settle it.
    assert stored(params) == (True, True)
    assert selection(params) == NONE and in_conflict(params)
    assert not centering_selected(params) and not blendful_selected(params, "rivian")
    params.put_bool(CENTERING_KEY, False, block=True)
    assert selection(params) == BLENDFUL and blendful_selected(params, "rivian")

  def test_nothing_here_writes_a_setting(self):
    for blendful, centering in itertools.product((True, False), repeat=2):
      params = FakeParams(blendful, centering)
      before = dict(params.values)
      for brand in ("rivian", "toyota"):
        blendful_selected(params, brand)
      centering_selected(params)
      in_conflict(params)
      selection(params)
      for key in lane_correction.KEYS:
        may_turn_on(params, key)
      assert params.writes == 0 and params.values == before

  def test_other_cars_follow_the_blendful_setting_alone(self):
    for brand in ("toyota", "honda", "tesla", "", "mock"):
      for blendful, centering in itertools.product((True, False), repeat=2):
        with self.subTest(brand=brand, blendful=blendful, centering=centering):
          assert blendful_selected(FakeParams(blendful, centering), brand) == blendful
    # and with lane centering unreadable, which is not theirs to read
    assert blendful_selected(FakeParams(True, True, unreadable=(CENTERING_KEY,)), "toyota")

  def test_one_may_be_turned_on_only_while_the_other_is_stored_off(self):
    for key in lane_correction.KEYS:
      other = lane_correction.other(key)
      assert lane_correction.other(other) == key and other != key
      for other_value, allowed in ((False, True), (True, False), (None, False), (0, False), ("0", False)):
        with self.subTest(key=key, other_value=other_value):
          params = FakeParams()
          params.values[other] = other_value
          assert may_turn_on(params, key) == allowed
      assert not may_turn_on(FakeParams(False, False, unreadable=(other,)), key)


class TestModelProcess(OpenpilotTestCase):
  def test_a_new_process_has_no_blendful_history(self):
    assert CommandHistory().blendful is False

  def test_history_is_never_cleared(self):
    for first in ((True, 0.0), (False, 1e-9), (False, -1e-9), (True, 1e-4), (False, math.nan), (False, math.inf)):
      with self.subTest(first=first):
        history = CommandHistory()
        history.note(False, 0.0)
        assert not history.blendful
        history.note(*first)
        assert history.blendful
        # Blendful turned off, its correction back at exactly zero, for a long time: the command it shaped was
        # smoothed into the ones after it, so the process goes on saying so
        for _ in range(10_000):
          history.note(False, 0.0)
        assert history.blendful

  def test_off_and_adding_nothing_stays_clean(self):
    history = CommandHistory()
    for _ in range(10_000):
      history.note(False, 0.0)
      history.note(False, -0.0)
    assert not history.blendful

  def test_statement_names_the_command_bit_for_bit(self):
    for curvature in (0.0, -0.0, 1e-9, 0.00123, -0.2, 1 / 3):
      for history in (False, True):
        with self.subTest(curvature=curvature, history=history):
          cmd = command(frame=4_000_000_000, curvature=curvature, timestamp=2**63 + 5)
          sp = statement(cmd, history).modelDataV2SP
          assert sp.command.frameId == cmd.modelV2.frameId == 4_000_000_000
          assert sp.command.timestampEof == cmd.modelV2.timestampEof == 2**63 + 5
          assert struct.pack('<f', sp.command.desiredCurvature) == struct.pack('<f', cmd.modelV2.action.desiredCurvature)
          assert sp.command.laneCorrection == ("blendful" if history else "none")

  def test_a_message_that_says_nothing_reads_as_unknown(self):
    # an older build's modelDataV2SP, or one nothing was stamped into: unknown is the zero value of the field
    assert int(LaneCorrection.unknown) == 0
    assert custom.ModelDataV2SP.Command.schema.fields['laneCorrection'].proto.slot.defaultValue.enum == 0
    empty = messaging.new_message('modelDataV2SP').modelDataV2SP
    assert empty.command.laneCorrection == "unknown"
    with custom.ModelDataV2SP.from_bytes(custom.ModelDataV2SP.new_message().to_bytes()) as old:
      assert old.command.laneCorrection == "unknown"

  def test_statement_is_sent_and_logged_before_its_command(self):
    for history in (False, True):
      pm = FakePubMaster()
      sp = messaging.new_message('modelDataV2SP')
      cmd = command(frame=9, curvature=0.004)
      publish_command(pm, cmd, sp, history)
      assert [service for service, _ in pm.sent] == ['modelDataV2SP', 'modelV2']
      with log.Event.from_bytes(pm.sent[0][1]) as first, log.Event.from_bytes(pm.sent[1][1]) as second:
        assert first.logMonoTime < second.logMonoTime
        assert first.modelDataV2SP.command.frameId == second.modelV2.frameId == 9
        assert first.modelDataV2SP.command.laneCorrection == ("blendful" if history else "none")
        proofs = CommandProofs()
        proofs.add(first.modelDataV2SP)
        assert proofs.free_of_blendful(second.modelV2) == (not history)

  def test_statement_made_after_its_command_is_still_logged_first(self):
    # however the two messages were created, a replay that feeds a log in time order gives controlsd the statement first
    cmd = command(frame=3)
    sp = messaging.new_message('modelDataV2SP')
    assert sp.logMonoTime >= cmd.logMonoTime
    pm = FakePubMaster()
    publish_command(pm, cmd, sp, False)
    with log.Event.from_bytes(pm.sent[0][1]) as first, log.Event.from_bytes(pm.sent[1][1]) as second:
      assert first.which() == 'modelDataV2SP' and second.which() == 'modelV2'
      assert first.logMonoTime == second.logMonoTime - 1

  def test_both_model_processes_publish_the_command_only_through_here(self):
    # The two main loops need camera frames and a model to run, so their wiring is read from the source: the command
    # leaves each process only through publish_command, the stock runtime says none, and the tinygrad runtime says
    # what its own history says, taken from the Blendful it ran on that same frame.
    from openpilot.selfdrive.modeld import modeld as stock
    from openpilot.sunnypilot.modeld_v2 import modeld as tinygrad
    for module in (stock, tinygrad):
      with open(module.__file__) as f:
        source = f.read()
      assert "pm.send('modelV2'" not in source and 'pm.send("modelV2"' not in source
      assert "pm.send('modelDataV2SP'" not in source and 'pm.send("modelDataV2SP"' not in source
      assert source.count("publish_command(") == 1
    with open(stock.__file__) as f:
      source = f.read()
    assert "publish_command(pm, modelv2_send, mdv2sp_send, blendful_history=False)" in source
    assert "Blendful" not in source.replace("no Blendful", "")  # this runtime has none to run
    with open(tinygrad.__file__) as f:
      source = f.read()
    assert "lane_correction.publish_command(pm, modelv2_send, mdv2sp_send, command_history.blendful)" in source
    assert "blendful_enabled = lane_correction.blendful_selected(params, CP.brand)" in source
    assert 'params.get_bool("Blendful")' not in source
    run_blendful = source.index("partial(blendful.update, model_output, v_ego, blendful_active, enabled=blendful_enabled)")
    note = source.index("command_history.note(blendful_enabled, blendful.curvature)")
    publish = source.index("lane_correction.publish_command(")
    assert run_blendful < note < publish
    assert source.count("blendful_enabled =") == 2  # off until the settings are read, then only what they select
    assert source.count("command_history = lane_correction.CommandHistory()") == 1
    assert "command_history.blendful =" not in source


class TestCommandProofs(OpenpilotTestCase):
  def test_nothing_received_authorizes_nothing(self):
    proofs = CommandProofs()
    assert not proofs.free_of_blendful(command().modelV2)
    assert not proofs.free_of_blendful(messaging.new_message('modelV2').modelV2)

  def test_exact_statement_saying_none_is_accepted(self):
    proofs = CommandProofs()
    cmd = command(frame=5, curvature=-0.0031)
    proofs.add(statement(cmd).modelDataV2SP)
    assert proofs.free_of_blendful(cmd.modelV2)
    assert proofs.free_of_blendful(cmd.as_reader().modelV2)

  def test_blendful_or_unknown_is_refused(self):
    cmd = command(frame=5)
    proofs = CommandProofs()
    proofs.add(statement(cmd, blendful_history=True).modelDataV2SP)
    assert not proofs.free_of_blendful(cmd.modelV2)
    for value in (LaneCorrection.unknown, LaneCorrection.blendful, 3, 7, 65535):
      with self.subTest(value=value):
        sp = statement(cmd)
        sp.modelDataV2SP.command.laneCorrection = value
        with log.Event.from_bytes(sp.to_bytes()) as received:  # a newer build's value reads as a number with no name
          proofs = CommandProofs()
          proofs.add(received.modelDataV2SP)
          assert not proofs.free_of_blendful(cmd.modelV2)

  def test_a_statement_about_another_command_is_refused(self):
    cmd = command(frame=5, curvature=0.002)
    for other in (command(frame=4, curvature=0.002), command(frame=6, curvature=0.002),
                  command(frame=5, curvature=0.002, timestamp=5 * 50_000_000 + 1),
                  command(frame=5, curvature=float(np.nextafter(np.float32(0.002), np.float32(1.0)))),
                  command(frame=5, curvature=-0.002), command(frame=5, curvature=0.0)):
      with self.subTest(frame=other.modelV2.frameId, curvature=other.modelV2.action.desiredCurvature):
        proofs = CommandProofs()
        proofs.add(statement(other).modelDataV2SP)
        assert proofs.free_of_blendful(other.modelV2)
        assert not proofs.free_of_blendful(cmd.modelV2)

  def test_zero_and_negative_zero_are_different_commands(self):
    proofs = CommandProofs()
    proofs.add(statement(command(curvature=0.0)).modelDataV2SP)
    assert not proofs.free_of_blendful(command(curvature=-0.0).modelV2)

  def test_a_nan_command_matches_only_its_own_statement(self):
    cmd = command(curvature=math.nan)
    proofs = CommandProofs()
    proofs.add(statement(cmd).modelDataV2SP)
    assert proofs.free_of_blendful(cmd.modelV2)  # named bit for bit; controlsd's own limits deal with the NaN
    assert not proofs.free_of_blendful(command(curvature=0.0).modelV2)

  def test_an_empty_statement_does_not_match_an_empty_command(self):
    proofs = CommandProofs()
    proofs.add(messaging.new_message('modelDataV2SP').modelDataV2SP)
    assert not proofs.free_of_blendful(messaging.new_message('modelV2').modelV2)

  def test_only_the_last_two_are_kept(self):
    proofs = CommandProofs()
    commands = [command(frame=i, curvature=0.001 * i) for i in range(1, 6)]
    for i, cmd in enumerate(commands):
      proofs.add(statement(cmd).modelDataV2SP)
      # the newest, and the one before it for a command read just before its successor's statement arrived
      assert proofs.free_of_blendful(cmd.modelV2)
      if i >= 1:
        assert proofs.free_of_blendful(commands[i - 1].modelV2)
      if i >= 2:
        assert not proofs.free_of_blendful(commands[i - 2].modelV2)
    assert len(proofs._proofs) == lane_correction.PROOFS_KEPT == 2

  def test_the_same_statement_read_again_changes_nothing(self):
    proofs = CommandProofs()
    first, second = command(frame=1), command(frame=2)
    proofs.add(statement(first).modelDataV2SP)
    proofs.add(statement(second).modelDataV2SP)
    for _ in range(50):  # controlsd runs five times per model frame and reads the conflated socket each time
      proofs.add(statement(second).modelDataV2SP)
    assert proofs.free_of_blendful(first.modelV2) and proofs.free_of_blendful(second.modelV2)

  def test_two_statements_that_disagree_about_one_command_leave_it_unknown(self):
    cmd = command(frame=8, curvature=0.003)
    for first, second in ((False, True), (True, False)):
      proofs = CommandProofs()
      proofs.add(statement(cmd, first).modelDataV2SP)
      proofs.add(statement(cmd, second).modelDataV2SP)
      assert not proofs.free_of_blendful(cmd.modelV2)
      proofs.add(statement(cmd, False).modelDataV2SP)  # and saying none again does not bring it back
      assert not proofs.free_of_blendful(cmd.modelV2)
    # the same frame named with another curvature: two processes publishing, or a replay mixing two runs
    proofs = CommandProofs()
    proofs.add(statement(cmd).modelDataV2SP)
    proofs.add(statement(command(frame=8, curvature=0.004)).modelDataV2SP)
    assert not proofs.free_of_blendful(cmd.modelV2)
    assert not proofs.free_of_blendful(command(frame=8, curvature=0.004).modelV2)

  def test_a_restarted_model_process_is_judged_by_its_own_statements(self):
    # One model process ran Blendful and said so. Its replacement starts clean and says none, about its own commands:
    # those are accepted, and nothing the first one published is.
    proofs = CommandProofs()
    old = [command(frame=100 + i, curvature=0.002) for i in range(3)]
    for cmd in old:
      proofs.add(statement(cmd, blendful_history=True).modelDataV2SP)
    new = command(frame=1, curvature=0.002, timestamp=103 * 50_000_000)
    assert not proofs.free_of_blendful(new.modelV2)  # nothing said about it yet
    proofs.add(statement(new).modelDataV2SP)
    assert proofs.free_of_blendful(new.modelV2)
    assert not any(proofs.free_of_blendful(cmd.modelV2) for cmd in old)
    # and the other way round: clean statements kept from before do not cover a process that now runs Blendful
    proofs = CommandProofs()
    proofs.add(statement(command(frame=7)).modelDataV2SP)
    after = command(frame=8)
    assert not proofs.free_of_blendful(after.modelV2)
    proofs.add(statement(after, blendful_history=True).modelDataV2SP)
    assert not proofs.free_of_blendful(after.modelV2)

  def test_a_message_that_cannot_be_read_is_ignored(self):
    proofs = CommandProofs()
    cmd = command(frame=2)
    proofs.add(statement(cmd).modelDataV2SP)
    for junk in (None, object(), messaging.new_message('modelV2').modelV2, "modelDataV2SP"):
      proofs.add(junk)
    assert proofs.free_of_blendful(cmd.modelV2)
    for junk in (None, object(), messaging.new_message('modelDataV2SP').modelDataV2SP):
      assert not proofs.free_of_blendful(junk)
