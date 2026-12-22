"""Command line for the offline JetLink bench: python -m tools.rivpilot.jetlink_bench <command>. See README.md."""
import argparse
import dataclasses
import json
import sys
import time
from pathlib import Path

from tools.rivpilot.jetlink_bench import pins, runner, timing
from tools.rivpilot.jetlink_bench.backends import Backend, BackendError, LinkBackend, ReferenceBackend, SplitReferenceBackend, SyntheticBackend


def _say(*parts) -> None:
  print(*parts, file=sys.stderr, flush=True)


def _model_files(args) -> dict[str, str | Path]:
  files: dict[str, str | Path] = {part: getattr(args, part) for part in ('onnx', 'vision', 'policy') if getattr(args, part)}
  if not files:
    raise SystemExit('name the model file: --onnx, or --vision and --policy for a split model')
  return files


def _identity(args, pinned: dict) -> tuple[str | None, int | None]:
  """Hold the named model files to the pin, or say plainly that the run is unpinned. Returns the ONNX's sha256 and size."""
  files: dict[str, str | Path] = _model_files(args) if args.backend == 'reference' or args.onnx else {}
  if args.model:
    entry = pins.model(args.model, pinned)
    if files:
      measured = pins.verify_model(args.model, files, pinned)
      _say(f"{args.model}: {', '.join(f'{part} {sha[:16]} matches the pin' for part, (sha, _n) in measured.items())}")
    onnx = entry['files'].get('onnx')
    return (onnx['sha256'], onnx['nbytes']) if onnx else (None, None)
  if not args.allow_unpinned:
    raise SystemExit('give --model with a pinned model key, or --allow-unpinned to run a file this tool has no hash for')
  if 'onnx' in files:
    return pins.sha256_file(files['onnx'])
  return args.sha256, args.nbytes


def _backend(args, pinned: dict) -> Backend:
  if args.backend == 'synthetic':
    return SyntheticBackend(latency_ms=lambda index: args.synthetic_latency_ms)
  if args.jetlink_dir:
    _say(f"JetLink checkout at the pinned commit {pins.verify_checkout(args.jetlink_dir, pinned)[:12]}")
  sha256, nbytes = _identity(args, pinned)
  name = args.model or 'unpinned'
  if args.backend == 'reference':
    if args.vision or args.policy:
      return SplitReferenceBackend(args.vision, args.policy, args.jetlink_dir, args.threads, name)
    return ReferenceBackend(args.onnx, args.jetlink_dir, args.threads, name)
  if sha256 is None or nbytes is None:
    raise SystemExit('the link needs a model identity: --model, or --allow-unpinned with --onnx or --sha256 and --nbytes')
  return LinkBackend(args.host, args.port, sha256, nbytes, args.jetlink_dir, args.onnx, name,
                     progress=lambda stage, fraction, message: _say(f"  {stage:<8} {fraction * 100:5.1f}%  {message}"))


