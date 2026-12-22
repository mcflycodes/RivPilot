"""Command line for the offline JetLink bench: python -m tools.rivpilot.jetlink_bench <command>. See README.md."""
import argparse
import dataclasses
import decimal
import math
import re
import sys
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tools.rivpilot.jetlink_bench import pins, private, runner, timing
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, SYNTHETIC_NBYTES, SYNTHETIC_SHA256, Backend, BackendError, LinkBackend, ReferenceBackend
from tools.rivpilot.jetlink_bench.backends import SplitReferenceBackend, SyntheticBackend
from tools.rivpilot.jetlink_bench.compare import REPORTED_BY_SERVER, STAND_IN, VERIFIED_LOCALLY


def _number(low: float | None = None, above: float | None = None):
  """An argparse type for a finite float, optionally at least `low` or greater than `above`. NaN and inf compare
  false with everything, so a plain range test lets them through: they are refused by name here."""
  def parse(text: str) -> float:
    try:
      value = float(text)
    except ValueError:
      raise argparse.ArgumentTypeError(f"{text!r} is not a number") from None
    if not math.isfinite(value):
      raise argparse.ArgumentTypeError(f"{text!r} is not a finite number")
    if (low is not None and value < low) or (above is not None and value <= above):
      bound = f"at least {low:g}" if low is not None else f"greater than {above:g}"
      raise argparse.ArgumentTypeError(f"{text!r} is out of range: it must be {bound}")
    return value
  return parse


MAX_US = (2**63 - 1) // 1000   # the longest time a clock here counts or a sleep takes: a signed 64-bit count of nanoseconds


class Micros(float):
  """A time given on the command line, as the whole microseconds it is (`us`); as a float it is those microseconds in
  the unit it was given in."""
  us: int


def micros(text: str, exponent: int, flag: str, least: int = 0) -> Micros:
  """The whole microseconds of a time written as a decimal number of a unit that is 10**exponent of them (6: seconds,
  3: milliseconds). It is worked out from the digits as written, never from a float of them, and a time that falls
  between two microseconds goes to the nearer, an exact half to the even one: the same time written in seconds and
  in milliseconds is the same microseconds. A time that is not a number, is negative, is under `least`, or is more
  than a clock can count is refused here, by name, before anything is asked of anyone."""
  try:
    number = decimal.Decimal(text.strip().replace('_', ''))
  except (decimal.DecimalException, AttributeError):
    raise ValueError(f"{flag} {text!r} is not a number") from None
  if not number.is_finite():
    raise ValueError(f"{flag} {text!r} is not a finite number")
  if number > decimal.Decimal(MAX_US).scaleb(-exponent):   # before it is scaled or rounded: 1e308 is a number, and no time
    raise ValueError(f"{flag} {text!r} is more time than can be counted here (at most {MAX_US} microseconds)")
  try:
    scaled = number.scaleb(exponent)
  except decimal.DecimalException:   # too small, or too far below zero, for the arithmetic: it is refused as what it is below
    scaled = decimal.Decimal(-1 if number < 0 else 0)
  us = int(scaled.to_integral_value(rounding=decimal.ROUND_HALF_EVEN))
  if scaled < 0:
    raise ValueError(f"{flag} {text!r} is out of range: a time is not negative")
  if us < least:
    raise ValueError(f"{flag} {text!r} is out of range: to the nearest microsecond it is {us}, and it must be at least {least}")
  value = Micros(us / 10**exponent)
  value.us = us
  if round(float(value) * 10**exponent) != us:   # the loop is handed the float: it has to be that many microseconds there too
    raise ValueError(f"{flag} {text!r} is more time than can be counted here to the microsecond")
  return value


def _micros_of(value: Any, exponent: int, flag: str, least: int = 0) -> Micros:
  """The same for a value already in hand: one the parser made is kept as it is, and a float a caller built by hand is
  read as the shortest decimal that is that float."""
  if isinstance(value, Micros):
    return value
  try:
    return micros(repr(float(value)), exponent, flag, least)
  except ValueError as e:
    raise SystemExit(str(e)) from None


def _time(exponent: int, flag: str, least: int = 0):
  """An argparse type for a time (micros)."""
  def parse(text: str) -> Micros:
    try:
      return micros(text, exponent, flag, least)
    except ValueError as e:
      raise argparse.ArgumentTypeError(str(e)) from None
  return parse


def _whole(low: int, high: int | None = None):
  """An argparse type for an integer of at least `low` (and at most `high`)."""
  def parse(text: str) -> int:
    try:
      value = int(text)
    except ValueError:
      raise argparse.ArgumentTypeError(f"{text!r} is not a whole number") from None
    if value < low or (high is not None and value > high):
      raise argparse.ArgumentTypeError(f"{text!r} is out of range: it must be at least {low}" + (f" and at most {high}" if high is not None else ''))
    return value
  return parse


def _sha256(text: str) -> str:
  """An argparse type for a model's sha256: 64 lowercase hex digits and nothing else."""
  if not re.fullmatch(r'[0-9a-f]{64}', text):
    raise argparse.ArgumentTypeError(f"{text!r} is not a sha256: 64 lowercase hex digits")
  return text


