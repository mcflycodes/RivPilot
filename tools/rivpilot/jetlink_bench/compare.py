"""Compare a run's outputs with another run's (parity between backends) or with what the car's model logged.

An outputs file says what it answers: the identity of the inputs it was sent (every frame id, packed float and
camera byte), the model files, the layout, the code that ran, and each frame's status. A comparison is only made
between files that answer the same inputs with the same model and layout, and only when every frame was answered
validly in both. Anything else is reported as a problem, not averaged around: agreement over the one frame two
unrelated runs happen to share is not parity.
"""
import dataclasses
import json
import re
import types
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from tools.rivpilot.jetlink_bench import pins, private, runner, timing
from tools.rivpilot.jetlink_bench.backends import STAND_IN_BACKEND, SYNTHETIC_LAYOUT, SYNTHETIC_SHA256, Layout, LinkBackend, pinned_layout, reserved_checkpoint
from tools.rivpilot.jetlink_bench.pack import PACKED_FIELDS, Pack, action_time_problems, packed_problems

FORMAT = 6          # what this tool writes: outputs with the times of their frames and, from a pack, the identity of its log
READABLE = (5, 6)   # what it reads. Format 5 has neither: it is compared for parity, and makes no claim that needs them
PLAN_WIDTH, PLAN_STEPS = 15, 33
POSITION_X, VELOCITY_X, ACCELERATION_X = 0, 3, 6
T_IDXS = np.array([10.0 * (i / 32) ** 2 for i in range(PLAN_STEPS)])
# the two measures JetLink's own parity script applies between a backend and the CPU: see parity()
MIN_CORRELATION, MAX_RELATIVE_ERROR = 0.999, 0.1
# statuses whose frame carries the model's output for the frame that was sent
ANSWERED = timing.ANSWERED
INPUT_KINDS = ('pack', 'synthetic')
# how a run knows its model files are the ones named
VERIFIED_LOCALLY = 'files hashed by this tool before the run'
REPORTED_BY_SERVER = 'hash asked of a server and reported back by it: not verified by this tool'
STAND_IN = 'synthetic stand-in: no real model ran'
VERIFICATIONS = (VERIFIED_LOCALLY, REPORTED_BY_SERVER, STAND_IN)
MIN_FRAMES = 10
# the files that make a model, by how it is laid out: nothing else is a model's identity
FILE_SETS = {'split': {'vision', 'policy'}, 'whole': {'onnx'}, 'stand-in': {'synthetic'}}


def _sha256(value) -> bool:
  return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None


def _whole(value, least: int = 0) -> bool:
  return isinstance(value, int) and not isinstance(value, bool) and value >= least


def _part(run: dict, key: str) -> dict:
  value = run.get(key)
  return value if isinstance(value, dict) else {}


def _inputs_problems(run: dict) -> list[str]:
  """The inputs' account of themselves: what they are, what was asked for, sent and answered, and whether it adds up."""
  inputs, problems = _part(run, 'inputs'), []
  if not _sha256(inputs.get('sha256')):
    problems.append('no identity of the inputs asked for (inputs.sha256)')
  if not _sha256(inputs.get('source_sha256')):
    problems.append('no identity of the source the inputs came from (inputs.source_sha256)')
  for key in ('source_frames', 'frames_requested'):
    if not _whole(inputs.get(key), 1):
      problems.append(f"no count inputs.{key}")
  for key in ('frames_attempted', 'frames_sent', 'frames_send_unknown', 'frames_not_sent', 'frames_receive_failed', 'frames_skipped',
              'frames_not_reached', 'frames_answered'):
    if not _whole(inputs.get(key)):
      problems.append(f"no count inputs.{key}")
  for count, key in (('frames_attempted', 'attempted_sha256'), ('frames_sent', 'sent_sha256'), ('frames_answered', 'answered_sha256')):
    if key not in inputs or not (_sha256(inputs[key]) if inputs.get(count) else inputs[key] is None):
      problems.append(f"no identity of the frames counted by inputs.{count} (inputs.{key})")
  if inputs.get('kind') not in INPUT_KINDS or not isinstance(inputs.get('recorded'), bool):
    problems.append('the inputs do not say whether they are a recorded pack or synthetic frames')
  elif inputs['recorded'] != (inputs['kind'] == 'pack'):
    problems.append(f"the inputs call themselves {inputs['kind']} and recorded {inputs['recorded']}: only a pack is a recording")
  if not problems:
    asked, attempted, sent, unknown, unsent, unread, skipped, unreached, answered = (inputs[key] for key in (
      'frames_requested', 'frames_attempted', 'frames_sent', 'frames_send_unknown', 'frames_not_sent', 'frames_receive_failed', 'frames_skipped',
      'frames_not_reached', 'frames_answered'))
    # an attempt is a frame sent, one that may have been, or one that was not; what was asked for was attempted, skipped or never reached
    adds_up = sent + unknown + unsent == attempted and attempted + skipped + unreached == asked and answered + unread <= sent
    if asked > inputs['source_frames'] or not adds_up:
      problems.append(f"the frame counts do not add up: {asked} asked for of a source of {inputs['source_frames']}, {attempted} attempted "
                      + f"({sent} sent, {unknown} unknown, {unsent} not sent), {skipped} skipped, {unreached} not reached, {answered} answered, "
                      + f"{unread} sent and not read back")
    for a, b, equal in (('frames_attempted', 'frames_sent', inputs['attempted_sha256'] == inputs['sent_sha256']),
                        ('frames_sent', 'frames_answered', inputs['sent_sha256'] == inputs['answered_sha256']),
                        ('frames_requested', 'frames_attempted', inputs['sha256'] == inputs['attempted_sha256'])):
      # each set holds the next, in order: equal counts are the same frames, and the same frames have one identity
      if (inputs[a] == inputs[b]) != equal:
        problems.append(f"inputs.{a} and inputs.{b} are {inputs[a]} and {inputs[b]} frames, and their identities are {'the same' if equal else 'not'}")
    if asked != run.get('frames_requested'):
      problems.append(f"the inputs say {asked} frames were asked for, the run says {run.get('frames_requested')}")
    if asked == inputs['source_frames'] and inputs['kind'] == 'synthetic' and inputs['sha256'] != inputs['source_sha256']:
      problems.append('all of the source was asked for, and its identity is not the identity of what was asked for')
  return problems


# what became of a parity comparison (its `outcome`): made and bit for bit the same, made and inside the gate, made and
# outside it, or not made
IDENTICAL, AGREED, DISAGREED, REFUSED = 'identical', 'agreed', 'disagreed', 'refused'

CONSUMED = ('plan', 'action', 'lead_prob')   # the slices whose values this tool reads by name: READS, and the lead held to the log


