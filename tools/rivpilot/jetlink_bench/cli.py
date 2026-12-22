"""Command line for the offline JetLink bench: python -m tools.rivpilot.jetlink_bench <command>. See README.md."""
import argparse
import dataclasses
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from tools.rivpilot.jetlink_bench import pins, private, runner, timing
from tools.rivpilot.jetlink_bench.backends import Backend, BackendError, LinkBackend, ReferenceBackend, SplitReferenceBackend, SyntheticBackend


def _say(*parts) -> None:
  print(*parts, file=sys.stderr, flush=True)


def _model_files(args) -> dict[str, str | Path]:
  files: dict[str, str | Path] = {part: getattr(args, part) for part in ('onnx', 'vision', 'policy') if getattr(args, part)}
  if not files:
    raise SystemExit('name the model file: --onnx, or --vision and --policy for a split model')
  return files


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
  if 'onnx' in measured:
    return (*measured['onnx'], hashes)
  return args.sha256, args.nbytes, hashes or ({'onnx': args.sha256} if args.sha256 else {})


def _backend(args, pinned: dict) -> tuple[Backend, dict[str, str]]:
  if args.backend == 'synthetic':
    return SyntheticBackend(latency_ms=lambda index: args.synthetic_latency_ms), {'synthetic': 'synthetic'}
  if not args.jetlink_dir:
    raise SystemExit('--jetlink-dir is needed for the reference and the link: the pinned JetLink checkout (see fetch-upstream)')
  _say(f"JetLink checkout at the pinned commit {pins.verify_checkout(args.jetlink_dir, pinned)[:12]}")
  sha256, nbytes, hashes = _identity(args, pinned)
  name = args.model or 'unpinned'
  if args.backend == 'reference':
    if args.vision or args.policy:
      return SplitReferenceBackend(args.vision, args.policy, args.jetlink_dir, args.threads, name), hashes
    return ReferenceBackend(args.onnx, args.jetlink_dir, args.threads, name), hashes
  if sha256 is None or nbytes is None:
    raise SystemExit('the link needs a model identity: --model, or --allow-unpinned with --onnx or --sha256 and --nbytes')
  return LinkBackend(args.host, args.port, sha256, nbytes, args.jetlink_dir, args.onnx, name,
                     progress=lambda stage, fraction, message: _say(f"  {stage:<8} {fraction * 100:5.1f}%  {message}")), hashes


def _fresh(*paths: str | None) -> None:
  """Refuse now, before any work, a result path that is inside the checkout or already taken."""
  for path in paths:
    if path and private.outside_checkout(path).exists():
      raise SystemExit(f"{path} exists: results are never overwritten, choose a new path")