def _named(text: str) -> str:
  """An argparse type for a path or a name: anything but nothing. An empty path is not 'no path': `--pack ''` would
  run on made-up frames, and `--pack ''` beside `--against` would leave the log out of a comparison, without a word."""
  if not text.strip():
    raise argparse.ArgumentTypeError('an empty value names nothing: give the path or name, or leave the option out')
  return text


# Options that have a default, and when each is used. Given where it would not be used, one is refused like a model
# option is; left out, it takes its default. (option: (default, is it used, where it is used))
BENCH_SETTINGS: dict[str, tuple[Any, Callable[[Any], bool], str]] = {
  'seed': (0, lambda args: not args.pack, 'the made-up frames of a run without --pack'),
  'threads': (8, lambda args: args.backend == 'reference', '--backend reference'),
  'host': ('127.0.0.1', lambda args: args.backend == 'link', '--backend link'),
  'port': (5599, lambda args: args.backend == 'link', '--backend link'),
  'state_tolerance': (0.0, lambda args: bool(args.state_check), '--state-check'),
  'synthetic_latency_ms': (30.0, lambda args: args.backend == 'synthetic', '--backend synthetic'),
  # the reference computes in this process and returns when it has: there is no wait to cut short. The default is
  # worked out from the rate once that is known
  'hold': (None, lambda args: args.backend != 'reference', 'a backend that can be waited on (link, synthetic): the reference answers when it has computed'),
}
COMPARE_SETTINGS: dict[str, tuple[Any, Callable[[Any], bool], str]] = {
  'warmup': (100, lambda args: bool(args.pack), '--pack'),
  'parity_warmup': (0, lambda args: bool(args.against), '--against'),
  'min_frames': (10, lambda args: bool(args.against), '--against'),
}


def _settle(args, settings: dict[str, tuple[Any, Callable[[Any], bool], str]]) -> None:
  """Refuse a setting given where it would not be used, then give each one left out its default."""
  for name, (default, used, where) in settings.items():
    if getattr(args, name, None) is None:
      setattr(args, name, default)
    elif not used(args):
      raise SystemExit(f"--{name.replace('_', '-')} is for {where}: here it would not be used")


def _say(*parts) -> None:
  print(*parts, file=sys.stderr, flush=True)


def _model_files(args) -> dict[str, str | Path]:
  files: dict[str, str | Path] = {part: getattr(args, part) for part in ('onnx', 'vision', 'policy') if getattr(args, part)}
  if not files:
    raise SystemExit('name the model file: --onnx, or --vision and --policy for a split model')
  return files


# Which of the options that say what model runs each way of running uses. One that is given and would not be used is
# refused: it would be read back from the command, or hashed into the result, as part of what ran.
MODEL_OPTIONS = ('model', 'allow_unpinned', 'onnx', 'vision', 'policy', 'sha256', 'nbytes')
USES = {
  'synthetic': (),                                                     # this tool's own model, in this process
  'stand-in': (),                                                      # the same, behind the loopback server
  'reference': ('model', 'allow_unpinned', 'onnx', 'vision', 'policy'),
  'link': ('model', 'allow_unpinned', 'onnx', 'sha256', 'nbytes'),
}
STAND_IN_ONLY = "--stand-in is for --backend link against this tool's loopback server, and names the model itself"


def _file_arguments_problem(args) -> str | None:
  """Do the options given name one model, that this backend runs, with nothing left over?"""
  given = [name for name in MODEL_OPTIONS if getattr(args, name) not in (None, False)]
  flags = lambda names: ', '.join('--' + name.replace('_', '-') for name in names)   # noqa: E731
  if args.stand_in and args.backend != 'link':
    return STAND_IN_ONLY
  way = 'stand-in' if args.stand_in else args.backend
  unused = [name for name in given if name not in USES[way]]
  if unused:
    reason = {'synthetic': 'the synthetic model has no files and no other name', 'stand-in': STAND_IN_ONLY,
              'reference': 'the reference runs files named here', 'link': 'a server is asked for one model by the hash of one --onnx'}[way]
    return f"{reason}: {flags(unused)} would not be used"
  if 'model' in given and 'allow_unpinned' in given:
    return '--allow-unpinned is for a model this tool has no pin for: with --model it would not be used'
  files = [name for name in given if name in ('onnx', 'vision', 'policy')]
  if 'onnx' in files and len(files) > 1:
    return f"a model is one --onnx, or a --vision and a --policy: --onnx with {flags(files[1:]).replace(', ', ' and ')} names files that would not all run"
  if files in (['vision'], ['policy']):
    return f"a split model is a --vision and a --policy: only --{files[0]} was given"
  by_hash = [name for name in given if name in ('sha256', 'nbytes')]
  if by_hash and (files or 'model' in given):
    return '--sha256 and --nbytes name a model a server already has, unpinned and with no file: here they would not be used'
  if by_hash and len(by_hash) != 2:
    return '--sha256 and --nbytes go together'
  return None


