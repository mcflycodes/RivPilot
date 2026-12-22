"""Regressions from the twentieth review of the offline JetLink bench. A saved record of the loopback stand-in gives
the stand-in's own size, as the live handshake is held to; and a saved frame that got no reply has the time it was
sent and the measured wait, or its record makes no timing, lost-link or handover claim, in a comparison that is
refused as in one that is not.

Every fixture is offline: records built in memory, and outputs files the bench's own stand-in wrote in this process,
copied with their saved times changed. No server of any kind is involved."""
import dataclasses
import json
import tempfile
import types
from pathlib import Path
from typing import Any
from unittest import mock

from tools.rivpilot.jetlink_bench import backends, cli, compare, pins, runner, timing
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_NBYTES, SYNTHETIC_SHA256, BackendError, LinkBackend
from tools.rivpilot.tests import test_jetlink_bench as base
from tools.rivpilot.tests.test_jetlink_bench import Case, FakeClock
from tools.rivpilot.tests.test_jetlink_bench_review3 import quiet_main
from tools.rivpilot.tests.test_jetlink_bench_review5 import rewritten

THRESHOLDS = timing.Thresholds.from_pins(pins.load())
NAN = float('nan')
SENT, WAITED = timing.TIME_COLUMNS.index('sent_s'), timing.TIME_COLUMNS.index('waited_ms')
LATENCY, FROM_SLOT = timing.TIME_COLUMNS.index('latency_ms'), timing.TIME_COLUMNS.index('slot_latency_ms')
UNTIMED = 'got no reply and does not have the time it was sent and how long was waited'


class TestASavedStandInIsTheStandInsSize(Case):
  # the size a record of the loopback stand-in gives for its model, and whether it is the stand-in's
  SIZES = (
    (SYNTHETIC_NBYTES, True),
    (1000, False),            # what a fixture of this suite carried, copied from a real server's record
    (2, False),
    (0, False),
    (766137037, False),       # a real model's
    (True, False),            # equal to 1 and no size
    (1.0, False),
    ('1', False),
    (None, False),
  )

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()

  def record(self, nbytes: Any, **backend: Any) -> dict:
    served = {**base.SERVER_INFO, 'backend': backends.STAND_IN_BACKEND, 'checkpoint': backends.STAND_IN_CHECKPOINT, 'stand_in': True,
              'sha256': SYNTHETIC_SHA256, 'requested_sha256': SYNTHETIC_SHA256, 'nbytes': nbytes, **backend}
    return self.helper.run_data(self.helper.outputs.copy(), name='synthetic', model={'synthetic': SYNTHETIC_SHA256}, verification=compare.STAND_IN,
                                backend=served)

  def test_a_saved_loopback_record_by_the_size_it_gives(self):
    for nbytes, good in self.SIZES:
      problems = compare.provenance(self.record(nbytes))
      result = compare.parity(self.record(nbytes), self.record(nbytes))
      if good:
        self.assertEqual(problems, [], nbytes)
        self.assertTrue(result['passed'], (nbytes, result['problems']))
        continue
      self.assertTrue(problems, nbytes)
      self.assertEqual((result['passed'], result['outcome'], result['frames_compared']), (False, 'refused', 0), nbytes)
      # and with the true record on the other side
      self.assertFalse(compare.parity(self.record(SYNTHETIC_NBYTES), self.record(nbytes))['passed'], nbytes)
    said = ' '.join(compare.provenance(self.record(1000)))
    self.assert_in(f"the stand-in's synthetic model is {SYNTHETIC_NBYTES} in size, and the server's spec says 1000", said)

  def test_the_live_handshake_is_held_to_the_same(self):
    pinned = pins.load()['jetlink']
    check: Any = LinkBackend.declaration_problem   # given sizes of whatever type a record might carry
    for nbytes, good in self.SIZES:
      spec = types.SimpleNamespace(sha256=SYNTHETIC_SHA256, nbytes=nbytes, checkpoint=backends.STAND_IN_CHECKPOINT)
      try:
        problem = check({'backend': backends.STAND_IN_BACKEND}, spec, SYNTHETIC_SHA256, nbytes, True, pinned)
      except (TypeError, ValueError):
        problem = 'not a size'
      self.assertEqual(problem is None, good, (nbytes, problem))

  def test_the_stand_in_is_not_asked_for_at_another_size(self):
    with mock.patch.object(backends, 'import_jetlink', side_effect=AssertionError('nothing is loaded or reached for it')):
      for nbytes in (1000, 2):
        with self.assertRaises(BackendError) as refused:
          LinkBackend('127.0.0.1', 5599, SYNTHETIC_SHA256, nbytes, None, stand_in=True)
        self.assert_in('the stand-in serves only the synthetic model', str(refused.exception))

  def test_a_real_servers_record_is_held_to_no_such_size(self):
    run = self.helper.run_data(self.helper.outputs.copy(), backend=dict(base.SERVER_INFO), verification=compare.REPORTED_BY_SERVER)
    spec = types.SimpleNamespace(sha256='a' * 64, nbytes=1000, checkpoint='unit')
    self.assertIsNone(LinkBackend.declaration_problem({'backend': 'coreml'}, spec, 'a' * 64, 1000, False, pins.load()['jetlink']))
    self.assertEqual(compare._server_problems(dict(base.SERVER_INFO), pins.load()['jetlink']), [])
    self.assertEqual(compare.provenance(run), [])

  def test_the_stand_in_in_this_process_states_no_size_and_is_read_as_before(self):
    run = self.helper.run_data(self.helper.outputs.copy(), name='synthetic', model={'synthetic': SYNTHETIC_SHA256}, verification=compare.STAND_IN,
                               backend=dict(base.STAND_IN_INFO))
    self.assertEqual(compare.provenance(run), [])


