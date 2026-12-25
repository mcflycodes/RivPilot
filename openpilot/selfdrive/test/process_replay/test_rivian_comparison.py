"""Check the legacy comparison adapter in memory. No constructed messages go to a process."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from openpilot.cereal import messaging
from openpilot.selfdrive.test.process_replay import test_processes as replay


def message(name, stamp, valid=True):
  msg = messaging.new_message(name, 0 if name == "onroadEvents" else None, valid=valid, logMonoTime=stamp)
  if name == "selfdriveStateSP":
    msg.selfdriveStateSP.init("mads")
    msg.selfdriveStateSP.init("intelligentCruiseButtonManagement")
  return msg.as_reader()


class TestRivianComparison(unittest.TestCase):
  def setUp(self):
    self.first = message("selfdriveState", 14_000_000)
    self.echo = message("selfdriveState", 14_000_000)
    self.last = message("selfdriveState", 24_000_000)
    self.recorded = [message("carState", 10_000_000, False), self.first, message("onroadEvents", 14_000_000),
                     self.echo, message("carState", 20_000_000), self.last]
    self.produced = [message("selfdriveState", 14_000_000), message("onroadEvents", 14_000_000), message("selfdriveStateSP", 14_000_000),
                     message("selfdriveState", 24_000_000), message("selfdriveStateSP", 24_000_000)]

  def test_pairs_keep_both_startup_polls_and_one_sp_per_step(self):
    inputs = replay.rivian_controls_inputs(self.recorded, self.produced)
    state, events, sp, next_state, next_sp = self.produced
    expected = [self.recorded[0], sp, state, events, self.echo, self.recorded[4], next_sp, next_state]
    for original, delivered in zip(expected, inputs, strict=True):
      self.assertIs(original, delivered)

  def test_reject_bad_steps(self):
    p = self.produced
    for malformed in ([], p[:-2], p[:-1], p[1:], p + p[-2:], p[:3] + p[:3], p[3:] + p[:3],
                      p + [p[-1]], p[:3] + [p[2], p[3]], p[:-1] + [p[2]],
                      p[:-1] + [message("selfdriveStateSP", 24_000_000, False)],
                      p[:-1] + [message("selfdriveStateSP", 24_000_001)],
                      p[:-1] + [message("selfdriveStateSP", 23_999_999)],
                      p[:-2] + [message("selfdriveState", 24_000_000, False), p[-1]]):
      with self.assertRaises(ValueError):
        replay.rivian_controls_inputs(self.recorded, malformed)

  def test_reject_bad_recording(self):
    r = self.recorded
    for malformed in (r[1:], r[:-1], r + [self.produced[-1]], r[:3] + r[4:],
                      r[:-1] + [message("selfdriveState", 24_000_001)],
                      r[:-1] + [message("selfdriveState", 24_000_000, False)],
                      r[:-2] + [message("carState", 20_000_001), self.last],
                      r[:3] + [message("selfdriveState", 14_000_001)] + r[4:]):
      with self.assertRaises(ValueError):
        replay.rivian_controls_inputs(malformed, self.produced)

  def test_reject_authority(self):
    for field, value in (("active", True), ("enabled", True), ("available", True), ("state", "paused")):
      msg = self.produced[-1].as_builder()
      setattr(msg.selfdriveStateSP.mads, field, value)
      with self.assertRaisesRegex(ValueError, "authority"):
        replay.rivian_controls_inputs(self.recorded, self.produced[:-1] + [msg.as_reader()])
    msg = self.produced[-1].as_builder()
    msg.selfdriveStateSP.intelligentCruiseButtonManagement.sendButton = "increase"
    with self.assertRaisesRegex(ValueError, "authority"):
      replay.rivian_controls_inputs(self.recorded, self.produced[:-1] + [msg.as_reader()])
    msg = messaging.new_message("selfdriveStateSP", valid=True, logMonoTime=24_000_000)
    with self.assertRaisesRegex(ValueError, "incomplete"):
      replay.rivian_controls_inputs(self.recorded, self.produced[:-1] + [msg.as_reader()])

  def test_startup_echo_must_match_every_field(self):
    changed = self.first.as_builder()
    changed.selfdriveState.engageable = True
    with self.assertRaisesRegex(ValueError, "echo"):
      replay.rivian_controls_inputs(self.recorded, [changed.as_reader(), *self.produced[1:]])

  def test_reject_unexpected_disagreement(self):
    for field, value in (("enabled", True), ("active", True), ("state", "softDisabling"),
                         ("personality", "standard"), ("alertHudVisual", "steerRequired")):
      msg = self.last.as_builder()
      setattr(msg.selfdriveState, field, value)
      with self.assertRaisesRegex(ValueError, "disagreement"):
        replay.rivian_controls_inputs(self.recorded, self.produced[:-2] + [msg.as_reader(), self.produced[-1]])

  def test_legacy_startup_must_be_rejected_by_the_producer(self):
    recorded, produced = self.recorded.copy(), self.produced.copy()
    for i in range(2, 100):
      stamp = 14_000_000 + i * 10_000_000
      state = message("selfdriveState", stamp)
      recorded.extend([message("carState", stamp - 4_000_000), state])
      produced.extend([state, message("selfdriveStateSP", stamp)])
    with self.assertRaisesRegex(ValueError, "startup engagement"):
      replay.rivian_controls_inputs(recorded, produced)
    legacy = recorded[-1].as_builder()
    legacy.selfdriveState.state = "enabled"
    legacy.selfdriveState.active = legacy.selfdriveState.enabled = True
    recorded[-1] = legacy.as_reader()
    self.assertIs(replay.rivian_controls_inputs(recorded, produced)[-1], produced[-2])
    produced[-2] = recorded[-1]
    with self.assertRaisesRegex(ValueError, "startup engagement"):
      replay.rivian_controls_inputs(recorded, produced)

  def test_isolated_configs_and_comparison(self):
    cfg = next(c for c in replay.CONFIGS if c.proc_name == "controlsd")
    messages = [self.recorded[0]] * 6000
    with patch.object(replay, "replay_process", side_effect=[self.produced, []]) as run, \
         patch.object(replay, "rivian_controls_inputs", return_value=self.recorded) as pair:
      replay.replay_rivian_controls(cfg, messages)
      producer, controls = [call.args[0] for call in run.call_args_list]
      pair.assert_called_once_with(messages, self.produced)
      self.assertEqual(producer.proc_name, "selfdrived")
      self.assertFalse(producer.should_recv_callback(self.first, producer, 1))
      self.assertTrue("selfdriveStateSP" in producer.subs)
      self.assertNotIn("selfdriveStateSP", replay.get_process_config("selfdrived").subs)
      self.assertEqual(controls.pubs, cfg.pubs + ["selfdriveStateSP"])
      self.assertEqual(controls.main_pub, "selfdriveState")
      self.assertEqual(controls.subs, cfg.subs)
      self.assertIs(run.call_args.args[1], self.recorded)

  def test_errors_reach_both_reports(self):
    args = SimpleNamespace(ignore_fields=[], ignore_msgs=[], update_refs=False)
    cfg = replay.get_process_config("controlsd")
    with patch.object(replay, "LogReader") as reader, patch.object(replay, "save_log") as save, \
         patch.object(replay, "replay_process", side_effect=RuntimeError("producer failure")):
      reader.from_bytes.return_value = [self.recorded[0]] * 6000
      _, _, result, diff = replay.run_test_process((replay.RIVIAN_SEGMENT, cfg, args, "out", "ref", b""))
      self.assertRegex(result, "producer failure")
      self.assertEqual(result, diff)
      save.assert_not_called()

  def test_only_rivian_controlsd_uses_pairs(self):
    for proc, brand in (("controlsd", "HYUNDAI"), ("card", "RIVIAN"), ("controlsd", "RIVIAN")):
      cfg = replay.get_process_config(proc)
      paired = proc == "controlsd" and brand == "RIVIAN"
      outputs = [SimpleNamespace(which=lambda name=name: name, valid=True) for name in cfg.subs]
      with patch.object(replay, "replay_rivian_controls", return_value=outputs) as special, \
           patch.object(replay, "replay_process", return_value=outputs) as standard, patch.object(replay, "compare_logs") as compare:
        replay.test_process(cfg, [], dict(replay.segments)[brand], [], "out", ["field"], ["msg"])
        self.assertEqual(special.called, paired)
        self.assertEqual(standard.called, not paired)
        compare.assert_called_once_with([], outputs, ["field"] + cfg.ignore, ["msg"], cfg.tolerance)
        outputs[0].valid = False
        failure, _ = replay.test_process(cfg, [], dict(replay.segments)[brand], [], "out")
        self.assertRegex(failure, "enough valid messages")
        compare.assert_called_once()