def _identity(args, pinned: dict) -> tuple[str | None, int | None, dict[str, str]]:
  """Hold the named model files to the pin, or say plainly that the run is unpinned.
  Returns the ONNX's sha256 and size (what a server is asked for) and the sha256 of every file that makes the model."""
  files: dict[str, str | Path] = _model_files(args) if args.backend == 'reference' or args.onnx else {}
  if args.model:
    entry = pins.model(args.model, pinned)
    if files:
      measured = pins.verify_model(args.model, files, pinned)
      _say(f"{args.model}: {', '.join(f'{part} {sha[:16]} matches the pin' for part, (sha, _n) in measured.items())}")
    onnx = entry['files'].get('onnx')
    hashes = {part: f['sha256'] for part, f in entry['files'].items()}
    return (onnx['sha256'], onnx['nbytes'], hashes) if onnx else (None, None, hashes)
  if not args.allow_unpinned:
    raise SystemExit('give --model with a pinned model key, or --allow-unpinned to run a file this tool has no hash for')
  measured = {part: pins.sha256_file(path) for part, path in files.items()}
  hashes = {part: sha for part, (sha, _n) in measured.items()}
  named = hashes or ({'onnx': args.sha256} if args.sha256 else {})
  for key, entry in pinned['models'].items():
    # a pinned model's files are that model: a result that carried them under another name would not say what ran
    if named == {part: f['sha256'] for part, f in entry['files'].items()}:
      raise SystemExit(f"these are the pinned files of {key}: run them as --model {key}, not as an unpinned model")
  if 'onnx' in measured:
    return (*measured['onnx'], hashes)
  return args.sha256, args.nbytes, hashes or ({'onnx': args.sha256} if args.sha256 else {})


def _backend(args, pinned: dict, frames: tuple[tuple[int, ...], int] | None = None) -> tuple[Backend, dict[str, str], str]:
  """The backend, the sha256 of each model file, and how those hashes are known to be the model that ran."""
  synthetic = {'synthetic': SYNTHETIC_SHA256}
  if args.stand_in and (args.backend != 'link' or args.model or args.onnx or args.sha256 or args.nbytes or args.allow_unpinned):
    raise SystemExit('--stand-in is for --backend link against this tool\'s loopback server, and names the model itself')
  if args.sha256 == SYNTHETIC_SHA256 or args.model == 'synthetic':
    raise SystemExit("the synthetic model's name and hash are reserved for this tool's stand-in: ask for it with --stand-in, which marks the result as its")
  if args.backend == 'synthetic':
    return SyntheticBackend(latency_ms=lambda index: args.synthetic_latency_ms), synthetic, STAND_IN
  if not args.jetlink_dir:
    raise SystemExit('--jetlink-dir is needed for the reference and the link: the pinned JetLink checkout (see fetch-upstream)')
  _say(f"JetLink checkout at the pinned commit {pins.verify_checkout(args.jetlink_dir, pinned)[:12]}")
  progress = lambda stage, fraction, message: _say(f"  {stage:<8} {fraction * 100:5.1f}%  {message}")   # noqa: E731
  if args.stand_in:
    link = LinkBackend(args.host, args.port, SYNTHETIC_SHA256, SYNTHETIC_NBYTES, args.jetlink_dir, None, 'synthetic', progress=progress, stand_in=True)
    return link, synthetic, STAND_IN
  sha256, nbytes, hashes = _identity(args, pinned)
  name = args.model or 'unpinned'
  if args.backend == 'reference':
    if args.vision or args.policy:
      return SplitReferenceBackend(args.vision, args.policy, args.jetlink_dir, args.threads, name), hashes, VERIFIED_LOCALLY
    return ReferenceBackend(args.onnx, args.jetlink_dir, args.threads, name), hashes, VERIFIED_LOCALLY
  if sha256 is None or nbytes is None:
    raise SystemExit('the link needs a model identity: --model, or --allow-unpinned with --onnx or --sha256 and --nbytes')
  if SYNTHETIC_SHA256 in hashes.values():
    raise SystemExit("the synthetic model's hash is reserved for this tool's stand-in: ask for it with --stand-in")
  # Hashing a local file shows the file is the pinned one. It does not show what the server computes with: that
  # the server holds this hash is the server's word, whether or not the file was uploaded from here.
  link = LinkBackend(args.host, args.port, sha256, nbytes, args.jetlink_dir, args.onnx, name, progress=progress, frames=frames)
  return link, hashes, REPORTED_BY_SERVER