def cmd_bench(args) -> int:
  pinned = pins.load()
  thresholds = dataclasses.replace(timing.Thresholds.from_pins(pinned), rate_hz=args.rate)
  backend = _backend(args, pinned)
  try:
    if args.pack:
      from tools.rivpilot.jetlink_bench.pack import Pack
      source = Pack(args.pack, verify=True)
      if source.warped_shape != backend.layout.warped_shape:
        raise SystemExit(f"the pack holds {source.warped_shape} frames, the model takes {backend.layout.warped_shape}")
      inputs = source.describe()
    else:
      source = runner.SyntheticSource(backend.layout, args.n or 1200, args.seed)
      inputs = {'source': 'synthetic random frames', 'seed': args.seed}
    hold = args.hold if args.hold is not None else (thresholds.lost_s if args.rate > 0 else 60.0)
    state = None
    if args.state_check:
      state = runner.state_check(backend, source, args.state_check, args.state_tolerance)
      _say(f"state check over {state['frames']} frames: {'passed' if state['passed'] else 'FAILED'}",
           f"(reset error {state['reset_max_abs_error']:.3g}, kept without reset {state['state_kept_without_reset']},",
           f"history feeds output {state['history_feeds_output']})")
    frames, outputs = runner.run(backend, source, thresholds, args.n, hold, keep_outputs=bool(args.save_outputs))
    result = runner.report(backend, frames, thresholds, args.warmup, state, inputs)
    result['hold_s'] = hold
  except BackendError as e:
    _say(f"backend failure: {e}")
    return 2
  finally:
    backend.close()
  summary = result['summary']
  latency = summary['latency_ms']
  _say(f"backend: {json.dumps(backend.info)}")
  _say(f"{summary['frames']} frames at {args.rate:g} Hz: " + ', '.join(f"{k} {v}" for k, v in summary['counts'].items() if v))
  if latency:
    _say('reply time ms: ' + '  '.join(f"{key} {latency[key]:.2f}" for key in ('mean', 'p50', 'p90', 'p95', 'p99', 'p99.9', 'max')))
  if summary['missed_deadlines'] is not None:
    _say(f"missed deadlines: {summary['missed_deadlines']} of {summary['frames']} (over {thresholds.budget_ms:g} ms: {summary['over_budget']});",
         f"handovers a comma would have made: {len(summary['handovers'])}")
  if args.out:
    Path(args.out).write_text(json.dumps(result, indent=1) + '\n')
  if args.save_outputs and outputs is not None:
    from tools.rivpilot.jetlink_bench.compare import save_outputs
    by_index = {f.index: f for f in frames}
    kept = sorted(by_index)
    save_outputs(args.save_outputs, outputs[kept], [by_index[i].frame_id for i in kept], [by_index[i].status for i in kept], backend.layout, backend.info)
  failed = any(f.status == timing.ERROR for f in frames) or (state is not None and not state['passed'])
  if args.require_hold and summary['would_hold_big_model'] is False:
    failed = True
  return 1 if failed else 0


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
  with LoopbackServer(args.jetlink_dir, args.host, args.port, latency_ms=lambda index: args.latency_ms) as server:
    _say(f"synthetic JetLink stand-in on {args.host}:{server.port}; Ctrl-C stops it")
    try:
      while True:
        time.sleep(1)
    except KeyboardInterrupt:
      return 0


def cmd_make_pack(args) -> int:
  from tools.rivpilot.jetlink_bench.segment import make_pack
  meta = make_pack(args.segment, args.out, args.label, Path(args.schema_dir) if args.schema_dir else None,
                   Path(args.car_schema_dir) if args.car_schema_dir else None, args.lat_action_t, args.long_action_t, args.max_frames, args.skip_frames)
  _say(f"{meta['frames']} frames written to {args.out} (frames sha256 {meta['frames_sha256'][:16]})")
  return 0


def cmd_compare(args) -> int:
  from tools.rivpilot.jetlink_bench import compare
  from tools.rivpilot.jetlink_bench.pack import Pack
  run = compare.load_outputs(args.outputs)
  result: dict = {'outputs': run['name'], 'backend': run['backend']}
  if args.against:
    result['parity'] = compare.parity(run, compare.load_outputs(args.against), args.parity_warmup)
  if args.pack:
    result['versus_logged'] = compare.versus_logged(run, Pack(args.pack), args.warmup)
  text = json.dumps(result, indent=1)
  if args.out:
    Path(args.out).write_text(text + '\n')
  else:
    print(text)
  return 0 if result.get('parity', {}).get('passed', True) else 1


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
  p.add_argument('--rate', type=float, default=20.0, help='Hz; 0 sends each frame as soon as the last is answered')
  p.add_argument('--hold', type=float, help='seconds to wait for a reply (default: the lost-link time when paced, 60 unpaced)')
  p.add_argument('--warmup', type=int, default=10, help='frames left out of the latency statistics')
  p.add_argument('--state-check', type=int, default=0, metavar='FRAMES', help='check reset and state feedback over this many frames first')
  p.add_argument('--state-tolerance', type=float, default=0.0, help='largest output difference two runs after a reset may show')
  p.add_argument('--synthetic-latency-ms', type=float, default=30.0)
  p.add_argument('--require-hold', action='store_true', help='fail if a comma would have handed back to the small model')
  p.add_argument('--out', help='write the full result as JSON')
  p.add_argument('--save-outputs', help='write every output vector as .npz, for `compare`')
  p.set_defaults(run=cmd_bench)

  p = commands.add_parser('make-pack', help='turn recorded segment directories into one input pack')
  p.add_argument('segment', nargs='+', help='a segment directory, or consecutive ones of one drive in order')
  p.add_argument('--out', required=True, help='the pack directory to write')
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
  p.add_argument('--out')
  p.set_defaults(run=cmd_compare)

  args = parser.parse_args(argv)
  return args.run(args)
