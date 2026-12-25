"""Check the legacy comparison adapter in memory. No constructed messages go to a process."""
import hashlib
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

  def test_only_insert_sp_and_keep_both_startup_polls(self):
    inputs = replay.rivian_controls_inputs(self.recorded, self.produced)
    expected = [self.recorded[0], self.produced[2], *self.recorded[1:5], self.produced[-1], self.last]
    for original, delivered in zip(expected, inputs, strict=True):
      self.assertIs(original, delivered)

  def test_reject_bad_steps(self):
    p = self.produced
    for malformed in ([], p[:-2], p[:-1], p[1:], p + p[-2:], p[:3] + p[:3], p[3:] + p[:3],
                      p[:3] + [p[2]] + p[3:], p[:2] + p[3:],
                      p[:3] + [message("selfdriveState", 24_000_001), message("selfdriveStateSP", 24_000_001)],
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
    for field, value in (("sendButton", "increase"), ("state", "holding"), ("vTarget", 1.0), ("vTarget", float("nan"))):
      msg = self.produced[-1].as_builder()
      setattr(msg.selfdriveStateSP.intelligentCruiseButtonManagement, field, value)
      with self.assertRaisesRegex(ValueError, "authority"):
        replay.rivian_controls_inputs(self.recorded, self.produced[:-1] + [msg.as_reader()])
    for field in ("buttonsPressed", "buttonsReleaseToggle"):
      msg = self.produced[-1].as_builder()
      setattr(msg.selfdriveStateSP, field, 1)
      with self.assertRaisesRegex(ValueError, "authority"):
        replay.rivian_controls_inputs(self.recorded, self.produced[:-1] + [msg.as_reader()])

  def test_reject_partial_sp_even_when_missing_fields_default_to_neutral(self):
    for field in ("mads", "intelligentCruiseButtonManagement"):
      msg = messaging.new_message("selfdriveStateSP", valid=True, logMonoTime=24_000_000)
      msg.selfdriveStateSP.init(field)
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

  def test_startup_delta_boundaries_and_later_engagement(self):
    recorded, produced = self.recorded.copy(), self.produced.copy()
    changes = {}
    for i in range(2, 1330):
      stamp = 14_000_000 + i * 10_000_000
      off = message("selfdriveState", stamp)
      on = off.as_builder()
      on.selfdriveState.state = "enabled" if i < 1328 else "overriding"
      on.selfdriveState.active = on.selfdriveState.enabled = True
      engaged = on.as_reader()
      old = engaged if 99 <= i < 648 or i >= 1328 else off
      new = engaged if i >= 1328 else off
      recorded.extend([message("carState", stamp - 4_000_000), old])
      produced.extend([new, message("selfdriveStateSP", stamp)])
      if i in (98, 99, 647, 648, 1327, 1328):
        changes[i] = (len(recorded) - 1, len(produced) - 2, off, engaged)

    inputs = replay.rivian_controls_inputs(recorded, produced)
    polls = [m for m in inputs if m.which() == "selfdriveState"]
    self.assertEqual([i for i, m in enumerate(polls) if m.selfdriveState.enabled], [*range(100, 649), 1329, 1330])
    for i, (r, p, off, engaged) in changes.items():
      for stream, index in ((recorded, r), (produced, p)):
        with self.subTest(step=i, recorded=stream is recorded):
          original = stream[index]
          stream[index] = off if original is engaged else engaged
          with self.assertRaisesRegex(ValueError, f"(engagement|disagreement) at {i}$"):
            replay.rivian_controls_inputs(recorded, produced)
          stream[index] = original

  def test_isolated_configs_and_comparison(self):
    cfg = next(c for c in replay.CONFIGS if c.proc_name == "controlsd")
    messages = [self.recorded[0]] * 6000
    with patch.object(replay, "replay_process", side_effect=[self.produced, []]) as run, \
         patch.object(replay, "rivian_controls_inputs", return_value=self.recorded) as supplement:
      replay.replay_rivian_controls(cfg, messages)
      producer, controls = [call.args[0] for call in run.call_args_list]
      supplement.assert_called_once_with(messages, self.produced)
      self.assertEqual(producer.proc_name, "selfdrived")
      self.assertFalse(producer.should_recv_callback(self.first, producer, 1))
      self.assertTrue("selfdriveStateSP" in producer.subs)
      self.assertNotIn("selfdriveStateSP", replay.get_process_config("selfdrived").subs)
      self.assertEqual(controls.pubs, cfg.pubs + ["selfdriveStateSP"])
      self.assertEqual(controls.main_pub, "selfdriveState")
      self.assertEqual(controls.subs, cfg.subs)
      self.assertIs(run.call_args.args[1], self.recorded)

  def run_comparison(self, data=b"fixture", update_refs=False):
    args = SimpleNamespace(ignore_fields=[], ignore_msgs=[], update_refs=update_refs)
    cfg = replay.get_process_config("controlsd")
    with patch.object(replay, "RIVIAN_RLOG_SHA256", hashlib.sha256(b"fixture").hexdigest()), patch.object(replay, "LogReader") as reader:
      reader.from_bytes.return_value = self.recorded + self.recorded[-2:] * 5998
      return replay.run_test_process((replay.RIVIAN_SEGMENT, cfg, args, "out", "ref", data))[2:]

  def test_reject_changed_recording_before_replay(self):
    with patch.object(replay, "save_log") as save, patch.object(replay, "replay_process") as run:
      result, diff = self.run_comparison(b"changed")
      self.assertRegex(result, "unexpected Rivian comparison recording")
      self.assertEqual(result, diff)
      with self.assertRaisesRegex(ValueError, "recording"):
        self.run_comparison(b"changed", update_refs=True)
      save.assert_not_called()
      run.assert_not_called()

  def test_errors_reach_both_reports(self):
    for reason, effects in (("producer failure", [RuntimeError("producer failure")]),
                            ("controls failure", [self.produced, RuntimeError("controls failure")]),
                            ("enough valid messages", [self.produced, [message("carControl", 1, False)]])):
      with patch.object(replay, "save_log") as save, patch.object(replay, "rivian_controls_inputs", return_value=self.recorded), \
           patch.object(replay, "replay_process", side_effect=effects):
        result, diff = self.run_comparison()
        self.assertRegex(result, reason)
        self.assertEqual(result, diff)
        save.assert_not_called()

  def test_bad_sp_stops_before_controls(self):
    missing = self.produced[:2] + self.produced[3:]
    with patch.object(replay, "save_log") as save, patch.object(replay, "replay_process", return_value=missing) as run:
      result, diff = self.run_comparison()
      self.assertRegex(result, "missing or duplicate Rivian selfdrived output at 0")
      self.assertEqual(result, diff)
      run.assert_called_once()
      save.assert_not_called()

  def test_comparison_and_reporting_errors(self):
    outputs = [message(name, 1) for name in replay.get_process_config("controlsd").subs]
    for target in ("compare_logs", "diff_process"):
      with patch.object(replay, "save_log"), patch.object(replay, "replay_rivian_controls", return_value=outputs), \
           patch.object(replay, "compare_logs", return_value=[]), patch.object(replay, target, side_effect=RuntimeError(target)):
        result, diff = self.run_comparison()
        self.assertRegex(result, target)
        self.assertEqual(result, diff)

  def test_only_rivian_controlsd_uses_supplement(self):
    for proc, brand in (("controlsd", "HYUNDAI"), ("card", "RIVIAN"), ("controlsd", "RIVIAN")):
      cfg = replay.get_process_config(proc)
      special_case = proc == "controlsd" and brand == "RIVIAN"
      outputs = [SimpleNamespace(which=lambda name=name: name, valid=True) for name in cfg.subs]
      with patch.object(replay, "replay_rivian_controls", return_value=outputs) as special, \
           patch.object(replay, "replay_process", return_value=outputs) as standard, patch.object(replay, "compare_logs") as compare:
        replay.test_process(cfg, [], dict(replay.segments)[brand], [], "out", ["field"], ["msg"])
        self.assertEqual(special.called, special_case)
        self.assertEqual(standard.called, not special_case)
        compare.assert_called_once_with([], outputs, ["field"] + cfg.ignore, ["msg"], cfg.tolerance)
        outputs[0].valid = False
        failure, _ = replay.test_process(cfg, [], dict(replay.segments)[brand], [], "out")
        self.assertRegex(failure, "enough valid messages")
        compare.assert_called_once()