def frames(waited_ms: float | None, sent: bool = True, n: int = 30, at: int = 12, **changes: Any) -> list[timing.Frame]:
  """A run at the comma's rate, each frame sent at its slot and answered 10 ms later, but for the frame at `at`, which
  got no reply. With no later frame to be late for (`at` the last), any wait can be given it."""
  made = [timing.Frame(i, 100 + i, timing.OK, i * 0.05, i * 0.05, 10.0, slot_latency_ms=10.0) for i in range(n)]
  made[at] = dataclasses.replace(made[at], status=timing.MISSING, latency_ms=None, slot_latency_ms=None, waited_ms=waited_ms,
                                 sent_s=made[at].sent_s if sent else None, **changes)
  return made


class TestASavedMissingReplyHasItsSendAndItsWait(Case):
  """A frame saved as having no reply, with no wait recorded, was taken as out for the lost-link time, and with no
  send time was held to nothing: either way its record made handover claims, in a refused comparison's report too."""
  # the wait recorded for the unanswered last frame of a run, and the rule a comma would have handed back by
  WAITS = (
    (50.0, 'proving'),
    (199.0, 'proving'),
    (199.999, 'proving'),
    (199.9999995, 'lost'),     # within the microsecond the loop's clock is read to
    (200.0, 'lost'),
    (200.001, 'lost'),
    (201.0, 'lost'),
    (60000.0, 'lost'),
  )
  # what a frame with no reply is saved with, beside its slot, and whether that is what the loop writes
  ROWS = (
    ({}, True),
    ({'waited_ms': None}, False),
    ({'sent_s': None}, False),
    ({'sent_s': None, 'waited_ms': None}, False),
    ({'latency_ms': 10.0, 'waited_ms': None}, False),
    ({'latency_ms': 10.0}, False),
    ({'slot_latency_ms': 10.0}, False),
  )

  def test_a_measured_wait_is_a_lost_link_from_the_lost_link_time_on(self):
    self.assertEqual(THRESHOLDS.lost_s, 0.2)
    for waited, rule in self.WAITS:
      run = frames(waited, n=13)
      self.assertIs(timing.link_lost(run[12], THRESHOLDS), rule == 'lost', waited)
      account = json.loads(json.dumps(timing.account(run, THRESHOLDS)))
      self.assertEqual([(e['index'], e['rule']) for e in account['handovers']], [(12, rule)], waited)
      self.assertEqual(timing.account_problems(account, run), [], waited)
      self.assertIs(account['would_hold_big_model'], False)

  def test_each_form_of_row_is_the_loops_or_is_refused(self):
    for changes, written in self.ROWS:
      run = frames(50.0, n=13)
      run[12] = dataclasses.replace(run[12], **changes)
      account = json.loads(json.dumps(timing.account(run, THRESHOLDS)))   # the account such frames give, as an edited file would carry it
      problems = timing.account_problems(account, run)
      if written:
        self.assertEqual(problems, [], changes)
      else:
        self.assertEqual(len(problems), 1, (changes, problems))
        self.assert_in(f"frame 12 {UNTIMED}", problems[0])

  def test_other_frames_are_held_as_before(self):
    for status in (timing.SKIPPED, timing.OK, timing.LATE):
      run = [timing.Frame(i, 100 + i, timing.OK, i * 0.05, i * 0.05, 10.0, slot_latency_ms=10.0) for i in range(13)]
      if status == timing.SKIPPED:
        run[12] = timing.Frame(12, 112, timing.SKIPPED, 0.6)
      elif status == timing.LATE:
        run[12] = dataclasses.replace(run[12], status=timing.LATE, latency_ms=47.0, slot_latency_ms=47.0)
      self.assertEqual(timing.account_problems(json.loads(json.dumps(timing.account(run, THRESHOLDS))), run), [], status)


