"""Offline checks for the coordinated replay verifier. No vehicle, network or Panda input."""
import os
import tempfile
import unittest
from functools import partial
from pathlib import Path
from struct import pack
from unittest.mock import patch

from opendbc.car import structs
from openpilot.cereal import log
from openpilot.selfdrive.test.process_replay import rivian_producers as rp
from openpilot.sunnypilot.selfdrive.controls.lib.nnlc import helpers


class TestReplayModel(unittest.TestCase):
  def test_real_matcher_is_independent_of_directory_order(self):
    directory = helpers.TORQUE_NN_MODEL_PATH
    names = os.listdir(directory)
    cp = structs.CarParams(carFingerprint="RIVIAN_R1")
    for order in (sorted(names), sorted(names, reverse=True)):
      def listing(path, entries=order):
        self.assertEqual(path, directory)
        return entries

      with patch.object(os, "listdir", partial(rp.ordered_models, listing)):
        self.assertEqual(os.listdir(directory), sorted(names))
        self.assertEqual(helpers.get_nn_model_path(cp), (str(Path(rp.BASEDIR) / rp.MODEL), rp.MODEL.stem, False))

  def test_digest_across_checkout_roots(self):
    model = Path(rp.BASEDIR) / rp.MODEL
    encodings = []
    with tempfile.TemporaryDirectory() as tmp:
      for name in ("a", "much-longer-checkout-root"):
        root = Path(tmp).resolve() / name
        path = root / rp.MODEL
        path.parent.mkdir(parents=True)
        path.write_bytes(model.read_bytes())
        event = log.Event.new_message(valid=True, logMonoTime=42)
        nn = event.init("carParamsSP").neuralNetworkLateralControl
        nn.model.name, nn.model.path, nn.fuzzyFingerprint = rp.MODEL.stem, str(path), True
        with patch.object(rp, "BASEDIR", str(root)):
          rp.check_model_digest(event.as_reader())
          encodings.append(rp.digest_bytes(event.as_reader()))
          path.write_bytes(b"altered")
          with self.assertRaisesRegex(ValueError, "unexpected model content"):
            rp.digest_bytes(event.as_reader())
          path.unlink()
          with self.assertRaises(FileNotFoundError):
            rp.digest_bytes(event.as_reader())
          path.symlink_to(model)
          with self.assertRaisesRegex(ValueError, "unexpected model path"):
            rp.digest_bytes(event.as_reader())
    self.assertEqual(encodings[0], encodings[1])


class TestSteeringPairs(unittest.TestCase):
  @staticmethod
  def row(stamp, params=None):
    row = {}
    for name, delay in (("carState", -4), ("selfdriveState", 0), ("carControl", 1), ("carControlSP", 1)):
      event = log.Event.new_message(logMonoTime=stamp + delay * rp.MS)
      event.init(name)
      if name == "carControlSP" and params is not None:
        event.carControlSP.params = params
      row[name] = event.as_reader()
    return row

  @staticmethod
  def pair(stamp, previous, start, state):
    return {"key": "RivianSteeringPair", "type": "bytes", "value": pack(">QQQQ", stamp, previous, start, state)}

  def test_exact_parameters_only_while_active(self):
    stamp = 10 * rp.MS
    pair = self.pair(stamp, 0, stamp, stamp - 4 * rp.MS)
    rp.idle(self.row(stamp))
    with self.assertRaisesRegex(ValueError, "unexpected idle"):
      rp.idle(self.row(stamp, [pair]))
    for params in (None, [], [pair, pair], [pair | {"key": "RivianBrakePair"}], [pair | {"type": "time"}],
                   [pair | {"value": bytes(31)}], [pair | {"valueDEPRECATED": "extra"}]):
      with self.subTest(params=params), self.assertRaisesRegex(ValueError, "RivianSteeringPair at cycle 0"):
        rp.check_steering_pairs([self.row(stamp, params)], 0)

  def test_every_timestamp_in_the_chain(self):
    stamps = [10 * rp.MS, 19 * rp.MS, 30 * rp.MS]
    rows = [self.row(5 * rp.MS)]
    for i, stamp in enumerate(stamps):
      times = [stamp, stamps[i - 1] if i else 0, stamps[0], stamp - 4 * rp.MS]
      rows.append(self.row(stamp, [self.pair(*times)]))
      for field in range(4):
        broken = times.copy()
        broken[field] += 1
        changed = self.row(stamp, [self.pair(*broken)])
        with self.subTest(i=i, field=field), self.assertRaisesRegex(ValueError, f"broken RivianSteeringPair at cycle {i + 1}"):
          rp.check_steering_pairs([*rows[:-1], changed], 1)
    rp.check_steering_pairs(rows, 1)


class TestReplayOrdering(unittest.TestCase):
  def test_only_matching_triggers_can_consume_the_stage(self):
    trace = []
    trigger = log.Event.new_message(logMonoTime=1)
    trigger.init("can", 0)
    packet = trigger.as_reader()
    current = packet
    for name, (delay, services) in rp.STAGES.items():
      batch = {}
      for service in sorted(services):
        output = log.Event.new_message(logMonoTime=current.logMonoTime + delay * rp.MS)
        output.init(service)
        batch[service] = output.as_reader()
      trace.append((current, list(batch.values())))
      if name != "selfdriveState":
        current = batch["carState" if name == "can" else "selfdriveState"]

    self.assertEqual(len(list(rp.cycles([packet], trace))), 1)
    for i, (msg, outputs) in enumerate(trace):
      changed = trace.copy()
      changed[i] = (msg.as_builder().as_reader(), outputs)
      with self.assertRaisesRegex(ValueError, "trigger substitution"):
        list(rp.cycles([packet], changed))
      with self.assertRaisesRegex(ValueError, "missing or duplicate"):
        rp.check_step(msg, [*outputs, outputs[0]])
      for delta in (-1, 1):
        mistimed = outputs[0].as_builder()
        mistimed.logMonoTime += delta
        with self.assertRaisesRegex(ValueError, "deferred output"):
          rp.check_step(msg, [mistimed.as_reader(), *outputs[1:]])