def _fresh(*paths: str | None) -> None:
  """Refuse now, before any work, a result path that is inside the checkout, already taken, under something that is
  not a directory, or in the way of another result of the same run. The paths are compared as they resolve: two
  spellings of one file, or of it through a link, are one file, and it would be written once and then refused.
  They are compared too by where they stand (private.footing): names that differ only in case are one file on a
  volume that does not tell case apart, and are refused on every volume."""
  resolved: list[tuple[str, Path, tuple]] = []
  for path in paths:
    if not path:
      continue
    place = private.outside_checkout(path)
    try:
      taken = place.exists()
    except OSError as e:   # a name or a path too long to ask about
      raise SystemExit(f"{path} cannot be written: {e}") from e
    if taken:
      raise SystemExit(f"{path} exists: results are never overwritten, choose a new path")
    blocked = private.unwritable(path)
    if blocked is not None:
      raise SystemExit(f"{path} cannot be written: {blocked}")
    anchor, names = private.footing(place)
    for other, taken, (their_anchor, their_names) in resolved:
      if place == taken:
        raise SystemExit(f"{other} and {path} are the same file ({place}): each result needs a path of its own")
      if place in taken.parents or taken in place.parents:
        inner, outer = (other, path) if place in taken.parents else (path, other)
        raise SystemExit(f"{inner} lies under {outer}: one result cannot be a file and the directory that holds another")
      if anchor == their_anchor and names[:len(their_names)] == their_names[:len(names)]:
        # one stands where the other does, or beneath it, once case is left out of their names
        raise SystemExit(f"{other} and {path} differ only in the case of their names, and are one file, or one inside the other, on a volume that "
                         + 'does not tell case apart: give each result a name that differs by more than case')
    resolved.append((path, place, (anchor, names)))