def _layout_problems(run: dict) -> list[str]:
  """Is the layout one that outputs can be read by? A width, and slices that are whole numbers inside it. Checked
  before any slice is used: a slice that runs past the end reads fewer values than it says, silently."""
  nelem = run.get('output_nelem')
  if not _whole(nelem, 1):
    return ['no width of the output vector (output_nelem)']
  slices = run.get('slices', run.get('output_slices'))
  if not isinstance(slices, dict) or not slices:
    return ['no output slices']

  def inside(span) -> bool:
    return isinstance(span, (list, tuple)) and len(span) == 2 and _whole(span[0]) and _whole(span[1]) and span[0] < span[1] <= nelem

  problems = [f"output slice {name!r} is {span!r}: not a span inside the {nelem} values of an output" for name, span in slices.items()
              if not isinstance(name, str) or not inside(span)]
  hidden = run.get('hidden_range')
  if hidden is not None and not inside(hidden):
    problems.append(f"the hidden range is {hidden!r}: not a span inside the {nelem} values of an output")
  # a slice of a name this tool reads from holds at least what is read: a plan slice too narrow for a plan is no plan,
  # in two runs that agree on it as much as in one
  spans = {name: (span[0], span[1]) for name, span in slices.items() if isinstance(name, str) and inside(span)}
  problems += reading_problems(spans)
  # every backend returns the hidden range as zeros: a slice laid over it would be read, or compared, as nothing
  zeros = (hidden[0], hidden[1]) if hidden is not None and inside(hidden) else None
  zeroed = {name for name, span in spans.items() if name not in UNREAD and zeros is not None and _overlap(span, zeros)}
  problems += [f"output slice {name!r} {spans[name]} lies over the hidden range {zeros}, which is zero in every output: nothing can be read there"
               for name in spans if name in zeroed]
  # and a field this tool reads values from shares them with no other slice (each pair said once, and a slice already
  # said to lie over the hidden range is not said again to lie over the slice that names it)
  for name in CONSUMED:
    problems += [f"output slices {name!r} {spans[name]} and {other!r} {span} overlap: the same values would be read as two things"
                 for other, span in spans.items() if name in spans and other != name and _overlap(spans[name], span)
                 and not (other in CONSUMED and CONSUMED.index(other) < CONSUMED.index(name)) and not (other in UNREAD and name in zeroed)]
  return problems


UNREAD = ('hidden_state', 'pad')   # slices that are never read or compared: the state stays on the backend, pad carries nothing


def _overlap(a, b) -> bool:
  return a[0] < b[1] and b[0] < a[1]


def synthetic_layout_problems(run: dict) -> list[str]:
  """Is a record that says it is the stand-in's laid out as the stand-in's outputs are? Its width, slices and hidden
  range are fixed: a record under its name with another layout is not of it."""
  slices, hidden = run.get('slices', run.get('output_slices')), run.get('hidden_range')
  seen = (run.get('output_nelem'), {k: tuple(v) for k, v in slices.items() if isinstance(v, (list, tuple))} if isinstance(slices, dict) else None,
          tuple(hidden) if isinstance(hidden, (list, tuple)) else hidden)
  own = (SYNTHETIC_LAYOUT.output_nelem, SYNTHETIC_LAYOUT.output_slices, SYNTHETIC_LAYOUT.hidden_range)
  if seen != own:
    return [f"the stand-in's outputs are {own[0]} wide, with slices {own[1]} and hidden range {own[2]}: the record lays them out otherwise"]
  return []


def _server_problems(backend: dict, pinned: dict) -> list[str]:
  """A saved record of a server, held to what the live handshake is held to (LinkBackend.declaration_problem): the
  record has to say everything the handshake said, and that has to hang together now as it had to then."""
  handshake = backend.get('handshake')
  stated = isinstance(handshake, dict) and isinstance(handshake.get('version_stated'), bool) and isinstance(handshake.get('protocol_stated'), bool)
  if not (stated and _sha256(backend.get('sha256')) and _sha256(backend.get('requested_sha256')) and _whole(backend.get('nbytes'), 1)
          and isinstance(backend.get('checkpoint'), str) and isinstance(backend.get('stand_in'), bool)):
    return ['the record of the server is incomplete: its handshake, the hash asked for and reported, the size, the checkpoint and whether it '
            + 'is the stand-in']
  assert isinstance(handshake, dict)
  hello: dict = {'backend': backend.get('backend')}
  for key, was_stated in (('version', handshake['version_stated']), ('protocol', handshake['protocol_stated'])):
    if was_stated:
      hello[key] = backend.get(f"server_{key}")
    elif backend.get(f"server_{key}") is not None:
      return [f"the record says the server did not state its {key}, and gives one"]
  spec = types.SimpleNamespace(sha256=backend['sha256'], nbytes=backend['nbytes'], checkpoint=backend['checkpoint'])
  problem = LinkBackend.declaration_problem(hello, spec, backend['requested_sha256'], backend['nbytes'], backend['stand_in'], pinned)
  problems = [problem] if problem else []
  if backend.get('server_verified') is not False:
    # what a server runs is its own word, the stand-in's included: no record made here says otherwise
    problems.append("the record does not say that the server's account of itself is unverified (server_verified false)")
  # the link is only ever made with the pinned client, and its record says so: one that says otherwise was not made by it
  if (backend.get('client_version'), backend.get('protocol')) != (pinned['version'], pinned['protocol']):
    problems.append(f"the record's client is JetLink {backend.get('client_version')!r} speaking protocol {backend.get('protocol')!r}: the link is "
                    + f"made with the pinned {pinned['version']}, protocol {pinned['protocol']}, and no other")
  if (handshake.get('pinned_version'), handshake.get('pinned_protocol')) != (pinned['version'], pinned['protocol']):
    problems.append(f"the record's handshake was held to JetLink {handshake.get('pinned_version')!r}, protocol {handshake.get('pinned_protocol')!r}: "
                    + 'not the pin')
  return problems