class TestTheWriterAndTheReaderOfAMissingReply(Case):
  def setUp(self):
    self.directory = tempfile.TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    self.d = Path(self.directory.name)

  def written(self, hold: str, name: str | None = None) -> Path:
    """An outputs file of a paced stand-in run whose thirteenth frame got no reply in `hold` seconds: what the loop
    writes. The run is on a clock that moves only when something sleeps, so the wait is the hold to the microsecond
    whatever else the machine is doing."""
    real, real_run, clock, path = cli.SyntheticBackend, runner.run, FakeClock(), self.d / (name or f"hold-{hold}.npz")

    def run(*args: Any, **kwargs: Any) -> Any:
      return real_run(*args, clock=clock, sleep=clock.sleep, **kwargs)
    with mock.patch.object(cli, 'SyntheticBackend', lambda latency_ms: real(lambda i: 1.0, {12: 'missing'}, sleep=clock.sleep)), \
         mock.patch.object(runner, 'run', run):
      code, said = quiet_main('bench', '--backend', 'synthetic', '--rate', '20', '--n', '30', '--warmup', '5', '--hold', hold, '--save-outputs', str(path))
    self.assertEqual(code, 1, said)   # rejected for the frame with no reply, and written all the same
    return path

  def changed(self, source: Path, name: str, **columns: float) -> Path:
    """A copy with the unanswered frame's saved times changed, and the account those times give written with it."""
    def change(arrays: dict, meta: dict) -> None:
      times = arrays['times'].copy()
      for column, value in columns.items():
        times[12, timing.TIME_COLUMNS.index(column)] = value
      arrays['times'] = times
      made = timing.from_arrays(arrays['index'], arrays['frame_id'], arrays['status'].astype(str), times)
      meta['timing'] = json.loads(json.dumps(timing.account(made, THRESHOLDS)))
    return rewritten(source, self.d / name, change)

  def test_the_loop_writes_the_send_and_the_wait_and_they_decide_the_rule(self):
    for hold, rule in (('0.05', 'proving'), ('0.199', 'proving'), ('0.199999', 'proving'), ('0.2', 'lost'), ('0.200001', 'lost'), ('0.201', 'lost')):
      run = compare.load_outputs(self.written(hold))
      row = run['frame_times'][12]
      self.assertEqual(run['status'][12], timing.MISSING)
      self.assertFalse(row[SENT] != row[SENT] or row[WAITED] != row[WAITED], (hold, row))   # neither is absent
      self.assertTrue(row[LATENCY] != row[LATENCY] and row[FROM_SLOT] != row[FROM_SLOT], (hold, row))
      self.assertEqual(timing.whole_us(row[WAITED]), round(float(hold) * 1e6))
      account = compare.timing_account(run)
      self.assertIs(account['available'], True, (hold, account.get('reason')))
      self.assertEqual([(e['index'], e['rule']) for e in account['handovers']], [(12, rule)], hold)
      self.assertEqual(compare.evidence(run)['hold_claim'], {'available': True, 'would_hold_big_model': False})

  def test_a_saved_file_without_either_claims_nothing_even_in_a_refused_comparison(self):
    source = self.written('0.05')
    whole = compare.load_outputs(source)
    for name, columns in (('no-wait', {'waited_ms': NAN}), ('no-send', {'sent_s': NAN}), ('neither', {'sent_s': NAN, 'waited_ms': NAN}),
                          ('a-reply-time', {'latency_ms': 10.0})):
      run = compare.load_outputs(self.changed(source, f"{name}.npz", **columns))
      account = compare.timing_account(run)
      self.assertEqual((account['available'], account['handovers'], account['would_hold_big_model'], account['counts']), (False, None, None, None), name)
      self.assert_in(f"frame 12 {UNTIMED}", account['reason'])
      mine = compare.evidence(run)
      self.assertEqual((mine['hold_claim'], mine['cadence_claim'], mine['timing']['available']),
                       ({'available': False, 'would_hold_big_model': None}, {'available': False, 'cadence_kept': None}, False), name)
      for a, b in ((run, run), (whole, run), (run, whole)):
        result = compare.parity(a, b)
        self.assertEqual((result['passed'], result['outcome']), (False, 'refused'), name)
        self.assertFalse(result['timing_available_on_both_sides'])
        for side, record in (('a', a), ('b', b)):
          if record is run:
            self.assertEqual((result['timing'][side]['available'], result['timing'][side]['handovers']), (False, None), (name, side))
            self.assertEqual(result['evidence'][side]['hold_claim'], {'available': False, 'would_hold_big_model': None})
      self.assert_in(UNTIMED, ' '.join(compare.provenance(run)))

  def test_the_command_says_so_and_claims_nothing(self):
    source = self.written('0.05')
    path = self.changed(source, 'no-wait.npz', waited_ms=NAN)
    out = self.d / 'compared.json'
    _code, said = quiet_main('compare', str(path), '--against', str(source), '--out', str(out))
    report = json.loads(out.read_text())
    self.assertEqual(report['parity']['outcome'], 'refused', said)
    self.assertEqual((report['timing']['available'], report['timing']['handovers'], report['evidence']['hold_claim']),
                     (False, None, {'available': False, 'would_hold_big_model': None}))
    self.assert_in(UNTIMED, report['timing']['reason'])

  def test_the_file_as_written_keeps_its_claims(self):
    source = self.written('0.05')
    run = compare.load_outputs(source)
    result = compare.parity(run, compare.load_outputs(source))
    # refused for the frame with no reply, as before; what its times show is still said, since they are all there
    self.assertEqual((result['outcome'], result['timing_available_on_both_sides']), ('refused', True))
    self.assertEqual([(e['index'], e['rule']) for e in result['timing']['a']['handovers']], [(12, 'proving')])


if __name__ == '__main__':
  import unittest
  unittest.main()