def cmd_bench(args) -> int:
  pinned = pins.load()
  thresholds = dataclasses.replace(timing.Thresholds.from_pins(pinned), rate_hz=args.rate)
  # the argument types have refused NaN, inf and out-of-range values; this is the same again for a caller who built args by hand
  numbers = [value for value in (args.rate, args.state_tolerance, args.synthetic_latency_ms, args.hold) if value is not None]
  if not all(math.isfinite(value) for value in numbers) or args.rate < 0 or (args.n is not None and args.n <= 0) or (args.hold is not None and args.hold <= 0):
    raise SystemExit('--rate must not be negative, --n and --hold must be positive, and every number must be finite')
  # a count of frames is one a sequence can have: past that there is nothing to make, and it is said here, not found out
  # in making it after a backend has been asked for
  for flag, count in (('--n', args.n), ('--warmup', args.warmup), ('--state-check', args.state_check)):
    if count is not None and count > sys.maxsize:
      raise SystemExit(f"{flag} {count} is more frames than can be counted here (at most {sys.maxsize})")
  # a rate can be a finite positive number and still give no frame period: 1e-309 Hz is one frame every infinity seconds
  rate_problem = thresholds.problem(args.n or 1)
  if rate_problem:
    raise SystemExit(f"--rate: {rate_problem}")
  if args.hold is not None and not math.isfinite(args.hold * 1e6):
    raise SystemExit('--hold is not a time the loop can count')
  if args.require_hold and not args.rate > 0:
    raise SystemExit('--require-hold needs a paced run: --rate 0 measures throughput and tests no deadline')
  if args.require_hold and not thresholds.comma_cadence:
    raise SystemExit(f"--require-hold asks what a comma would do, and a comma runs its model at {thresholds.comma_rate_hz:g} Hz: "
                     + f"the handover rules say nothing about a run paced at {args.rate:g} Hz")
  files_problem = _file_arguments_problem(args)
  if files_problem:
    raise SystemExit(files_problem)
  _settle(args, BENCH_SETTINGS)
  # the two times of the stand-in's own making, each as the whole microseconds it was written as: held against each
  # other they are two counts, not two floats of different units
  if args.hold is not None:
    args.hold = _micros_of(args.hold, 6, '--hold', least=1)
  if args.synthetic_latency_ms is not None:
    args.synthetic_latency_ms = _micros_of(args.synthetic_latency_ms, 3, '--synthetic-latency-ms')
  _fresh(args.out, args.save_outputs)
  identity = private.runner_identity()
  identity.update({'run_id': uuid.uuid4().hex, 'started_utc': datetime.now(UTC).isoformat(timespec='seconds')})
  if identity['dirty'] is not False:
    _say('note: the checkout has local changes (or is not a git checkout); the result records that')
  if args.save_outputs and identity['revision'] is None:
    raise SystemExit('--save-outputs needs this tool to run from a git checkout: outputs that cannot name the revision that made them are not written')
  # Everything that can be decided here is decided before a backend is made: making one can reach a server, ask it
  # for an engine and send it the model file, and a request that was never going to run should cost a server nothing.
  source: Any = None
  if args.pack:
    from tools.rivpilot.jetlink_bench.pack import Pack
    try:
      source = Pack(args.pack, verify=True)
    except (ValueError, OSError, KeyError) as e:
      raise SystemExit(f"cannot use the pack: {e}") from e
    inputs = source.describe()
    if not inputs['continuity']['continuous']:
      raise SystemExit('the pack is not one continuous stretch: ' + '; '.join(inputs['continuity']['problems']))
    # the stand-in's frames are this tool's own, whichever side of a link it runs on: no server has to be asked their shape
    stand_in = args.backend == 'synthetic' or (args.backend == 'link' and args.stand_in)
    if stand_in and source.warped_shape != tuple(SYNTHETIC_LAYOUT.warped_shape):
      raise SystemExit(f"the pack holds {source.warped_shape} frames, the model takes {tuple(SYNTHETIC_LAYOUT.warped_shape)}")
  else:
    inputs = {'source': 'synthetic random frames'}
  available = len(source) if source is not None else args.n or 1200
  requested = available if args.n is None else args.n
  if requested > available:
    raise SystemExit(f"--n {requested} is more than the {available} frames there are")
  if args.warmup >= requested:
    raise SystemExit(f"--warmup {args.warmup} leaves none of the {requested} frames to time")
  if args.state_check and not 2 <= args.state_check <= available:
    raise SystemExit(f"--state-check {args.state_check}: it needs at least 2 frames and the source has {available}")
  rate_problem = thresholds.problem(requested)   # again, now that the length of the run is known
  if rate_problem:
    raise SystemExit(f"--rate: {rate_problem}")
  try:
    # what the pack's frames are, for a backend that can hold a model file to them before it asks anyone anything
    backend, model, verification = _backend(args, pinned, None if source is None else (tuple(source.warped_shape), int(source.packed.shape[1])))
  except (BackendError, pins.PinError) as e:
    _say(f"cannot start: {e}")
    return 2
  try:
    if source is not None:
      if source.warped_shape != backend.layout.warped_shape:   # for a real model, the one thing only the backend can say
        raise SystemExit(f"the pack holds {source.warped_shape} frames, the model takes {backend.layout.warped_shape}")
    else:
      source = runner.SyntheticSource(backend.layout, available, args.seed)
    digests = runner.frame_digests(source, requested)
    inputs.update(runner.input_identity(source, requested, digests))
    hold = args.hold if args.hold is not None else (thresholds.lost_s if args.rate > 0 else 60.0)
    state = None
    if args.state_check:
      state = runner.state_check(backend, source, args.state_check, args.state_tolerance)
      _say(f"state check over {state['frames']} frames: {'passed' if state['passed'] else 'FAILED'}",
           f"(reset error {state['reset_max_abs_error']:.3g}; carry {state['carry_max_abs_difference']:.3g} and history",
           f"{state['history_max_abs_difference']:.3g} must exceed {state['effect_must_exceed']:.3g})")
    frames, outputs = runner.run(backend, source, thresholds, requested, hold, keep_outputs=bool(args.save_outputs))
    # what was asked for is one identity; what was sent and what was answered are two more, and differ in any run that is not whole
    inputs.update(runner.coverage_identity(inputs, source.warped_shape, digests, frames))
    result = runner.report(backend, frames, thresholds, args.warmup, state, inputs, requested, args.require_hold, model, identity, verification)
    result['hold_s'] = hold
  except BackendError as e:
    _say(f"backend failure: {e}")
    return 2
  finally:
    backend.close()
  summary, verdict = result['summary'], result['verdict']
  # The run's account of itself is held to the checks `compare` makes of saved outputs before anything of it is
  # reported: the part that says what ran in every case, all of it when outputs are to be kept. A run that would be
  # refused there is not printed, written or saved here.
  from tools.rivpilot.jetlink_bench import compare
  account = compare.record(backend.layout, backend.info, inputs, model, identity, requested, summary['mode'], verdict, verification,
                           timing.account(frames, thresholds))
  result['timing_account'] = account['timing']
  refusals = compare.provenance(account, 'the run') if args.save_outputs else compare.model_account_problems(account)
  if refusals:
    _say('nothing is reported: the run does not say consistently what ran: ' + '; '.join(refusals))
    return 2
  latency = summary['latency_ms']
  _say(f"backend: {private.dumps(backend.info, indent=None)}")
  _say(f"model files: {verification}")
  logged: Any = inputs.get('logged')
  if logged:
    # three hashes of inputs, each called what it is: the whole pack, the frames of it asked for, the frames a backend took
    _say(f"pack: source {inputs['source_sha256'][:16]} ({inputs['source_frames']} frames); asked for {inputs['sha256'][:16]} ({requested} frames);",
         f"sent {(inputs['sent_sha256'] or 'nothing')[:16]} ({inputs['frames_sent']} frames)")
    _say(f"the log beside the source: {logged['sha256'][:16]} (arrays {logged['arrays_sha256'][:16]})")
  counts = ', '.join(f"{k} {v}" for k, v in summary['counts'].items() if v)
  _say(f"{summary['mode']} run, {summary['frames']} of {requested} frames at {args.rate:g} Hz: {counts}")
  _say(f"frames: {requested} asked for, {inputs['frames_sent']} sent, {inputs['frames_skipped']} skipped, {inputs['frames_not_reached']} not reached,",
       f"{inputs['frames_answered']} answered")
  if inputs['frames_attempted'] != inputs['frames_sent']:
    _say(f"of {inputs['frames_attempted']} frames the bench tried to send, {inputs['frames_not_sent']} failed before anything was written and",
         f"{inputs['frames_send_unknown']} failed in the send: how much of those reached the host is not known")
  if latency:
    _say('send to reply ms: ' + '  '.join(f"{key} {latency[key]:.2f}" for key in ('mean', 'p50', 'p90', 'p95', 'p99', 'p99.9', 'max')))
  if summary['mode'] == 'cadence':
    from_slot, slip = summary['slot_to_reply_ms'], summary['send_slip_ms']
    if from_slot:
      _say('slot to reply ms: ' + '  '.join(f"{key} {from_slot[key]:.2f}" for key in ('mean', 'p50', 'p90', 'p95', 'p99', 'p99.9', 'max')),
           f"(send slip p50 {slip['p50']:.2f}, max {slip['max']:.2f})" if slip else '')
    kept = summary['cadence']
    _say(f"the {kept['rate_hz']:g} Hz cadence asked for ({kept['slot_ms']:g} ms slots): {kept['missed']} of {kept['frames']} frames missed",
         f"({kept['replies_after_their_slot']} answered after their slot, {kept['slots_not_sent']} slots not sent,",
         f"{kept['frames_without_a_valid_reply']} without a valid reply)")
    _say(f"the pinned policy (a comma's at {thresholds.comma_rate_hz:g} Hz): {summary['missed_deadlines']} of {summary['frames']} frames not answered within",
         f"{thresholds.late_ms:g} ms of the slot (over the {thresholds.budget_ms:g} ms budget: {summary['over_budget']})")
    if summary['comma_cadence']:
      _say(f"handovers a comma would have made: {len(summary['handovers'])}; lost-link frames {summary['lost_link_frames']},",
           f"shorter timeouts {summary['timeouts_short_of_lost_link']}")
      if summary['would_hold_big_model'] is None:
        _say('whether a comma would have held: unavailable (no frame got a valid reply and no handover was seen)')
      if summary['handovers']:
        first = summary['handovers'][0]
        _say(f"the first at frame {first['frame_of_model']} of the model (slot {first['index']}), by the rule '{first['rule']}'")
    else:
      _say(f"handover rules {summary['handover_rules']}")
  else:
    _say('throughput only: no pause between frames, no deadline tested; this does not show that a 20 Hz cadence can be kept')
  for problem in verdict['problems']:
    _say(f"REJECTED: {problem}")
  # The paths were free and writable when the run began. That can stop being so while it runs: what then was not
  # written is said, for each file, and the run is not reported as one whose results were kept.
  lost = []
  if args.out:
    try:
      private.write_json(args.out, result)
    except OSError as e:
      lost.append(f"the report was not written to {args.out}: {e}")
  if args.save_outputs and outputs is not None:
    from tools.rivpilot.jetlink_bench.compare import save_outputs
    by_index = {f.index: f for f in frames}
    kept = sorted(by_index)
    try:
      save_outputs(args.save_outputs, outputs[kept], [by_index[i].frame_id for i in kept], [by_index[i].status for i in kept], backend.layout,
                   backend.info, inputs, model, identity, requested, summary['mode'], verdict, verification,
                   frames=[by_index[i] for i in kept], thresholds=thresholds)
    except OSError as e:
      lost.append(f"the outputs were not written to {args.save_outputs}: {e}")
    else:
      if not verdict['passed']:
        _say(f"the outputs in {args.save_outputs} are from a rejected run and say so: compare will not accept them")
  if lost:
    for what in lost:
      _say(f"NOT WRITTEN: {what}")
    _say('the run was made and its results are above; what was to be kept of it was not all kept')
    return 2
  return 0 if verdict['passed'] else 1