def cmd_bench(args) -> int:
  pinned = pins.load()
  thresholds = dataclasses.replace(timing.Thresholds.from_pins(pinned), rate_hz=args.rate)
  if args.rate < 0 or (args.n is not None and args.n <= 0) or (args.hold is not None and args.hold <= 0):
    raise SystemExit('--rate must not be negative, and --n and --hold must be positive')
  if args.require_hold and args.rate <= 0:
    raise SystemExit('--require-hold needs a paced run: --rate 0 measures throughput and tests no deadline')
  _fresh(args.out, args.save_outputs)
  identity = private.runner_identity()
  identity.update({'run_id': uuid.uuid4().hex, 'started_utc': datetime.now(UTC).isoformat(timespec='seconds')})
  if identity['dirty'] is not False:
    _say('note: the checkout has local changes (or is not a git checkout); the result records that')
  try:
    backend, model = _backend(args, pinned)
  except (BackendError, pins.PinError) as e:
    _say(f"cannot start: {e}")
    return 2
  try:
    if args.pack:
      from tools.rivpilot.jetlink_bench.pack import Pack
      source = Pack(args.pack, verify=True)
      if source.warped_shape != backend.layout.warped_shape:
        raise SystemExit(f"the pack holds {source.warped_shape} frames, the model takes {backend.layout.warped_shape}")
      inputs = source.describe()
      if not inputs['continuity']['continuous']:
        raise SystemExit('the pack is not one continuous stretch: ' + '; '.join(inputs['continuity']['problems']))
    else:
      source = runner.SyntheticSource(backend.layout, args.n or 1200, args.seed)
      inputs = {'source': 'synthetic random frames'}
    requested = len(source) if args.n is None else args.n
    if requested > len(source):
      raise SystemExit(f"--n {requested} is more than the {len(source)} frames there are")
    inputs.update(runner.input_identity(source, requested))
    hold = args.hold if args.hold is not None else (thresholds.lost_s if args.rate > 0 else 60.0)
    state = None
    if args.state_check:
      state = runner.state_check(backend, source, args.state_check, args.state_tolerance)
      _say(f"state check over {state['frames']} frames: {'passed' if state['passed'] else 'FAILED'}",
           f"(reset error {state['reset_max_abs_error']:.3g}; carry {state['carry_max_abs_difference']:.3g} and history",
           f"{state['history_max_abs_difference']:.3g} must exceed {state['effect_must_exceed']:.3g})")
    frames, outputs = runner.run(backend, source, thresholds, requested, hold, keep_outputs=bool(args.save_outputs))
    result = runner.report(backend, frames, thresholds, args.warmup, state, inputs, requested, args.require_hold, model, identity)
    result['hold_s'] = hold
  except BackendError as e:
    _say(f"backend failure: {e}")
    return 2
  finally:
    backend.close()
  summary, verdict = result['summary'], result['verdict']
  latency = summary['latency_ms']
  _say(f"backend: {private.dumps(backend.info, indent=None)}")
  counts = ', '.join(f"{k} {v}" for k, v in summary['counts'].items() if v)
  _say(f"{summary['mode']} run, {summary['frames']} of {requested} frames at {args.rate:g} Hz: {counts}")
  if latency:
    _say('send to reply ms: ' + '  '.join(f"{key} {latency[key]:.2f}" for key in ('mean', 'p50', 'p90', 'p95', 'p99', 'p99.9', 'max')))
  if summary['mode'] == 'cadence':
    from_slot, slip = summary['slot_to_reply_ms'], summary['send_slip_ms']
    if from_slot:
      _say('slot to reply ms: ' + '  '.join(f"{key} {from_slot[key]:.2f}" for key in ('mean', 'p50', 'p90', 'p95', 'p99', 'p99.9', 'max')),
           f"(send slip p50 {slip['p50']:.2f}, max {slip['max']:.2f})" if slip else '')
    _say(f"missed deadlines: {summary['missed_deadlines']} of {summary['frames']} (over {thresholds.budget_ms:g} ms from the slot: {summary['over_budget']});",
         f"handovers a comma would have made: {len(summary['handovers'])}; lost-link frames {summary['lost_link_frames']},",
         f"shorter timeouts {summary['timeouts_short_of_lost_link']}")
  else:
    _say('throughput only: no pause between frames, no deadline tested; this does not show that a 20 Hz cadence can be kept')
  for problem in verdict['problems']:
    _say(f"REJECTED: {problem}")
  if args.out:
    private.write_json(args.out, result)
  if args.save_outputs and outputs is not None:
    from tools.rivpilot.jetlink_bench.compare import save_outputs
    by_index = {f.index: f for f in frames}
    kept = sorted(by_index)
    save_outputs(args.save_outputs, outputs[kept], [by_index[i].frame_id for i in kept], [by_index[i].status for i in kept], backend.layout,
                 backend.info, inputs, model, identity, requested, summary['mode'])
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
  meta = make_pack(args.segment, args.out, args.label, Path(args.schema_dir) if args.schema_dir else None,
                   Path(args.car_schema_dir) if args.car_schema_dir else None, args.lat_action_t, args.long_action_t, args.max_frames, args.skip_frames)
  drops = meta['notes']['continuity']
  _say(f"{meta['frames']} frames written to {args.out} (identity {meta['identity_sha256'][:16]});",
       f"{drops['frames_without_a_model_run']} camera frames had no model run in {drops['gaps']} gaps, largest {drops['largest_gap_frames']}")
  return 0