def _model_problems(run: dict, pinned: dict | None = None) -> list[str]:
  """Does the run name every file of its model, say how it knows them, and does its backend bear that out?

  A model is one ONNX, or a vision and a policy ONNX, or the synthetic stand-in: the hashes named must be that set
  and no other. A run under a pinned model's name must carry exactly the pinned hashes of all its files. How the
  files are known must be what the backend's own record shows: a local runtime for files hashed here, a server for
  a hash reported back, the stand-in for the synthetic model, and the synthetic model's hash nowhere else."""
  model, backend, verification, name = _part(run, 'model'), _part(run, 'backend'), run.get('verification'), run.get('name')
  problems = []
  if not isinstance(name, str) or not name.strip():
    return ['no name of the model that ran']
  if verification not in VERIFICATIONS:
    return ['no statement of how the model files were verified']
  if not model or not all(isinstance(k, str) and _sha256(v) for k, v in model.items()):
    return ['no sha256 for every model file']
  files = set(model)
  if files not in FILE_SETS.values():
    return [f"the model files named are {sorted(files)}: a model is an onnx, or a vision and a policy, or the synthetic stand-in"]
  server = 'transport' in backend or 'server_verified' in backend or 'requested_sha256' in backend or 'handshake' in backend
  pinned = pinned or pins.load()
  # every way a record can say it is this tool's stand-in: one of them is all of them, in a saved record as on the wire
  synthetic = (SYNTHETIC_SHA256 in model.values() or files == FILE_SETS['stand-in'] or name == 'synthetic' or backend.get('stand_in') is True
               or backend.get('backend') in (STAND_IN_BACKEND, 'synthetic') or reserved_checkpoint(backend.get('checkpoint'))
               or SYNTHETIC_SHA256 in (backend.get('sha256'), backend.get('requested_sha256')))
  if verification == STAND_IN or synthetic:
    if not (verification == STAND_IN and model == {'synthetic': SYNTHETIC_SHA256} and backend.get('stand_in') is True and name == 'synthetic'
            and backend.get('sha256') == SYNTHETIC_SHA256):
      return ["the synthetic stand-in is claimed in part: its name, its verification, its one model hash and its backend's own word go "
              + 'together or not at all']
    if server:
      problems += _server_problems(backend, pinned['jetlink'])
    elif backend.get('backend') != 'synthetic':
      problems.append(f"the stand-in ran in this process or behind the loopback server, and the backend calls itself {backend.get('backend')!r}")
    return problems + synthetic_layout_problems(run)
  models = pinned['models']
  if name in models:
    expected = {part: f['sha256'] for part, f in models[name]['files'].items()}
    if model != expected:
      problems.append(f"the run is of {name}, whose pinned files are {sorted(expected)}: the hashes it carries are not those, all of them")
    # the hashes say which files; the checkpoint, the output's width and the kind of graph say which model answered
    problems += pins.identity_problems(name, {'checkpoint': backend.get('checkpoint'), 'output_nelem': run.get('output_nelem'),
                                              'layout': backend.get('layout'), 'nbytes': backend.get('nbytes')}, pinned, complete=True)
    # and the layout its values are read by is the one the pin declares, in a file of either format this tool reads:
    # a record that lays a pinned model's output out otherwise would have its plan, its action and its lead read from
    # values that are not them, and two such records would agree with each other
    problems += pinned_layout_problems(run)
  # and the other way round: a pinned model's files are that model, whatever the run calls itself
  for key, entry in models.items():
    if key != name and model == {part: f['sha256'] for part, f in entry['files'].items()}:
      problems.append(f"the run calls itself {name} and carries the pinned files of {key}")
  split = files == FILE_SETS['split']
  if (backend.get('layout') == 'split') != split:
    problems.append(f"the backend's layout is {backend.get('layout')!r} and the model files are {sorted(files)}")
  if verification == VERIFIED_LOCALLY:
    if server or not isinstance(backend.get('backend'), str) or not backend['backend'].startswith('onnxruntime'):
      problems.append('files hashed by this tool, on a backend that is not the local reference')
    elif not split and backend.get('sha256') != model['onnx']:
      problems.append('the backend loaded a file with another hash than the model named')
  else:
    if not server or backend.get('server_verified') is not False or split:
      problems.append('a hash reported by a server, on a backend that is not a server marked as unverified')
    elif not (backend.get('sha256') == backend.get('requested_sha256') == model['onnx']):
      problems.append('the hash asked of the server, the hash it reported and the model named are not one hash')
    else:
      problems += _server_problems(backend, pinned['jetlink'])
  return problems


def pinned_layout_problems(run: dict) -> list[str]:
  """Is a record under a pinned name laid out as the pin declares: its slices, its hidden range, its output's width?"""
  declared = pinned_layout(run.get('name'))
  if declared is None:
    return []
  slices = run.get('slices', run.get('output_slices'))
  spans = ({key: tuple(span) for key, span in slices.items()} if isinstance(slices, dict) and all(isinstance(span, (list, tuple)) for span in slices.values())
           else None)
  hidden = tuple(run['hidden_range']) if isinstance(run.get('hidden_range'), (list, tuple)) else run.get('hidden_range')
  differs = [what for what, given, pin in (('output slices', spans, declared[0]), ('hidden range', hidden, declared[1]),
                                           ('output width', run.get('output_nelem'), declared[2])) if given != pin]
  if differs:
    return [f"{run.get('name')} is pinned with its layout declared, and the record's {' and '.join(differs)} are not the pin's: "
            + 'its values are not read, or compared, under another layout']
  return []