def cmd_pins(args) -> int:
  pinned = pins.load()
  jetlink = pinned['jetlink']
  print(f"JetLink {jetlink['tag']} {jetlink['commit']} (protocol {jetlink['protocol']}, server onnxruntime {jetlink['server_onnxruntime']})")
  for key, entry in pinned['models'].items():
    files = ', '.join(f"{part} {f['sha256'][:16]} {f['nbytes']} bytes" for part, f in entry['files'].items())
    print(f"  {key:<16} {entry['role']:<8} {entry['layout']:<8} {files}")
  try:
    if args.jetlink_dir:
      print(f"checkout {args.jetlink_dir}: at the pinned commit {pins.verify_checkout(args.jetlink_dir, pinned)[:12]}")
    for item in args.check or []:
      key, _, path = item.partition('=')
      part, _, path = path.rpartition(':')
      sha256, nbytes = pins.verify_file(path, pins.model(key, pinned)['files'][part or 'onnx'])
      print(f"{key} {part or 'onnx'}: {sha256} ({nbytes} bytes) matches the pin")
  except pins.PinError as e:
    _say(f"pin mismatch: {e}")
    return 1
  return 0


def cmd_fetch(args) -> int:
  try:
    print(pins.fetch_checkout(args.directory))
  except pins.PinError as e:
    _say(str(e))
    return 1
  return 0