def cmd_compare(args) -> int:
  from tools.rivpilot.jetlink_bench import compare
  from tools.rivpilot.jetlink_bench.pack import Pack
  if not args.against and not args.pack:
    raise SystemExit('nothing to compare with: give --against, --pack or both')
  _fresh(args.out)
  try:
    run = compare.load_outputs(args.outputs)
    result: dict = {'outputs': run['name'], 'backend': run['backend'], 'model': run['model'], 'inputs': run['inputs'], 'runner': run['runner'],
                    'mode': run['mode'], 'compared_by': private.runner_identity()}
    if args.against:
      result['parity'] = compare.parity(run, compare.load_outputs(args.against), args.parity_warmup, args.min_frames)
    if args.pack:
      result['versus_logged'] = compare.versus_logged(run, Pack(args.pack, verify=True), args.warmup)
  except ValueError as e:
    _say(f"cannot compare: {e}")
    return 2
  if args.out:
    private.write_json(args.out, result)
  else:
    print(private.dumps(result))
  problems = result.get('parity', {}).get('problems', []) + result.get('versus_logged', {}).get('problems', [])
  for problem in problems:
    _say(f"REJECTED: {problem}")
  return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(prog='python -m tools.rivpilot.jetlink_bench', description=__doc__)
  commands = parser.add_subparsers(dest='command', required=True)

  p = commands.add_parser('pins', help='print the pinned JetLink release and models; verify a checkout or model files')
  p.add_argument('--jetlink-dir')
  p.add_argument('--check', action='append', metavar='KEY=[PART:]PATH', help='hold a model file to its pin; PART is onnx, vision or policy')
  p.set_defaults(run=cmd_pins)

  p = commands.add_parser('fetch-upstream', help='clone JetLink at the pinned tag and verify the commit')
  p.add_argument('directory')
  p.set_defaults(run=cmd_fetch)

  p = commands.add_parser('loopback', help='serve the synthetic model over TCP, standing in for a JetLink server')
  p.add_argument('--jetlink-dir', required=True)
  p.add_argument('--host', default='127.0.0.1')
  p.add_argument('--port', type=int, default=5599)
  p.add_argument('--latency-ms', type=float, default=0.0)
  p.set_defaults(run=cmd_loopback)

  p = commands.add_parser('bench', help='send frames to a backend at a pace, score every reply, optionally check state handling')
  p.add_argument('--backend', choices=('synthetic', 'reference', 'link'), required=True)
  p.add_argument('--jetlink-dir', help='the pinned JetLink checkout (reference and link)')
  p.add_argument('--model', help='a pinned model key: its files are hashed and held to pins.json')
  p.add_argument('--allow-unpinned', action='store_true')
  p.add_argument('--onnx', help='the model file: run by the reference, uploaded by the link if the server lacks it')
  p.add_argument('--vision')
  p.add_argument('--policy')
  p.add_argument('--sha256', help='link, unpinned, no file: a model the server already has')
  p.add_argument('--nbytes', type=int)
  p.add_argument('--host', default='127.0.0.1')
  p.add_argument('--port', type=int, default=5599)
  p.add_argument('--threads', type=int, default=8)
  p.add_argument('--pack', help='an input pack directory; without it, deterministic random frames')
  p.add_argument('--seed', type=int, default=0)
  p.add_argument('--n', type=int, help='frames to send (default: the whole pack, or 1200 random frames)')
  p.add_argument('--rate', type=float, default=20.0, help='Hz, a cadence run; 0 is a throughput run: no pause between frames, no deadline tested')
  p.add_argument('--hold', type=float,
                 help='seconds the bench waits for a reply (default: the lost-link time paced, 60 unpaced); a shorter wait that expires is a timeout')
  p.add_argument('--warmup', type=int, default=10, help='frames left out of the latency statistics')
  p.add_argument('--state-check', type=int, default=0, metavar='FRAMES', help='check reset and state feedback over this many frames first')
  p.add_argument('--state-tolerance', type=float, default=0.0, help='largest output difference two runs after a reset may show')
  p.add_argument('--synthetic-latency-ms', type=float, default=30.0)
  p.add_argument('--require-hold', action='store_true', help='paced runs only: fail if a comma would have handed back to the small model')
  p.add_argument('--out', help='write the full result as JSON: a new path outside the checkout')
  p.add_argument('--save-outputs', help='write every output vector as .npz, for `compare`: a new path outside the checkout')
  p.set_defaults(run=cmd_bench)

  p = commands.add_parser('make-pack', help='turn recorded segment directories into one input pack')
  p.add_argument('segment', nargs='+', help='a segment directory, or consecutive ones of one drive in order')
  p.add_argument('--out', required=True, help='the pack directory to make: a new path outside the checkout')
  p.add_argument('--label', default='')
  p.add_argument('--schema-dir')
  p.add_argument('--car-schema-dir')
  p.add_argument('--lat-action-t', type=float)
  p.add_argument('--long-action-t', type=float)
  p.add_argument('--skip-frames', type=int, default=0, help='leave out this many frames from the start')
  p.add_argument('--max-frames', type=int)
  p.set_defaults(run=cmd_make_pack)

  p = commands.add_parser('compare', help="hold a run's outputs to another run's, or to what the car logged")
  p.add_argument('outputs')
  p.add_argument('--against', help='another run of the same frames: parity between backends')
  p.add_argument('--pack', help="the pack the run replayed: compare with the car's logged model output")
  p.add_argument('--warmup', type=int, default=100)
  p.add_argument('--parity-warmup', type=int, default=0)
  p.add_argument('--min-frames', type=int, default=10, help='fewest frames a parity verdict may rest on')
  p.add_argument('--out')
  p.set_defaults(run=cmd_compare)

  args = parser.parse_args(argv)
  try:
    return args.run(args)
  except (private.PrivateOutputError, FileExistsError) as e:
    _say(str(e))
    return 2