def _runner_problems(run: dict) -> list[str]:
  runner = _part(run, 'runner')
  revision, started = runner.get('revision'), runner.get('started_utc')
  problems = []
  if not (isinstance(revision, str) and re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', revision)):
    problems.append('no revision of the code that made it (runner.revision): outputs from a copy that is no git checkout are not evidence')
  if not isinstance(runner.get('dirty'), bool):
    problems.append('no statement of whether the code had local changes (runner.dirty)')
  if not _sha256(runner.get('package_sha256')) or not isinstance(runner.get('run_id'), str) or not runner['run_id']:
    problems.append('no identity of the code that made it (runner package_sha256, run_id)')
  try:
    when = datetime.fromisoformat(started) if isinstance(started, str) else None
  except ValueError:
    when = None
  if when is None or when.tzinfo is None:
    problems.append('no time the run started (runner.started_utc)')
  return problems


def _statuses(run: dict) -> set[str] | None:
  """The statuses a record's frames have, where it keeps them as this tool writes them (one text each); None where it
  does not, which the checks of its arrays refuse on their own account."""
  status = np.asarray(run['status']) if run.get('status') is not None else None
  return {str(value) for value in status.tolist()} if status is not None and status.ndim == 1 and status.dtype.kind == 'U' else None


def provenance(run: dict, label: str = 'the run') -> list[str]:
  """What is missing from, or does not add up in, a run's account of itself. Outputs that do not say in full which
  inputs they answer, which model files, which code made them and whether the run they came from was accepted are
  not evidence, and a field that is absent is never read as a field that agrees."""
  problems = _inputs_problems(run) + _model_problems(run) + _runner_problems(run) + _layout_problems(run)
  verdict = _part(run, 'verdict')
  if not _whole(run.get('frames_requested'), 1):
    problems.append('no count of the frames asked for')
  if run.get('mode') not in ('cadence', 'throughput'):
    problems.append('no statement of cadence or throughput')
  problems += _timing_problems(run)
  inputs = run.get('inputs')
  if run.get('format', FORMAT) < FORMAT and isinstance(inputs, dict) and 'logged' in inputs:
    # as with the times: the format is what the file was written as, and a field added to it since was not written then
    problems.append('a log named in a format that names none')
  reasons = verdict.get('problems')
  if not isinstance(verdict.get('passed'), bool) or not isinstance(reasons, list) or not all(isinstance(r, str) and r for r in reasons):
    problems.append('no verdict of the run it came from')
  elif verdict['passed'] and reasons:
    problems.append(f"the verdict says the run passed and lists a rejection: {'; '.join(reasons)}")
  elif not verdict['passed'] and not reasons:
    problems.append('the verdict says the run was rejected and gives no reason')
  elif verdict['passed'] and timing.OK not in (_statuses(run) or {timing.OK}):
    # what the run's own verdict is held to when it is made (runner.verdict): a run in which no frame was answered in
    # time does not pass. Late replies in a run that has one on time are kept and compared as they were
    problems.append('the verdict says the run passed and no frame of it was answered in time: a run is rejected for that when it is made')
  return [f"{label}: {problem}" for problem in problems]


def _timing_problems(run: dict) -> list[str]:
  """Does the record carry the account of its run's times that its claims need, and is it the account its frames give?
  A cadence run is a claim about times; in the current format it is not written, or read, without them. A format 5
  file has none and is not refused for that: it says so (timing.unavailable), and nothing is claimed from it."""
  account, mode = run.get('timing'), run.get('mode')
  legacy = run.get('format', FORMAT) < FORMAT
  if not isinstance(account, dict) or account.get('available') is not True:
    if isinstance(account, dict) and account.get('available') is not False:
      return ['the record of its times is neither an account nor a statement that there is none']
    return [] if legacy or mode != 'cadence' else ['a cadence run without the account of its times: nothing shows the cadence it kept']
  if legacy:
    return ['a timing account in a format that has none']
  frames = None
  if run.get('frame_times') is not None:
    index, times = np.asarray(run.get('frame_index')), np.asarray(run['frame_times'])
    n = len(run['status']) if run.get('status') is not None else -1
    # every length is held before anything is read by position: an array one short is a refusal, not an index past its end
    ids, statuses = np.asarray(run.get('frame_id')), np.asarray(run.get('status'))
    if ids.shape != (n,) or statuses.ndim != 1:
      return [f"{ids.shape[0] if ids.ndim == 1 else 'no'} frame ids for {n} statuses: not one of each for each frame"]
    if index.dtype != np.int64 or times.dtype != np.float64 or index.shape != (n,) or times.shape != (n, len(timing.TIME_COLUMNS)):
      return ["the times kept with the outputs are not one row of this tool's columns for each frame"]
    # every row has the time its slot began (an unpaced run's is the run's start): a row without one would be read as due at the start
    slotless = np.flatnonzero(np.isnan(times[:, 0]))
    if len(slotless):
      return [f"frame {int(index[slotless[0]])} has no time for its slot"]
    frames = timing.from_arrays(index, run['frame_id'], run['status'], times)
  problems = timing.account_problems(account, frames)
  if not problems:
    # A cadence kept and a handover not made are claims under a policy. The policy is the pinned one, and a record
    # judged by any other is not read as if it had been judged by this: its times are not judged again here either.
    policy = dataclasses.asdict(timing.Thresholds.from_pins(pins.load()))
    other = {key: (account['thresholds'][key], value) for key, value in policy.items() if key != 'rate_hz' and account['thresholds'][key] != value}
    if other:
      problems.append('the timing account was judged by a policy that is not the pinned one ('
                      + ', '.join(f"{key} {was!r}, the pin is {pin!r}" for key, (was, pin) in other.items())
                      + '): its cadence and handover claims are not read under another policy, and its times are not judged again')
  if not problems and (account['rate_hz'] > 0) != (mode == 'cadence'):
    problems.append(f"the record calls the run {mode} and its timing account gives a rate of {account['rate_hz']:g} Hz")
  if not problems and frames is not None and account['frames'] != len(frames):
    problems.append('the timing account counts other frames than the record holds')
  return problems


def timing_account(run: dict) -> dict:
  """The record's account of its times if it is one that holds, else the statement that there is none and why. What
  a record says of its own cadence and handovers is passed on only when its times bear it out."""
  account = run.get('timing')
  if not isinstance(account, dict):
    return timing.unavailable('the record carries no timing account')
  try:
    problems = _timing_problems(run)
  except (TypeError, ValueError, KeyError, IndexError, AttributeError) as e:
    problems = [f"it cannot be read: {type(e).__name__}"]
  if problems:
    return timing.unavailable('the timing account is refused: ' + '; '.join(problems))
  return account if account.get('available') is True else timing.unavailable(str(account.get('reason')))


def evidence(run: dict) -> dict:
  """What a record can be evidence of, for a reader that is a program: its format, and for each kind of claim that
  needs more than outputs, whether the record carries what the claim rests on. A claim the record makes and its
  own contents do not bear out is not available here."""
  account = timing_account(run)
  inputs: dict = run['inputs'] if isinstance(run.get('inputs'), dict) else {}
  bound = (run.get('format', FORMAT) >= FORMAT and isinstance(inputs.get('logged'), dict) and _sha256(inputs['logged'].get('sha256'))
           and _sha256(inputs['logged'].get('arrays_sha256')))
  why_unbound = ('the run was not made from a pack' if inputs.get('kind') != 'pack' else
                 "the record does not name the log its pack held when the run was made: outputs written before format 6 do not")
  return {'outputs_format': run.get('format', FORMAT), 'current_format': FORMAT,
          'timing': {'available': account.get('available') is True, 'reason': account.get('reason')},
          'cadence_claim': {'available': account.get('available') is True and bool(account.get('rate_hz')),
                            'cadence_kept': account.get('cadence_kept')},
          # a hold is claimed, or denied, only where something showed it: a valid reply with no handover, or a handover
          'hold_claim': {'available': (account.get('available') is True and account.get('comma_cadence') is True
                                       and isinstance(account.get('would_hold_big_model'), bool)),
                         'would_hold_big_model': account.get('would_hold_big_model')},
          'logged_binding': {'available': bool(bound), 'reason': None if bound else why_unbound,
                             'logged_sha256': inputs['logged']['sha256'] if bound else None,
                             'arrays_sha256': inputs['logged']['arrays_sha256'] if bound else None}}


def record(layout: Layout, info: dict, inputs: dict, model: dict, runner: dict, requested: int, mode: str, verdict: dict, verification: str,
           account: dict | None = None) -> dict:
  """What an outputs file says of the run it came from. Made in one place so that a run can be held to the checks
  its saved outputs will meet before anything of it is reported, whether or not outputs are kept. `account` is the
  run's timing account (timing.account); a cadence run's record is not complete without it."""
  return {'format': FORMAT, 'name': layout.name, 'output_nelem': layout.output_nelem, 'output_slices': layout.output_slices,
          'hidden_range': layout.hidden_range, 'backend': info, 'inputs': inputs, 'model': model, 'verification': verification,
          'runner': runner, 'frames_requested': requested, 'mode': mode,
          'verdict': {'passed': verdict.get('passed'), 'problems': verdict.get('problems')},
          'timing': account if account is not None else timing.unavailable('the record was written without the times of its frames')}


def model_account_problems(meta: dict) -> list[str]:
  """The part of provenance() that says which model ran, on what, and in what layout: what a report claims with or
  without saved outputs."""
  return _model_problems(meta) + _layout_problems(meta)


def save_outputs(path: str | Path, outputs: np.ndarray, frame_ids: list[int], statuses: list[str], layout: Layout, info: dict,
                 inputs: dict, model: dict, runner: dict, requested: int, mode: str, verdict: dict, verification: str,
                 *, frames: list[timing.Frame] | None = None, thresholds: timing.Thresholds | None = None) -> Path:
  """Write a run's output vectors with everything that says what they answer, including the verdict on the run:
  the outputs of a rejected run are kept for diagnosis, and say they were rejected. Never replaces a file.

  `frames` and `thresholds` are the run's own: with them the file keeps each frame's times and the account they give
  (the cadence kept, the handovers), which is checked against those times whenever the file is read. Without them a
  throughput run is written with no timing account and says so; a cadence run is not written."""
  if not (len(outputs) == len(frame_ids) == len(statuses)):
    raise ValueError(f"{len(outputs)} outputs, {len(frame_ids)} frame ids and {len(statuses)} statuses")
  if (frames is None) != (thresholds is None):
    raise ValueError("a run's times are written with the thresholds they were judged by, or not at all")
  arrays: dict[str, Any] = {}
  account = None
  if frames is not None and thresholds is not None:
    if [f.frame_id for f in frames] != [int(i) for i in frame_ids] or [f.status for f in frames] != [str(s) for s in statuses]:
      raise ValueError('the frames whose times are to be written are not the frames whose outputs are')
    account = timing.account(frames, thresholds)
    arrays['index'], arrays['times'] = timing.to_arrays(frames)
  meta = record(layout, info, inputs, model, runner, requested, mode, verdict, verification, account)
  held = {**meta, 'status': np.array(statuses), 'frame_id': np.array(frame_ids, np.int64), 'frame_index': arrays.get('index'),
          'frame_times': arrays.get('times')}
  incomplete = provenance(held, 'outputs')
  if incomplete:
    raise ValueError('outputs are not written without their full provenance: ' + '; '.join(incomplete))
  written, _sha256 = private.write_npz(path, outputs=np.asarray(outputs, np.float32), frame_id=np.array(frame_ids, np.int64),
                                       status=np.array(statuses), meta=private.dumps(meta, indent=None), **arrays)
  return written


def load_outputs(path: str | Path) -> dict:
  with np.load(path) as data:
    meta = json.loads(str(data['meta']))
    if meta.get('format') not in READABLE:
      why = 'Earlier files lack the verdict of their run or their full provenance: make the run again, or read them with the revision that wrote them'
      raise ValueError(f"{path}: outputs format {meta.get('format', 1)}, this tool reads {' and '.join(map(str, READABLE))}. {why}")
    wrong = _array_problems(data['outputs'], data['frame_id'], data['status'])
    if wrong:
      raise ValueError(f"{path}: not an outputs file this tool wrote: {'; '.join(wrong)}")
    legacy = meta['format'] < FORMAT
    if legacy:
      # The rule is the format's: a file of a format that kept no times and now carries some, or an account of them, is
      # not what was written. It is not read with them left out, as if it were.
      if 'timing' in meta or 'times' in data.files or 'index' in data.files:
        raise ValueError(f"{path}: outputs format {meta['format']} keeps no times of its frames, and this file carries times or an account of them: "
                         + 'it is not what was written, and is not read')
      # nothing is added to an old file's account of itself but the statement of what it does not have
      account, index, times = timing.unavailable(f"outputs format {meta['format']} keeps no times of its frames"), None, None
    else:
      account = meta.get('timing')
      timed = isinstance(account, dict) and account.get('available') is True
      if timed != ('times' in data.files and 'index' in data.files):
        raise ValueError(f"{path}: not an outputs file this tool wrote: a timing account and the times of the frames go together")
      index, times = (data['index'], data['times']) if timed else (None, None)
    return {'format': meta['format'], 'timing': account, 'frame_index': index, 'frame_times': times,
            'outputs': data['outputs'], 'frame_id': data['frame_id'], 'status': data['status'].astype(str),
            'slices': {k: tuple(v) for k, v in meta['output_slices'].items()}, 'output_nelem': meta['output_nelem'],
            'hidden_range': tuple(meta['hidden_range']) if meta['hidden_range'] else None, 'name': meta['name'],
            'backend': meta['backend'], 'inputs': meta.get('inputs'), 'model': meta.get('model'), 'verification': meta.get('verification'),
            'runner': meta.get('runner'), 'frames_requested': meta.get('frames_requested'), 'mode': meta.get('mode'),
            'verdict': meta.get('verdict')}


def _array_problems(outputs, frame_id, status) -> list[str]:
  """Are these the arrays this tool writes: float32 outputs, a row a frame, with int64 ids and a status each?
  Outputs of any other type are not compared as if they were: two float64 values a hair apart are different
  numbers and the same float32, and a comparison of bytes after a cast would call them identical."""
  outputs, frame_id, status = np.asarray(outputs), np.asarray(frame_id), np.asarray(status)
  problems = []
  if outputs.dtype != np.float32 or outputs.ndim != 2:
    problems.append(f"outputs are {outputs.dtype} with {outputs.ndim} dimensions, not float32 with a row for each frame")
  if frame_id.dtype != np.int64 or frame_id.ndim != 1:
    problems.append(f"frame ids are {frame_id.dtype} with {frame_id.ndim} dimensions, not int64, one for each frame")
  if status.dtype.kind != 'U' or status.ndim != 1:
    problems.append(f"statuses are {status.dtype} with {status.ndim} dimensions, not one word for each frame")
  return problems


def load_pack(path: str | Path) -> Pack:
  """A pack to compare with, every byte held to its recorded hash."""
  return Pack(path, verify=True)


def coverage(run: dict, label: str = 'the run') -> list[str]:
  """What stops a run's outputs from standing for its inputs: provenance that is incomplete, a run that was itself
  rejected, frames asked for that were never sent or never answered, frames with no valid answer."""
  problems = provenance(run, label)
  if problems:
    return problems
  if run['verdict']['passed'] is not True:
    problems.append(f"{label}: the run was rejected when it was made: {'; '.join(run['verdict']['problems'])}")
  wrong = _array_problems(run['outputs'], run['frame_id'], run['status'])
  if wrong:
    return problems + [f"{label}: {problem}" for problem in wrong]
  outputs, status = np.asarray(run['outputs']), np.asarray(run['status'])
  if outputs.ndim != 2 or outputs.shape[1] != run['output_nelem']:
    problems.append(f"{label}: outputs are {outputs.shape}, the layout says {run['output_nelem']} values a frame")
    return problems
  if not (len(outputs) == len(run['frame_id']) == len(status)):
    problems.append(f"{label}: {len(outputs)} outputs, {len(run['frame_id'])} frame ids, {len(status)} statuses")
    return problems
  if len(outputs) == 0:
    problems.append(f"{label}: no frames")
  inputs = run['inputs']
  asked = run['frames_requested']
  counts = [inputs[key] for key in ('frames_attempted', 'frames_sent', 'frames_answered')]
  identities = [inputs[key] for key in ('attempted_sha256', 'sent_sha256', 'answered_sha256')]
  if counts != [asked] * 3 or identities != [inputs['sha256']] * 3:
    problems.append(f"{label}: of {asked} frames asked for, {inputs['frames_sent']} were sent ({inputs['frames_send_unknown']} may have been, "
                    + f"{inputs['frames_not_sent']} were not, {inputs['frames_skipped']} skipped, {inputs['frames_not_reached']} not reached) "
                    + f"and {inputs['frames_answered']} answered: the outputs do not stand for what was asked")
  if len(outputs) != asked:
    problems.append(f"{label}: {len(outputs)} frames recorded of {asked} asked for")
  if len(set(np.asarray(run['frame_id']).tolist())) != len(run['frame_id']):
    problems.append(f"{label}: frame ids repeat")
  invalid = {s: int((status == s).sum()) for s in sorted(set(status.tolist())) if s not in ANSWERED}
  if invalid:
    problems.append(f"{label}: frames without a valid answer: {invalid}")
  not_finite = int((~np.isfinite(outputs).all(axis=1) & np.isin(status, ANSWERED)).sum())
  if not_finite:
    problems.append(f"{label}: {not_finite} frames marked answered hold values that are not finite")
  return problems


def parity(a: dict, b: dict, warmup: int = 0, min_frames: int = MIN_FRAMES) -> dict:
  """Slice by slice agreement of two runs of the same inputs through the same model.

  Refused, with the reasons, unless both answer the same input identity with the same model files and the same
  layout, cover the same frames in the same order, and answered every one validly.

  `identical` is the only claim of sameness made here: every value the same, bit for bit, the bytes of the two
  sets of outputs compared as bytes. A zero of the other sign is equal in value and is not identical; `values_equal`
  says the first. Short of that, a slice
  passes when both of the measures JetLink's scripts/verify_parity.py uses hold for it: a correlation of at least
  0.999 where the slice moves enough to have one, and a largest error within 10% of its largest value. Upstream
  takes either; correlation alone is blind to scale (an output ten times too large correlates perfectly), so both
  are asked here, and the fitted gain of one side on the other is reported. Each slice is pooled over its columns,
  where upstream tests every column, so this stays a coarse gate: it can show that two backends disagree, and a
  pass means only that it found no disagreement of that size. `max_abs_error` is reported for anything stricter.

  `warmup` leaves the first frames out of the comparison by position; the count compared is reported.
  """
  if not _whole(warmup) or not _whole(min_frames, 1):
    raise ValueError('warmup must not be negative and min_frames must be at least 1')
  problems = coverage(a, 'a') + coverage(b, 'b')
  accounts = {side: timing_account(run) for side, run in (('a', a), ('b', b))}
  result: dict = {'evidence': {'a': evidence(a), 'b': evidence(b)},
                  # each side's account of its own times, whole or all null: a comparison says nothing of one side's timing from the other's
                  'timing': accounts, 'timing_available_on_both_sides': all(account.get('available') is True for account in accounts.values()),
                  'frames_in_a': len(a['frame_id']), 'frames_in_b': len(b['frame_id']), 'warmup_frames_excluded': warmup,
                  'frames_compared': 0, 'slices': {}, 'identical': False, 'values_equal': False,
                  'claim': 'none: the runs were not compared'}
  if not problems:
    # provenance() has held every identity to be present, well formed and coherent: equal now means the same, not both absent
    for key, what in (('sha256', 'answer different inputs'), ('source_sha256', 'draw on different sources'),
                      ('kind', 'are of different kinds of input'), ('recorded', 'disagree on whether the inputs are a recording')):
      if a['inputs'][key] != b['inputs'][key]:
        problems.append(f"the two runs {what}")
    if a['model'] != b['model']:
      problems.append(f"the two runs are not the same model files: {a['model']} and {b['model']}")
    if a['name'] != b['name']:
      problems.append(f"the two runs name their model differently: {a['name']} and {b['name']}")
    # what each backend says of the model it loaded. A pinned name is held to its pin when the run is made; a model
    # with no pin is held to nothing but this: two runs that say different things of it are not runs of one model.
    # A backend that does not say (the stand-in in this process says none of them) contradicts nothing.
    for side, run in (('a', a), ('b', b)):
      # A real model with no pin, in one file, is known by its hash and by what the backend that loaded it says of it.
      # Both runs have to say all of it before the two can be held to be one model: a side that says nothing would agree
      # with anything. The stand-in is this tool's own and says none of this; a pinned name was held to its pin above.
      real = run['model'] != {'synthetic': SYNTHETIC_SHA256} and run['backend'].get('stand_in') is not True
      if real and run['name'] not in pins.load()['models'] and set(run['model']) == {'onnx'}:
        checkpoint, nbytes = run['backend'].get('checkpoint'), run['backend'].get('nbytes')
        missing = ([] if isinstance(checkpoint, str) and checkpoint.strip() else ['checkpoint']) + ([] if _whole(nbytes, 1) else ['size'])
        if missing:
          problems.append(f"{side}: the run is of a model with no pin and its backend does not state the model's {' or '.join(missing)}: "
                          + 'nothing holds it to be the model the other run is of')
    for key, what in (('checkpoint', 'checkpoint'), ('nbytes', 'size'), ('layout', 'kind of graph')):
      said = [run['backend'].get(key) for run in (a, b)]
      if said[0] is not None and said[1] is not None and said[0] != said[1]:
        problems.append(f"the two runs give the model's {what} differently: {said[0]!r} and {said[1]!r}")
    if (a['output_nelem'], a['slices'], a['hidden_range']) != (b['output_nelem'], b['slices'], b['hidden_range']):
      problems.append('the two runs lay their outputs out differently')
    if not problems and not np.array_equal(a['frame_id'], b['frame_id']):
      problems.append('the two runs do not cover the same frames in the same order')
    # what the comparison rests on, so that a parity of made-up frames or of unverified weights is not read as more
    result['inputs'] = {'kind': a['inputs']['kind'], 'recorded': a['inputs']['recorded'] and b['inputs']['recorded']}
    result['model_verification'] = {'a': a['verification'], 'b': b['verification']}
    result['weights_verified_on_both_sides'] = a['verification'] == b['verification'] == VERIFIED_LOCALLY
    result['runners'] = {'a': a['runner'], 'b': b['runner']}
  if not problems:
    x, y = a['outputs'][warmup:], b['outputs'][warmup:]
    if len(x) < min_frames:
      problems.append(f"only {len(x)} frames to compare, fewer than {min_frames}")
  disagreements: list[str] = []
  if not problems:
    result['frames_compared'] = len(x)
    for name, (start, stop) in sorted(a['slices'].items(), key=lambda item: item[1]):
      if name in ('hidden_state', 'pad'):
        continue   # the hidden state stays on the backend and is zero in both; pad carries nothing
      u, v = x[:, start:stop].astype(np.float64).ravel(), y[:, start:stop].astype(np.float64).ravel()
      error, scale = float(np.abs(u - v).max()), float(max(np.abs(u).max(), np.abs(v).max()))
      correlation = float(np.corrcoef(u, v)[0, 1]) if u.std() > 1e-9 and v.std() > 1e-9 else None
      gain = float(u @ v / (u @ u)) if float(u @ u) > 0 else None
      passed = (correlation is None or correlation >= MIN_CORRELATION) and error <= MAX_RELATIVE_ERROR * scale
      result['slices'][name] = {'correlation': correlation, 'max_abs_error': error, 'largest_value': scale, 'gain_of_b_on_a': gain,
                                'passed': bool(passed)}
    result['values_equal'] = bool(np.array_equal(x, y))
    # bytes, not values: 0.0 == -0.0, and the claim below is of every bit
    result['identical'] = np.ascontiguousarray(x, '<f4').tobytes() == np.ascontiguousarray(y, '<f4').tobytes()
    if not result['slices']:
      problems.append('the layout names no output slice to compare')
      result['frames_compared'] = 0
    disagreements = [f"slice {name} disagrees" for name, s in result['slices'].items() if not s['passed']]
  # Two ways of not passing, and they are not one: a comparison that was refused measured nothing and says nothing of
  # the outputs; one that was made and found the outputs apart is a finding, with its figures in `slices`.
  result['compared'] = not problems
  if problems:
    result['outcome'] = REFUSED
    # nothing was compared, so nothing is said of sameness either way: not that the outputs differ, nor that they do not
    result.update({'frames_compared': 0, 'slices': {}, 'identical': None, 'values_equal': None})
  elif disagreements:
    result['outcome'] = DISAGREED
    result['claim'] = ('disagreement measured: the runs were compared and a slice is outside the gate (correlation and largest error, '
                       + 'pooled by slice); the figures are in slices')
  else:
    result['outcome'] = IDENTICAL if result['identical'] else AGREED
    result['claim'] = ('identical: every compared value is the same, bit for bit' if result['identical'] else
                       'no disagreement found by a coarse gate (correlation and largest error, pooled by slice): not a claim that the outputs are the same')
  result['refusals'], result['disagreements'] = problems, disagreements
  result['problems'] = problems + disagreements
  result['passed'] = not result['problems']
  return result


# What this module reads out of a named slice, and so the least the slice has to hold: the plan's means, and the
# action head's curvature and acceleration (the acceleration is its second value). A slice of any other name is
# compared whole and read for nothing.
READS = {'plan': (PLAN_STEPS * PLAN_WIDTH, 'a plan'), 'action': (2, 'an action')}
# The widths such a slice has in the layouts this tool knows: the values alone, or the values and then as many
# standard deviations (a pinned model's plan is 990 wide, its action 4). The values are read from the front. A slice
# of any other width is wide enough to read from and does not say what it holds: read from the front, it would be
# taken for a layout it is not.
WIDTHS = {name: (needs, 2 * needs) for name, (needs, _what) in READS.items()}


def reading_problems(slices: Any, width: Any = None) -> list[str]:
  """Can everything this module reads from these slices be read inside them? Checked before any value is taken:
  a slice too narrow would be read past its end, into whatever the output holds next, or past the output's."""
  if not isinstance(slices, dict):
    return ['no output slices']
  problems = []
  for name, (needs, what) in READS.items():
    span = slices.get(name)
    if span is None:
      continue
    if not (isinstance(span, (list, tuple)) and len(span) == 2 and _whole(span[0]) and _whole(span[1]) and span[0] < span[1]):
      problems.append(f"the layout's {name} slice is {span!r}: not a span of the output")
    elif span[1] - span[0] < needs:
      problems.append(f"the layout's {name} slice holds {span[1] - span[0]} values, {what} is {needs}")
    elif span[1] - span[0] not in WIDTHS[name]:
      problems.append(f"the layout's {name} slice holds {span[1] - span[0]} values: {what} is {needs}, or {2 * needs} with its deviations, "
                      + 'and a slice of another width does not say which of its values are read')
    elif width is not None and span[1] > width:
      problems.append(f"the layout's {name} slice ends at {span[1]}, past the {width} values of an output")
  return problems


def _readable(outputs: np.ndarray, slices: dict, name: str) -> tuple[int, int]:
  """The span of a slice this module is about to read, or a refusal: the readers below take nothing on trust."""
  problems = reading_problems({name: slices[name]}, np.shape(outputs)[-1]) if name in slices else [f"the layout names no {name} slice"]
  if problems:
    raise ValueError('; '.join(problems))
  return slices[name]


def plan(outputs: np.ndarray, slices: dict[str, tuple[int, int]]) -> np.ndarray:
  """The plan's means, (frames, 33, 15), from output vectors."""
  start, _stop = _readable(outputs, slices, 'plan')
  return outputs[:, start:start + PLAN_STEPS * PLAN_WIDTH].reshape(-1, PLAN_STEPS, PLAN_WIDTH)


def plan_acceleration(velocity: np.ndarray, acceleration: np.ndarray, action_t: np.ndarray) -> np.ndarray:
  """The acceleration each plan asks for at its action time (get_accel_from_plan, before smoothing and limits).
  An action time is a time on the plan: past its end the interpolation would hold the last value and say nothing."""
  times = np.asarray(action_t, np.float64)
  if not (np.isfinite(times).all() and (times > 0).all() and (times <= T_IDXS[-1]).all()):
    raise ValueError(f"action times are not all finite, positive and within the plan's {T_IDXS[-1]:g} s")
  at = np.array([np.interp(t, T_IDXS, v) for t, v in zip(action_t, velocity, strict=True)])
  return 2 * (at - velocity[:, 0]) / action_t - acceleration[:, 0]


def requested_acceleration(run: dict, long_action_t: np.ndarray) -> np.ndarray:
  """What each output asks the car to do, before smoothing, as modeld's get_action_from_model reads it: the action
  head's acceleration where the model has one, else the plan's."""
  if 'action' in run['slices']:
    return run['outputs'][:, _readable(run['outputs'], run['slices'], 'action')[0] + 1].astype(np.float64)
  plans = plan(run['outputs'], run['slices'])
  return plan_acceleration(plans[:, :, VELOCITY_X], plans[:, :, ACCELERATION_X], long_action_t)


def smooth(values: np.ndarray, first: float, tau: float = 0.3, dt: float = 0.05) -> np.ndarray:
  """modeld's smooth_value over a run, started from `first`; a frame with no output holds the last value."""
  alpha, previous, out = 1 - np.exp(-dt / tau), first, np.empty(len(values))
  for i, value in enumerate(values):
    if np.isfinite(value):
      previous = alpha * value + (1 - alpha) * previous
    out[i] = previous
  return out


def _errors(mine: np.ndarray, logged: np.ndarray) -> dict:
  """Error statistics over the values present on both sides, with the count of those that were not.

  A logged value can be absent: a lead the car's model did not report is NaN in the pack. Those are counted and
  left out, never averaged in, and a metric with nothing to compare has null statistics.
  """
  u, v = np.asarray(mine, np.float64).ravel(), np.asarray(logged, np.float64).ravel()
  present = np.isfinite(u) & np.isfinite(v)
  result: dict = {'values_compared': int(present.sum()), 'values_missing': int((~present).sum()),
                  'mean_abs_error': None, 'p95_abs_error': None, 'max_abs_error': None, 'correlation': None}
  if present.any():
    u, v = u[present], v[present]
    difference = np.abs(u - v)
    result.update({'mean_abs_error': float(difference.mean()), 'p95_abs_error': float(np.percentile(difference, 95)),
                   'max_abs_error': float(difference.max()),
                   'correlation': float(np.corrcoef(u, v)[0, 1]) if u.std() > 1e-9 and v.std() > 1e-9 else None})
  return result


LOGGED_NEEDED = {'position': 2, 'velocity': 2, 'acceleration': 2, 'desired_acceleration': 1}   # field: dimensions
REQUIRED_METRICS = ('requested_acceleration', 'plan_position_x', 'plan_velocity_x', 'plan_acceleration_x', 'plan_requested_acceleration')


def _pack_problems(pack: Pack) -> list[str]:
  """What stops a pack's log from being compared with: fields absent or of the wrong shape, action times no plan can be read at."""
  n = len(pack.frame_id)
  problems = packed_problems(pack.frame_id, pack.packed, n)
  if problems:
    return problems   # nothing below reads packed inputs that are not what a pack's are
  for name, dimensions in LOGGED_NEEDED.items():
    if name not in pack.logged:
      problems.append(f"the pack has no logged {name}")
      continue
    values = np.asarray(pack.logged[name])
    expected = (n, PLAN_STEPS) if dimensions == 2 else (n,)
    if values.shape != expected or values.dtype.kind != 'f':
      problems.append(f"the pack's logged {name} is {values.dtype} {values.shape}, not floats of shape {expected}")
  packed = np.asarray(pack.packed)
  _start, stop = PACKED_FIELDS['action_t']
  if packed.ndim != 2 or packed.shape[0] != n or packed.shape[1] < stop:
    problems.append(f"the pack's packed inputs are {packed.shape}, not {n} rows of at least {stop}")
  else:
    # an action time is where on the plan the request is read: it has to be a time the plan covers
    problems += action_time_problems(packed)
  return problems


def logged_binding(run: dict, pack: Pack) -> dict:
  """Is the log in this pack the log the run was made beside? A pack's identity is what a backend is sent; what the
  car logged for the same frames is another thing, and two packs can share the first and differ in the second. A
  run made from a pack records the identity of its log at the time, and is compared with no other. A record that
  names no log (one written before format 6) is bound to none: a comparison of it with a log would rest on the
  pack still holding what it held then, which nothing shows."""
  inputs: dict = run['inputs'] if isinstance(run.get('inputs'), dict) else {}
  recorded = inputs.get('logged')
  here = {'pack_logged_sha256': pack.logged_sha256, 'pack_arrays_sha256': pack.meta.get('arrays_sha256'),
          'pack_recorded_at_build': pack.logged_recorded}
  # the binding is the format's: a file of an older format never recorded one, whatever it has been given to say since
  if run.get('format', FORMAT) < FORMAT or not (isinstance(recorded, dict) and _sha256(recorded.get('sha256')) and _sha256(recorded.get('arrays_sha256'))):
    return {'bound': False, 'run_logged_sha256': None, 'run_arrays_sha256': None, **here,
            'problem': 'the run does not record which log its pack held when it was made (outputs written before format 6 do not): '
                       + 'compared with a log it is not bound to, it is not evidence'}
  same = recorded['sha256'] == pack.logged_sha256 and recorded['arrays_sha256'] == pack.meta.get('arrays_sha256')
  return {'bound': same, 'run_logged_sha256': recorded['sha256'], 'run_arrays_sha256': recorded['arrays_sha256'], **here,
          'problem': None if same else f"the pack's log is not the one the run was made beside: its logged values are {pack.logged_sha256[:16]}, "
                                       + f"the run recorded {recorded['sha256'][:16]}"}


def versus_logged(run: dict, pack: Pack, warmup: int = 100) -> dict:
  """How far a replay is from what the car's own model logged for the same frames.

  Only meaningful when the replayed model is the one that drove: then it measures the replay path (recorded video,
  rebuilt inputs, CPU arithmetic), and bounds how much of any difference between models is the path's own.
  The first `warmup` frames, by position, are left out: the replay starts with an empty history, the car did not.

  Refused, with the reasons, unless the run answers exactly this pack and answered every frame of it validly, the
  log has every field needed in the shape it is written in, and the action times are times on the plan.
  Each metric says how many values it compared and how many were absent from the log. A required metric with no
  value to compare makes the whole comparison invalid: nothing compared is not agreement.
  """
  if not _whole(warmup):
    raise ValueError('warmup must not be negative')
  problems = coverage(run)
  if not _sha256(pack.identity_sha256):
    problems.append('the pack has no identity')
  n = len(pack.frame_id)
  pack_problems = _pack_problems(pack)
  if not problems and not pack_problems:
    inputs = run['inputs']
    asked = inputs['frames_requested']
    if inputs['kind'] != 'pack' or inputs['source_sha256'] != pack.identity_sha256 or inputs['source_frames'] != n or asked > n:
      problems.append('the run does not answer this pack')
    # The pack's hash names the source. What the run says it was asked for is another hash, over the frames chosen,
    # and coverage() has only held the run's hashes to each other. It is made again here from the pack itself: the
    # first frames of it, as many as the run asked for, are the only frames a run of this pack can have been sent.
    elif inputs['sha256'] != runner.set_identity('pack', pack.warped_shape, runner.frame_digests(pack, asked), range(asked)):
      problems.append(f"the run does not answer this pack: the identity it gives for the {asked} frames it was asked for is not that of the "
                      + f"pack's first {asked}")
    elif asked != n:
      problems.append(f"the run answers the first {asked} of the pack's {n} frames: comparison with the log needs all of them")
    elif not np.array_equal(run['frame_id'], pack.frame_id):
      problems.append('the run does not cover every frame of the pack in order')
  problems += pack_problems
  binding = logged_binding(run, pack)
  if binding['problem']:
    problems.append(binding['problem'])
  absent_fields = [name for name in LOGGED_NEEDED if name not in pack.logged]
  if not isinstance(run.get('slices'), dict) or run['slices'].get('plan') is None:
    problems.append('the layout names no plan slice')
  # the run's own account has been held to this already where it could be; said once
  problems += [p for p in reading_problems(run.get('slices'), run.get('output_nelem')) if not any(q.endswith(p) for q in problems)]
  lead_slice = run.get('slices', {}).get('lead_prob') if isinstance(run.get('slices'), dict) else None
  width = run.get('output_nelem')
  if not (isinstance(lead_slice, (list, tuple)) and len(lead_slice) == 2 and _whole(lead_slice[0]) and _whole(lead_slice[1])
          and lead_slice[0] < lead_slice[1] and _whole(width) and lead_slice[1] <= width):
    lead_slice = None   # no lead, or a slice that is no span of the output: the run's own account has said so above, and nothing is read by it
  if lead_slice is not None and 'lead_prob' in pack.logged:
    # the lead is optional, on both sides; where both have it, it is compared, and so has to be what the model's is
    lead = np.asarray(pack.logged['lead_prob'])
    if lead.shape != (n, lead_slice[1] - lead_slice[0]) or lead.dtype.kind != 'f':
      problems.append(f"the pack's logged lead_prob is {lead.dtype} {lead.shape}, not floats of shape {(n, lead_slice[1] - lead_slice[0])}")
  if not pack_problems and not np.isfinite(pack.logged['desired_acceleration'][0]):
    problems.append('the log has no desired acceleration on the first frame, where the smoothing of the request starts')
  result: dict = {'valid': not problems, 'problems': problems, 'evidence': evidence(run), 'logged_binding': binding,
                  'frames_in_pack': n, 'warmup_frames_excluded': min(warmup, n),
                  'frames_compared': 0, 'logged_fields_absent': absent_fields}
  if problems:
    return result
  if n <= warmup:
    result.update({'valid': False, 'problems': [f"the pack's {n} frames are all inside the warmup of {warmup}"]})
    return result
  logged, long_t = pack.logged, pack.packed[:, PACKED_FIELDS['action_t'][0] + 1].astype(np.float64)
  # the acceleration request is smoothed frame to frame, so it is rebuilt over every frame before any is left out
  requested = smooth(requested_acceleration(run, long_t), float(logged['desired_acceleration'][0]))
  keep = slice(warmup, None)
  mine = plan(run['outputs'][keep], run['slices'])
  result['frames_compared'] = len(mine)
  result['requested_acceleration'] = _errors(requested[keep], logged['desired_acceleration'][keep])
  for name, column in (('plan_position_x', POSITION_X), ('plan_velocity_x', VELOCITY_X), ('plan_acceleration_x', ACCELERATION_X)):
    theirs = logged[name.split('_')[1]][keep]
    result[name] = _errors(mine[:, :, column], theirs)
    result[name]['by_horizon_s'] = {f'{T_IDXS[k]:.2f}': _errors(mine[:, k, column], theirs[:, k])['mean_abs_error'] for k in (0, 10, 20, 26, 32)}
  result['plan_requested_acceleration'] = _errors(plan_acceleration(mine[:, :, VELOCITY_X], mine[:, :, ACCELERATION_X], long_t[keep]),
                                                  plan_acceleration(logged['velocity'][keep], logged['acceleration'][keep], long_t[keep]))
  if 'lead_prob' in run['slices'] and 'lead_prob' in logged:
    start, stop = run['slices']['lead_prob']
    result['lead_probability'] = _errors(1 / (1 + np.exp(-run['outputs'][keep][:, start:stop].astype(np.float64))), logged['lead_prob'][keep])
  empty = [name for name in REQUIRED_METRICS if not result[name]['values_compared']]
  if empty:
    result['problems'] = [f"nothing to compare for {name}: every logged value it needs is absent" for name in empty]
    result['valid'] = False
  return result