def cmd_loopback(args) -> int:
  from tools.rivpilot.jetlink_bench.loopback import LoopbackServer
  try:
    server = LoopbackServer(args.jetlink_dir, args.host, args.port, latency_ms=lambda index: args.latency_ms)
  except BackendError as e:
    _say(f"cannot start: {e}")
    return 2
  with server:
    _say(f"synthetic JetLink stand-in on {args.host}:{server.port}; Ctrl-C stops it")
    try:
      while True:
        time.sleep(1)
    except KeyboardInterrupt:
      return 0


def cmd_make_pack(args) -> int:
  from tools.rivpilot.jetlink_bench.segment import make_pack
  _fresh(args.out)
  try:
    meta = make_pack(args.segment, args.out, args.label, Path(args.schema_dir) if args.schema_dir else None,
                     Path(args.car_schema_dir) if args.car_schema_dir else None, args.lat_action_t, args.long_action_t, args.max_frames, args.skip_frames)
  except ValueError as e:
    _say(f"no pack written: {e}")
    return 2
  drops = meta['notes']['continuity']
  _say(f"{meta['frames']} frames written to {args.out} (identity {meta['identity_sha256'][:16]});",
       f"{drops['frames_without_a_model_run']} camera frames had no model run in {drops['gaps']} gaps, largest {drops['largest_gap_frames']}")
  return 0


def cmd_compare(args) -> int:
  from tools.rivpilot.jetlink_bench import compare
  if not args.against and not args.pack:
    raise SystemExit('nothing to compare with: give --against, --pack or both')
  _settle(args, COMPARE_SETTINGS)
  _fresh(args.out)
  try:
    run = compare.load_outputs(args.outputs)
    result: dict = {'outputs': run['name'], 'backend': run['backend'], 'model': run['model'], 'model_verification': run['verification'],
                    'inputs': run['inputs'], 'runner': run['runner'], 'mode': run['mode'], 'run_verdict': run['verdict'],
                    # what the outputs file can and cannot be evidence of, and the account of its times: checked against the
                    # times kept in the file by either comparison below, and all null for a file that kept none
                    'evidence': compare.evidence(run), 'timing': compare.timing_account(run), 'compared_by': private.runner_identity()}
    if args.against:
      result['parity'] = compare.parity(run, compare.load_outputs(args.against), args.parity_warmup, args.min_frames)
    if args.pack:
      result['versus_logged'] = compare.versus_logged(run, compare.load_pack(args.pack), args.warmup)
  except (ValueError, OSError, KeyError) as e:
    _say(f"cannot compare: {e}")
    return 2
  if args.out:
    try:
      private.write_json(args.out, result)
    except OSError as e:
      _say(f"NOT WRITTEN: the comparison was made and its report was not written to {args.out}: {e}")
      return 2
  else:
    print(private.dumps(result))
  parity = result.get('parity', {})
  for what, claim in (('timing', result['evidence']['timing']), ('logged binding', result['evidence']['logged_binding'])):
    if not claim['available']:
      _say(f"note: {what} unavailable: {claim['reason']}")
  if parity:
    other = parity['evidence']['b']['timing']
    if not other['available']:
      _say(f"note: timing of the outputs compared against unavailable: {other['reason']}")
    if parity['outcome'] == compare.DISAGREED:
      # measured, and found apart: the figures are in the report. Not the same thing as a comparison that was not made
      _say(f"parity measured over {parity['frames_compared']} frames:", '; '.join(
        f"{name} max abs error {s['max_abs_error']:.3g} of {s['largest_value']:.3g}"
        + ('' if s['correlation'] is None else f", correlation {s['correlation']:.4f}") for name, s in parity['slices'].items() if not s['passed']))
  bound = result.get('versus_logged', {}).get('logged_binding')
  if bound and bound['bound']:
    _say(f"the log compared with: {bound['pack_logged_sha256'][:16]} (arrays {bound['pack_arrays_sha256'][:16]}), the one the run was made beside")
  for problem in parity.get('disagreements', []):
    _say(f"DISAGREED: {problem}")
  problems = parity.get('refusals', []) + result.get('versus_logged', {}).get('problems', [])
  for problem in problems:
    _say(f"REJECTED: {problem}")
  return 1 if problems or parity.get('disagreements') else 0


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(prog='python -m tools.rivpilot.jetlink_bench', description=__doc__)
  commands = parser.add_subparsers(dest='command', required=True)

  p = commands.add_parser('pins', help='print the pinned JetLink release and models; verify a checkout or model files')
  p.add_argument('--jetlink-dir', type=_named)
  p.add_argument('--check', action='append', metavar='KEY=[PART:]PATH', help='hold a model file to its pin; PART is onnx, vision or policy')
  p.set_defaults(run=cmd_pins)

  p = commands.add_parser('fetch-upstream', help='clone JetLink at the pinned tag and verify the commit')
  p.add_argument('directory', type=_named)
  p.set_defaults(run=cmd_fetch)

  p = commands.add_parser('loopback', help='serve the synthetic model over TCP, standing in for a JetLink server')
  p.add_argument('--jetlink-dir', required=True, type=_named)
  p.add_argument('--host', default='127.0.0.1', type=_named)
  p.add_argument('--port', type=_whole(0, 65535), default=5599)
  p.add_argument('--latency-ms', type=_number(low=0), default=0.0)
  p.set_defaults(run=cmd_loopback)

  p = commands.add_parser('bench', help='send frames to a backend at a pace, score every reply, optionally check state handling')
  p.add_argument('--backend', choices=('synthetic', 'reference', 'link'), required=True)
  p.add_argument('--jetlink-dir', type=_named, help='the pinned JetLink checkout (reference and link)')
  p.add_argument('--model', type=_named, help='a pinned model key: its files are hashed and held to pins.json')
  p.add_argument('--allow-unpinned', action='store_true')
  p.add_argument('--onnx', type=_named, help='the model file: run by the reference, uploaded by the link if the server lacks it')
  p.add_argument('--vision', type=_named)
  p.add_argument('--policy', type=_named)
  p.add_argument('--sha256', type=_sha256, help='link, unpinned, no file: a model the server already has')
  p.add_argument('--nbytes', type=_whole(1))
  p.add_argument('--stand-in', action='store_true', help="link only: the server is this tool's loopback stand-in; ask it for its synthetic model")
  p.add_argument('--host', type=_named, help='link only (default: 127.0.0.1)')
  p.add_argument('--port', type=_whole(1, 65535), help='link only (default: 5599)')
  p.add_argument('--threads', type=_whole(1), help='reference only (default: 8)')
  p.add_argument('--pack', type=_named, help='an input pack directory; without it, deterministic random frames')
  p.add_argument('--seed', type=_whole(0), help='of the random frames of a run without --pack (default: 0)')
  p.add_argument('--n', type=_whole(1), help='frames to send (default: the whole pack, or 1200 random frames)')
  p.add_argument('--rate', type=_number(low=0), default=20.0, help='Hz, a cadence run; 0 is a throughput run: no pause between frames, no deadline tested')
  p.add_argument('--hold', type=_time(6, '--hold', least=1),
                 help='seconds the bench waits for a reply (default: the lost-link time paced, 60 unpaced); a shorter wait that expires is a timeout')
  p.add_argument('--warmup', type=_whole(0), default=10,
                 help='the first frames, by position, left out of the time statistics only (never out of the counts, the deadlines or the verdict)')
  p.add_argument('--state-check', type=_whole(0), default=0, metavar='FRAMES', help='check reset and state feedback over this many frames first')
  p.add_argument('--state-tolerance', type=_number(low=0),
                 help='with --state-check: largest output difference two runs after a reset may show (default: 0)')
  p.add_argument('--synthetic-latency-ms', type=_time(3, '--synthetic-latency-ms'), help='synthetic only (default: 30)')
  p.add_argument('--require-hold', action='store_true',
                 help="runs at the comma's own cadence only (the pinned rate): fail if a comma would have handed back to the small model")
  p.add_argument('--out', type=_named, help='write the full result as JSON: a new path outside the checkout')
  p.add_argument('--save-outputs', type=_named, help='write every output vector as .npz, for `compare`: a new path outside the checkout')
  p.set_defaults(run=cmd_bench)

  p = commands.add_parser('make-pack', help='turn recorded segment directories into one input pack')
  p.add_argument('segment', nargs='+', type=_named, help='a segment directory, or consecutive ones of one drive in order')
  p.add_argument('--out', required=True, type=_named, help='the pack directory to make: a new path outside the checkout')
  p.add_argument('--label', default='')
  p.add_argument('--schema-dir', type=_named)
  p.add_argument('--car-schema-dir', type=_named)
  p.add_argument('--lat-action-t', type=_number(above=0))
  p.add_argument('--long-action-t', type=_number(above=0))
  p.add_argument('--skip-frames', type=_whole(0), default=0, help='leave out this many frames from the start')
  p.add_argument('--max-frames', type=_whole(1))
  p.set_defaults(run=cmd_make_pack)

  p = commands.add_parser('compare', help="hold a run's outputs to another run's, or to what the car logged")
  p.add_argument('outputs', type=_named)
  p.add_argument('--against', type=_named, help='another run of the same frames: parity between backends')
  p.add_argument('--pack', type=_named, help="the pack the run replayed: compare with the car's logged model output")
  p.add_argument('--warmup', type=_whole(0),
                 help='with --pack: the first frames, by position, left out of the comparison with the log (default: 100)')
  p.add_argument('--parity-warmup', type=_whole(0), help='with --against: the first frames, by position, left out of the parity (default: 0)')
  p.add_argument('--min-frames', type=_whole(1), help='with --against: fewest frames a parity verdict may rest on (default: 10)')
  p.add_argument('--out', type=_named)
  p.set_defaults(run=cmd_compare)

  args = parser.parse_args(argv)
  try:
    return args.run(args)
  except (private.PrivateOutputError, FileExistsError) as e:
    _say(str(e))
    return 2
