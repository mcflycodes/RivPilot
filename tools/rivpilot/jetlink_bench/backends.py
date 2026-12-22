"""The three things a run can be pointed at, behind one interface: a scripted synthetic model, the local CPU
reference (onnxruntime) and a real JetLink server over TCP.

Each takes one frame as the comma sends it over the link (the warped camera pair as uint8 and the packed floats:
desire pulse, traffic convention, action times) and answers with the model's output vector, its hidden state
zeroed as JetLink's client returns it. The server keeps the model's history, so does each backend here.

Only the synthetic backend is self-contained. The reference needs onnxruntime, onnx and the pinned JetLink
checkout (its staging code is the reference the server is held to); the link needs only the checkout and numpy.

Every backend that keeps model state commits a frame's new state in one step, and only after everything the frame
produced has been checked: a frame that is rejected leaves the state exactly as it was.
"""
import base64
import dataclasses
import hashlib
import importlib
import re
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np

from tools.rivpilot.jetlink_bench import pins, timing

FRAME_SKIP = 4  # 20 Hz frames per 5 Hz model context step


class BackendError(RuntimeError):
  """The backend cannot go on: the link failed or answered something unusable."""

  def __init__(self, message: str, stale_frame_id: int | None = None, stage: str | None = None):
    super().__init__(message)
    self.stale_frame_id = stale_frame_id
    self.stage = stage   # where in the frame's exchange it failed, when the backend can say


# where a frame's exchange failed. Only the first means the host got nothing, and only the last that it got it all
BEFORE_SEND = 'before_send'   # refused before a byte was written
IN_SEND = 'send'              # while writing: part of the frame may have gone
IN_RECEIVE = 'receive'        # the frame went out whole; the failure was in reading its answer


@dataclass(frozen=True)
class Layout:
  """What a frame and its answer look like for one model."""
  name: str
  warped_shape: tuple[int, ...]
  packed_nelem: int
  output_nelem: int
  hidden_range: tuple[int, int] | None = None
  output_slices: dict[str, tuple[int, int]] = field(default_factory=dict)

  @property
  def warped_nbytes(self) -> int:
    return int(np.prod(self.warped_shape))


@dataclass
class Reply:
  output: np.ndarray | None        # None: nothing came back within the hold time
  frame_id: int | None = None      # the frame the backend says it answered
  not_finite: bool = False
  server_ms: float | None = None
  fault: str | None = None         # the backend's own word that what it computed is not this model's output, and why


class Backend:
  layout: Layout
  info: dict

  def infer(self, frame_id: int, warped: np.ndarray, packed: np.ndarray, reset: bool, hold_s: float) -> Reply:
    raise NotImplementedError

  def close(self) -> None:
    pass


def _loaded_jetlink() -> dict[str, Any]:
  return {name: module for name, module in sys.modules.items() if name == 'jetlink' or name.startswith('jetlink.')}


def import_jetlink(jetlink_dir: str | Path | None, name: str = 'jetlink', pinned: dict | None = None) -> Any:
  """Import a module of the pinned JetLink checkout, and only of it.

  JetLink is never vendored here and never taken from wherever Python happens to find one: `jetlink_dir` must name
  a checkout, the checkout must be at the pinned commit with nothing changed under its package, and the module that
  comes back must have been loaded from inside it. A `jetlink` already imported from anywhere else is refused.
  """
  if jetlink_dir is None:
    raise BackendError('name the pinned JetLink checkout with --jetlink-dir (make one with fetch-upstream): JetLink is never imported from anywhere else')
  pinned = pinned or pins.load()
  root = Path(jetlink_dir).resolve()
  try:
    pins.verify_checkout(root, pinned)
  except pins.PinError as e:
    raise BackendError(f"{jetlink_dir} is not the pinned JetLink checkout: {e}") from e
  package = root / 'jetlink'

  def held(module_name: str, module: Any) -> None:
    origin = getattr(module, '__file__', None)
    if origin is None or package not in Path(origin).resolve().parents:
      raise BackendError(f"{module_name} is loaded from {origin}, not from the pinned checkout {root}")

  for loaded_name, module in _loaded_jetlink().items():
    held(loaded_name, module)
  # The sources were just held to the pin; bytecode beside them was not, and Python would run a cache file that
  # claims to match its source. So for this import the cache lives in an empty private directory: nothing is read
  # from the checkout but the verified sources, and nothing is written into it.
  cache, writes = sys.pycache_prefix, sys.dont_write_bytecode
  sys.pycache_prefix, sys.dont_write_bytecode = _empty_cache(), True
  sys.path.insert(0, str(root))
  try:
    module = importlib.import_module(name)
  except ImportError as e:
    raise BackendError(f"cannot import {name} from {root}: {e}") from e
  finally:
    sys.path.remove(str(root))
    sys.pycache_prefix, sys.dont_write_bytecode = cache, writes
  for loaded_name, loaded in _loaded_jetlink().items():
    held(loaded_name, loaded)
  version = getattr(sys.modules['jetlink'], '__version__', None)
  if version != pinned['jetlink']['version']:
    raise BackendError(f"the checkout's jetlink is version {version}, the pin is {pinned['jetlink']['version']}")
  return module


_CACHE: list[str] = []


def _empty_cache() -> str:
  """A private directory, made once a process, that stays empty: where Python looks for bytecode during a JetLink import."""
  if not _CACHE:
    _CACHE.append(tempfile.mkdtemp(prefix='jetlink-bench-no-bytecode-'))
  return _CACHE[0]


def _pinned_protocol(protocol: Any, pinned: dict | None = None) -> int:
  expected = (pinned or pins.load())['jetlink']['protocol']
  if protocol.VERSION != expected:
    raise BackendError(f"the checkout speaks link protocol {protocol.VERSION}, the pin is {expected}")
  return expected


def _resolve_slices(slices: Any, nelem: int) -> dict[str, tuple[int, int]]:
  """A spec's output slices as spans of the output, held to be spans of it as they were given. slice.indices() would
  make a span of anything: an end past the output is brought back to it, a negative bound counted from the end, a
  step dropped. What comes out of that is inside the output whatever went in, so nothing later could tell. A bound
  left open (None) is the output's own start or end, as upstream writes it, and is not a guess."""
  if not isinstance(slices, dict) or not slices:
    raise BackendError('the model names no output slices')
  spans: dict[str, tuple[int, int]] = {}
  for name, given in slices.items():
    bounds = (given.start, given.stop) if isinstance(given, slice) else None
    whole = bounds is not None and all(b is None or (isinstance(b, int) and not isinstance(b, bool)) for b in bounds)
    start, stop = (0 if bounds[0] is None else bounds[0], nelem if bounds[1] is None else bounds[1]) if bounds is not None and whole else (0, 0)
    if not isinstance(name, str) or not whole or (isinstance(given, slice) and given.step not in (None, 1)) or not 0 <= start < stop <= nelem:
      raise BackendError(f"the model's output slice {name!r} is {given!r}: not a span inside the {nelem} values of its output")
    spans[name] = (start, stop)
  return spans


def layout_from_spec(spec: Any, name: str) -> Layout:
  """A Layout from JetLink's ModelSpec, whether derived locally from the ONNX or sent by a server."""
  return Layout(name=name, warped_shape=tuple(spec.warped_shape), packed_nelem=int(spec.packed_nelem),
                output_nelem=int(spec.output_nelem), hidden_range=spec.hidden_range,
                output_slices=held_spans(spec.output_slices, int(spec.output_nelem), name))


# --- a model file's output slices ---------------------------------------------------------------------------------
#
# openpilot writes a model's output slices into the file's metadata as a pickle of a dict of names to slices. A pickle
# is a program: read by pickle it can name anything importable and have it called. Nothing here reads one that way.
# read_slices walks the bytes itself and understands the few instructions that a dict of text names to slices of
# whole numbers is written with, in pickle protocols 2 to 5. It imports nothing, looks nothing up and calls nothing
# the bytes name; every value it holds is text, a whole number, None or a slice it made from three of those. Any
# other instruction, and any of these used otherwise, is a refusal. Its input and its results are bounded.

MAX_SLICES_BYTES, MAX_SLICES, MAX_SLICE_NAME = 16384, 256, 64   # a pinned model's are a few hundred bytes, some fifteen names
_SLICE, _MARK = object(), object()   # stand-ins on the reader's stack for "the slice type" and the start of a run of items


class _Args(tuple):
  """Three values to make a slice of: distinct from anything else the reader holds."""


def read_slices(raw: Any) -> dict[str, slice]:
  """A model file's output slices from its metadata (a base64 pickle), with nothing unpickled and nothing run."""
  if not isinstance(raw, str):
    raise ValueError('it carries no output slices')

  def refuse(what: str):
    return ValueError(f"its output slices are not written as a plain map of names to slices ({what}): nothing else is read")
  if len(raw) > 2 * MAX_SLICES_BYTES:
    raise refuse(f"{len(raw)} characters")
  try:
    data = base64.b64decode(''.join(raw.split()), validate=True)
  except ValueError as e:
    raise refuse('not base64') from e
  if len(data) > MAX_SLICES_BYTES:
    raise refuse(f"{len(data)} bytes")
  stack: list[Any] = []
  memo: dict[int, Any] = {}
  at = 0

  def take(count: int) -> bytes:
    nonlocal at
    if count < 0 or at + count > len(data):
      raise refuse('cut short')
    at += count
    return data[at - count:at]

  def pop() -> Any:
    if not stack:
      raise refuse('nothing to take')
    return stack.pop()

  def put(key: Any, value: Any, into: Any) -> None:
    if not isinstance(into, dict) or not isinstance(key, str) or not isinstance(value, slice):
      raise refuse('an entry that is not a name and its slice')
    if not 0 < len(key) <= MAX_SLICE_NAME or key in into or len(into) >= MAX_SLICES:
      raise refuse('a name that is empty, too long or given twice, or too many names')
    into[key] = value

  def text(count: int) -> str:
    try:
      return take(count).decode('utf-8')
    except UnicodeDecodeError as e:
      raise refuse('text that is not UTF-8') from e

  def line() -> str:
    end = data.find(b'\n', at)
    if end < 0:
      raise refuse('cut short')
    return text(end + 1 - at)[:-1]

  def number(count: int, signed: bool = False) -> int:
    return int.from_bytes(take(count), 'little', signed=signed)
  while True:   # each turn takes at least one byte, so there are no more turns than bytes
    op = take(1)
    if op == b'\x80':     # PROTO
      if not 2 <= number(1) <= 5 or at != 2:
        raise refuse('a protocol this tool does not read')
    elif op == b'\x95':   # FRAME: the length of what follows
      if number(8) > len(data) - at:
        raise refuse('cut short')
    elif op == b'}':      # EMPTY_DICT
      if stack:
        raise refuse('more than the one map')
      stack.append({})
    elif op in (b'\x94', b'q', b'r'):   # MEMOIZE, BINPUT, LONG_BINPUT: remember what is on top
      if not stack:
        raise refuse('nothing to remember')
      memo[len(memo) if op == b'\x94' else number(1 if op == b'q' else 4)] = stack[-1]
    elif op in (b'h', b'j'):   # BINGET, LONG_BINGET: what was remembered, if it is text or the slice type
      value = memo.get(number(1 if op == b'h' else 4), _MARK)
      if value is not _SLICE and not isinstance(value, str):
        raise refuse('a reference to something other than text or the slice type')
      stack.append(value)
    elif op == b'(':      # MARK
      stack.append(_MARK)
    elif op in (b'\x8c', b'X'):   # SHORT_BINUNICODE, BINUNICODE
      stack.append(text(number(1 if op == b'\x8c' else 4)))
    elif op in (b'c', b'\x93'):   # GLOBAL, STACK_GLOBAL: a name, which is the slice type's or is refused. Nothing is looked up
      if op == b'c':
        named = (line(), line())
      else:
        name, module = pop(), pop()
        named = (module, name)
      if named not in (('builtins', 'slice'), ('__builtin__', 'slice')):   # the second is the name an older protocol gives it
        raise refuse('it names something other than the slice type')
      stack.append(_SLICE)
    elif op == b'N':      # NONE
      stack.append(None)
    elif op in (b'K', b'M', b'J'):   # BININT1, BININT2, BININT
      stack.append(number({b'K': 1, b'M': 2, b'J': 4}[op], signed=op == b'J'))
    elif op == b'\x87':   # TUPLE3
      items = (pop(), pop(), pop())[::-1]
      if not all(item is None or type(item) is int for item in items):
        raise refuse('a slice bound that is not a whole number or None')
      stack.append(_Args(items))
    elif op == b'R':      # REDUCE: here only ever "the slice type, of these three"
      args, made = pop(), pop()
      if made is not _SLICE or not isinstance(args, _Args):
        raise refuse('it asks for something other than a slice to be made')
      stack.append(slice(*args))   # made here, of three values checked above: nothing the bytes name is called
    elif op == b's':      # SETITEM
      value, key = pop(), pop()
      put(key, value, stack[-1] if stack else None)
    elif op == b'u':      # SETITEMS: every pair since the mark
      if _MARK not in stack:
        raise refuse('no start to its entries')
      start = len(stack) - 1 - stack[::-1].index(_MARK)
      items = stack[start + 1:]
      del stack[start:]
      if len(items) % 2:
        raise refuse('an entry that is not a name and its slice')
      for key, value in zip(items[::2], items[1::2], strict=True):
        put(key, value, stack[-1] if stack else None)
    elif op == b'.':      # STOP
      if at != len(data) or len(stack) != 1 or not isinstance(stack[0], dict):
        raise refuse('it does not end as one map')
      return stack[0]
    else:
      raise refuse(f"instruction 0x{op[0]:02x}")


def pinned_spans(name: str | None, part: str = 'onnx') -> dict[str, tuple[int, int]] | None:
  """The output slices a pin declares for a model (for a split model, for one of its two parts), or None."""
  entry = pins.load()['models'].get(name or '')
  declared = None if entry is None else entry.get('output_slices')
  if declared is not None and set(entry.get('files', {})) != {'onnx'}:
    declared = declared.get(part)
  return None if declared is None else {key: (int(start), int(stop)) for key, (start, stop) in declared.items()}


def pinned_layout(name: str | None) -> tuple[dict[str, tuple[int, int]], tuple[int, int], int] | None:
  """The layout a pin declares for a model, as a run of it records it: its slices, its hidden range and the width of
  its output. A split pair's is vision's slices and then the policy's moved along by vision's width, pad left out of
  both, as SplitReferenceBackend lays them out. None for a name with no pin or no declaration."""
  entry = pins.load()['models'].get(name or '')
  if entry is None or 'output_slices' not in entry:
    return None
  if set(entry.get('files', {})) == {'onnx'}:
    spans = pinned_spans(name)
    return None if spans is None else (spans, spans['hidden_state'], max(stop for _start, stop in spans.values()))
  vision, policy = pinned_spans(name, 'vision'), pinned_spans(name, 'policy')
  if vision is None or policy is None:
    return None
  width = max(stop for _start, stop in vision.values())
  spans = {key: span for key, span in vision.items() if key != 'pad'}
  spans.update({key: (start + width, stop + width) for key, (start, stop) in policy.items() if key != 'pad'})
  return spans, vision['hidden_state'], width + max(stop for _start, stop in policy.values())


def held_spans(slices: Any, nelem: int, name: str | None, part: str = 'onnx') -> dict[str, tuple[int, int]]:
  """A model's output slices as spans of its output. Where the model is pinned with its slices declared, the
  declaration is the layout, and what the file or the server gives must come to exactly it, each slice resolved as
  Python resolves one (a pinned model may write a bound from the end, and the declaration says where that is). A model
  with no declaration has only what it gives, and that is held to be spans as given (_resolve_slices)."""
  declared = pinned_spans(name, part)
  if declared is None:
    return _resolve_slices(slices, nelem)
  plain = isinstance(slices, dict) and set(slices) == set(declared) and all(
    isinstance(given, slice) and given.step in (None, 1) and all(bound is None or type(bound) is int for bound in (given.start, given.stop))
    for given in slices.values())
  if not plain or any(slices[key].indices(nelem)[:2] != span for key, span in declared.items()):
    raise BackendError(f"{name} is pinned with its output slices declared, and the ones given are not those: it is not that model")
  return declared


def file_spans(raw: Any, nelem: int, name: str | None, part: str = 'onnx') -> dict[str, tuple[int, int]]:
  """A model file's output slices as spans of its output: read by read_slices, never unpickled, and held as held_spans holds them."""
  return held_spans(read_slices(raw), nelem, name, part)


def layout_held(layout: 'Layout') -> None:
  """Refuse a layout whose slices cannot be read as what they are named: a plan or an action of a width this tool
  does not know, a slice it reads laid over another or over the hidden range, a span outside the output. The check
  is the one a saved record is held to, made here before the layout is used."""
  from tools.rivpilot.jetlink_bench import compare   # compare imports this module
  problems = compare._layout_problems({'output_nelem': layout.output_nelem, 'slices': dict(layout.output_slices), 'hidden_range': layout.hidden_range})
  if problems:
    raise BackendError('; '.join(problems))


def local_spec(onnx_path: str | Path, jetlink_dir: str | Path | None, sha256: str, nbytes: int, name: str | None = None) -> Any:
  """What a model file says of itself, read here as JetLink's server would derive it: its inputs, its outputs and its
  slices. The pinned checkout's own reader walks the graph's description; the slices are read by read_slices and
  never unpickled. Under a pinned name the slices are the pin's (held_spans). A file that cannot be read so, or whose layout
  cannot be read as what it names (layout_held), is refused: for the reference before it is run, for the link
  before any server is reached."""
  try:
    meta = import_jetlink(jetlink_dir, 'jetlink.onnx_meta').parse_file(str(onnx_path))
    module = import_jetlink(jetlink_dir, 'jetlink.spec')
    slices = read_slices(meta.props.get('output_slices'))
    spec = module.ModelSpec(sha256=sha256, nbytes=nbytes, frame_skip=module.DEFAULT_FRAME_SKIP, input_shapes=dict(meta.inputs),
                            output_shapes=dict(meta.outputs), output_slices=slices, checkpoint=meta.props.get('model_checkpoint'))
    spec = dataclasses.replace(spec, extra_inputs=spec.extra_input_names)
    if reserved_checkpoint(spec.checkpoint):
      # the name is this tool's stand-in's and no real model's: a record that carried it would be read as the stand-in's
      raise BackendError(f"its checkpoint is {STAND_IN_CHECKPOINT!r}, the name reserved for this tool's stand-in: no model file is run or asked for under it")
    layout_held(layout_from_spec(spec, name or Path(onnx_path).stem))   # its frames, inputs and outputs can all be laid out, or it is refused here
    return spec
  except BackendError as e:
    raise BackendError(f"{Path(onnx_path).name} is not a model that can be run or asked for: {e}") from e
  except Exception as e:   # whatever a file that is not a driving model makes its readers raise
    said = str(e).strip().splitlines()[0] if str(e).strip() else ''
    raise BackendError(f"{Path(onnx_path).name} is not a model that can be run or asked for: {type(e).__name__}: {said}") from e


def reserved_checkpoint(checkpoint: Any) -> bool:
  """Is this the checkpoint reserved for this tool's stand-in, or, for a split pair, a list of its two files'
  checkpoints with the reserved one among them? One rule for a file being read, a server's spec and a saved record."""
  if isinstance(checkpoint, list | tuple):
    return any(reserved_checkpoint(part) for part in checkpoint)
  return isinstance(checkpoint, str) and checkpoint == STAND_IN_CHECKPOINT


def _held_to_pin(name: str | None, checkpoint: Any, output_nelem: int | None, kind: str | None, nbytes: Any = None) -> None:
  """Refuse a model run under a pinned model's name that is not, by its checkpoint, its output's width, its kind of
  graph or its file's size, that model. A fact the pin has and the file or the server does not state is refused as
  one stated otherwise is: the saved record would be refused for it, and nothing is run to make such a record.
  Nothing is held to a name that is not pinned."""
  problems = pins.identity_problems(name or '', {'checkpoint': checkpoint, 'output_nelem': output_nelem, 'layout': kind, 'nbytes': nbytes}, complete=True)
  if problems:
    raise BackendError('; '.join(problems))


# --- synthetic ------------------------------------------------------------------------------------------------

SYNTHETIC_LAYOUT = Layout(name='synthetic', warped_shape=(2, 6, 8, 16), packed_nelem=12, output_nelem=64, hidden_range=(48, 64),
                          output_slices={'state': (0, 24), 'input': (24, 48), 'hidden_state': (48, 64)})


# The synthetic model's own identity. It is no ONNX and no real model's hash: a result that carries it was computed
# by the stand-in, and the stand-in answers to no other.
SYNTHETIC_SHA256 = hashlib.sha256(b'rivpilot jetlink bench synthetic model, version 1').hexdigest()
SYNTHETIC_NBYTES = 1


class SyntheticModel:
  """A small deterministic recurrent model: enough to tell kept state from lost state. Shared with the loopback server."""
  layout = SYNTHETIC_LAYOUT

  def __init__(self):
    self.state = np.zeros(24, np.float32)

  def reset(self) -> None:
    self.state[:] = 0

  def step(self, warped: np.ndarray, packed: np.ndarray) -> np.ndarray:
    """The whole output vector for one frame, hidden state included."""
    image = np.asarray(warped, np.uint8).reshape(12, -1).astype(np.float32).mean(axis=1) / np.float32(255)
    x = np.concatenate([image, np.asarray(packed, np.float32).reshape(-1)[:12]]).astype(np.float32)
    self.state = (np.float32(0.9) * self.state + np.float32(0.1) * x).astype(np.float32)
    return np.concatenate([self.state, x, self.state[:16]]).astype(np.float32)


class SyntheticBackend(Backend):
  """The synthetic model with scripted reply times and faults, on an injected clock: a deterministic stand-in for a host.

  `latency_ms(index)` is how long frame `index` takes. `faults` maps a frame index to one of `missing` (no reply),
  `stale` (the reply names the frame before), `repeat` (the previous output again), `not_finite` (flagged as such),
  `nan` (a NaN in an output sent as good), `error` (the link fails reading the answer), `unsent` (it fails before
  anything is written) or `torn` (it fails while writing). Only a frame that is answered as itself moves the model
  on: a faulty frame leaves its state, and any reset it carried, as if it had never been sent.
  """

  def __init__(self, latency_ms: Callable[[int], float] = lambda index: 30.0, faults: dict[int, str] | None = None,
               sleep: Callable[[float], None] = time.sleep):
    self.layout = SYNTHETIC_LAYOUT
    self.info = {'backend': 'synthetic', 'device': 'in-process', 'sha256': SYNTHETIC_SHA256, 'stand_in': True}
    self.model = SyntheticModel()
    self.latency_ms = latency_ms
    self.faults = faults or {}
    self.sleep = sleep
    self.index = 0
    self.last_output: np.ndarray | None = None

  def infer(self, frame_id: int, warped: np.ndarray, packed: np.ndarray, reset: bool, hold_s: float) -> Reply:
    index, fault = self.index, self.faults.get(self.index)
    self.index += 1
    if fault in ('error', 'unsent', 'torn'):
      raise BackendError(f"synthetic link failure ({fault})", stage={'error': IN_RECEIVE, 'unsent': BEFORE_SEND, 'torn': IN_SEND}[fault])
    latency = self.latency_ms(index)
    # the wait and the answer's time are held against each other as the whole microseconds they are (timing.whole_us),
    # as every threshold of the loop is: an answer that takes the wait itself is in hand as the wait ends
    if fault == 'missing' or timing.whole_us(latency) > round(hold_s * 1e6):
      self.sleep(hold_s)
      return Reply(None)
    self.sleep(latency / 1e3)
    if fault == 'not_finite':
      return Reply(None, frame_id, not_finite=True, server_ms=latency)
    if fault == 'repeat' and self.last_output is not None:
      return Reply(self.last_output.copy(), frame_id, server_ms=latency)
    if fault in ('stale', 'nan'):
      # an answer that will not count: worked out beside the model, which stays where it was
      beside = SyntheticModel()
      beside.state = np.zeros_like(self.model.state) if reset else self.model.state.copy()
      output = zero_hidden(beside.step(warped, packed), self.layout)
      if fault == 'nan':
        output[0] = np.nan
        return Reply(output, frame_id, server_ms=latency)
      return Reply(output, frame_id - 1, server_ms=latency)
    if reset:
      self.model.reset()   # only now: a frame that got no valid answer has changed nothing, its reset included
    output = zero_hidden(self.model.step(warped, packed), self.layout)
    self.last_output = output
    return Reply(output, frame_id, server_ms=latency)


def zero_hidden(output: np.ndarray, layout: Layout) -> np.ndarray:
  """The output as JetLink's client hands it over: full length, hidden state zeroed since it stays on the server."""
  out = np.array(output, np.float32).reshape(-1)
  if layout.hidden_range is not None:
    out[layout.hidden_range[0]:layout.hidden_range[1]] = 0
  return out


# --- local CPU reference --------------------------------------------------------------------------------------

_ORT_DTYPES = {'tensor(uint8)': np.uint8, 'tensor(float)': np.float32, 'tensor(float16)': np.float16}


def _session(path: str | Path, threads: int) -> Any:
  ort: Any = importlib.import_module('onnxruntime')
  options = ort.SessionOptions()
  options.intra_op_num_threads = threads
  options.inter_op_num_threads = 1
  options.log_severity_level = 3
  return ort.InferenceSession(str(path), options, providers=['CPUExecutionProvider'])


def _feed(session: Any, values: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
  """Cast and shape each value as the graph declares its input."""
  return {i.name: np.ascontiguousarray(values[i.name], dtype=_ORT_DTYPES[i.type]).reshape(i.shape) for i in session.get_inputs()}


def _finite_inputs(warped: np.ndarray, packed: np.ndarray, layout: Layout) -> np.ndarray:
  """The packed floats as a flat float32 vector, refused if the frame is not the layout's or carries a NaN or an inf."""
  packed = np.asarray(packed, np.float32).reshape(-1)
  if np.asarray(warped).size != layout.warped_nbytes or packed.size != layout.packed_nelem:
    raise BackendError(f"frame of {np.asarray(warped).size} bytes and {packed.size} floats is not this model's ({layout.warped_nbytes}, {layout.packed_nelem})",
                       stage=BEFORE_SEND)
  if not np.isfinite(packed).all():
    raise BackendError('the packed inputs carry a NaN or an inf: they would enter the model history', stage=BEFORE_SEND)
  return packed


def _snapshot(holder: Any) -> dict[str, np.ndarray]:
  """A copy of every array a staging object holds."""
  return {name: value.copy() for name, value in vars(holder).items() if isinstance(value, np.ndarray)}


def _restore(holder: Any, snapshot: dict[str, np.ndarray]) -> None:
  for name, value in snapshot.items():
    setattr(holder, name, value)


class ReferenceBackend(Backend):
  """One supercombo ONNX on onnxruntime's CPU provider, staged as JetLink's server stages it.

  A stateful graph (new_img in, state_* fed back from next_state_*) keeps its history in the graph. A queued graph
  (img, big_img, features_buffer, desire_pulse) is staged by JetLink's own PolicyQueues, the numpy reference its
  server is held to bit for bit.

  State moves only on a frame that is wholly good: the output vector is the layout's width, every tensor a stateful
  graph feeds back has the shape of the state it replaces, and all of them are finite. They are checked before
  anything is kept, and all replace the old state together. PolicyQueues pushes a frame into its queues
  before the model runs, so the queues are copied first and put back if the frame is rejected or the run fails.
  A reset is part of its frame: on a rejected frame the state from before the reset is what remains.
  """

  def __init__(self, onnx_path: str | Path, jetlink_dir: str | Path | None, threads: int = 8, name: str | None = None):
    spec = local_spec(onnx_path, jetlink_dir, *pins.sha256_file(onnx_path), name)   # read here: the file's slices are never unpickled
    ort: Any = importlib.import_module('onnxruntime')
    info = {'backend': 'onnxruntime-cpu', 'runtime_version': ort.__version__, 'threads': threads, 'sha256': spec.sha256,
            'nbytes': spec.nbytes, 'checkpoint': spec.checkpoint, 'layout': 'stateful' if spec.stateful else 'queued'}
    _held_to_pin(name, info['checkpoint'], int(spec.output_nelem), info['layout'], info['nbytes'])
    queues = None if spec.stateful else import_jetlink(jetlink_dir, 'jetlink.queues').PolicyQueues(spec, dtype=np.float32)
    self._setup(spec, _session(onnx_path, threads), queues, layout_from_spec(spec, name or Path(onnx_path).stem), info)

  @classmethod
  def from_parts(cls, spec: Any, session: Any, queues: Any, layout: Layout, info: dict | None = None) -> 'ReferenceBackend':
    """A backend over an already made spec, session and (for a queued graph) staging object."""
    backend = cls.__new__(cls)
    backend._setup(spec, session, queues, layout, info or {})
    return backend

  def _setup(self, spec: Any, session: Any, queues: Any, layout: Layout, info: dict) -> None:
    self.spec, self.session, self.queues, self.layout, self.info = spec, session, queues, layout, info
    self.output_names = [o.name for o in session.get_outputs()]
    self.state: dict[str, np.ndarray] = {}
    if queues is None:
      self.state = {name: np.zeros(spec.input_shapes[name], np.float32) for name in spec.state_pairs}

  def infer(self, frame_id: int, warped: np.ndarray, packed: np.ndarray, reset: bool, hold_s: float) -> Reply:
    packed = _finite_inputs(warped, packed, self.layout)
    t0 = time.perf_counter()
    before = _snapshot(self.queues) if self.queues is not None else None
    try:
      if self.queues is not None:
        if reset:
          self.queues.reset()   # undone with the rest if this frame is rejected
        values = self.queues.step(np.asarray(warped, np.uint8).reshape(self.spec.warped_shape), packed)
      else:
        values = {name: packed[where] for name, (where, _shape) in self.spec.packed_layout.items()}
        values['new_img'] = warped
        # a reset feeds zeros for this frame; self.state itself changes only at the commit below
        values.update({name: np.zeros_like(value) for name, value in self.state.items()} if reset else self.state)
      results = dict(zip(self.output_names, self.session.run(None, _feed(self.session, values)), strict=True))
      output = np.asarray(results['outputs'], np.float32).reshape(-1)
      fed_back = {} if self.queues is not None else {name: np.asarray(results[source], np.float32) for name, source in self.spec.state_pairs.items()}
      misshapen = [f"{name} {value.shape} for {self.state[name].shape}" for name, value in fed_back.items() if value.shape != self.state[name].shape]
      if misshapen:
        raise BackendError('the graph fed back state of another shape than it takes: ' + ', '.join(misshapen), stage=IN_RECEIVE)
      # width before anything is kept: a vector of another width is not this model's output, whatever its values
      whole = output.size == self.layout.output_nelem
      good = whole and bool(np.isfinite(output).all()) and all(bool(np.isfinite(value).all()) for value in fed_back.values())
      if good and self.queues is not None:
        self.queues.after_run(results)
    except BaseException:
      if before is not None:
        _restore(self.queues, before)
      raise
    server_ms = (time.perf_counter() - t0) * 1e3
    if not good:
      if before is not None:
        _restore(self.queues, before)
      if whole:
        return Reply(None, frame_id, not_finite=True, server_ms=server_ms)
      # said outright, not left for the width of what is handed back to give away; nothing of it was kept
      return Reply(None, frame_id, server_ms=server_ms, fault=f"the graph answered {output.size} values, the model's output is {self.layout.output_nelem}")
    if self.queues is None:
      self.state = fed_back
    return Reply(zero_hidden(output, self.layout), frame_id, server_ms=server_ms)


SPLIT_OUTPUT = 'outputs'   # the name of the driving output in each graph of a split pair


class SplitReferenceBackend(Backend):
  """An older small model shipped as a vision and a policy ONNX (GWM V9), on onnxruntime's CPU provider.

  JetLink never serves this layout: it is here as a baseline only. Two frames 200 ms apart go to vision; its hidden
  state joins a 5 Hz features history that goes to the policy with the desire history. The output is vision's
  vector followed by the policy's, hidden state zeroed; the policy's slices are offset by the vision length.
  """

  def __init__(self, vision_path: str | Path, policy_path: str | Path, jetlink_dir: str | Path | None, threads: int = 8,
               name: str = 'split'):
    meta = import_jetlink(jetlink_dir, 'jetlink.onnx_meta')
    try:
      # each file's slices are read by read_slices and never unpickled; under a pinned name they are the pin's
      vision_meta, policy_meta = meta.parse_file(str(vision_path)), meta.parse_file(str(policy_path))
      for part, said in (('vision', vision_meta.model_checkpoint), ('policy', policy_meta.model_checkpoint)):
        if reserved_checkpoint(said):
          # as for a single file (local_spec): the name is the stand-in's, and neither graph is loaded under it
          raise BackendError(f"the {part} file's checkpoint is {STAND_IN_CHECKPOINT!r}, the name reserved for this tool's stand-in: "
                             + 'no model file is run under it')
      n_vision, n_policy = int(np.prod(vision_meta.outputs[SPLIT_OUTPUT])), int(np.prod(policy_meta.outputs[SPLIT_OUTPUT]))
      slices = {k: v for k, v in file_spans(vision_meta.props.get('output_slices'), n_vision, name, 'vision').items() if k != 'pad'}
      slices.update({k: (a + n_vision, b + n_vision) for k, (a, b) in file_spans(policy_meta.props.get('output_slices'), n_policy, name, 'policy').items()
                     if k != 'pad'})
      self.hidden = slices['hidden_state']
      self.n_vision, self.n_policy = n_vision, n_policy
      height, width = vision_meta.inputs['img'][-2:]
      self.steps = policy_meta.inputs['features_buffer'][1]
      self.feat_dim = policy_meta.inputs['features_buffer'][2]
      self.desire_len = policy_meta.inputs['desire_pulse'][2]
      self.takes_action_t = 'action_t' in policy_meta.inputs
      self.layout = Layout(name=name, warped_shape=(2, 6, height, width), packed_nelem=self.desire_len + 4,
                           output_nelem=n_vision + n_policy, hidden_range=self.hidden, output_slices=slices)
      layout_held(self.layout)
      if self.hidden[1] - self.hidden[0] != self.feat_dim or self.hidden[1] > n_vision:
        raise BackendError(f"vision's hidden state is {self.hidden[1] - self.hidden[0]} values and the policy takes {self.feat_dim} a step")
    except BackendError as e:
      raise BackendError(f"{Path(vision_path).name} and {Path(policy_path).name} are not a split model that can be run: {e}") from e
    except Exception as e:   # whatever files that are not a vision and a policy graph make their readers raise
      said = str(e).strip().splitlines()[0] if str(e).strip() else ''
      raise BackendError(f"{Path(vision_path).name} and {Path(policy_path).name} are not a split model that can be run: {type(e).__name__}: {said}") from e
    self.vision, self.policy = _session(vision_path, threads), _session(policy_path, threads)
    ort: Any = importlib.import_module('onnxruntime')
    self.info = {'backend': 'onnxruntime-cpu', 'runtime_version': ort.__version__, 'threads': threads, 'layout': 'split',
                 'checkpoint': [vision_meta.model_checkpoint, policy_meta.model_checkpoint]}
    _held_to_pin(name, None, None, 'split')
    self.img_q, self.feat_q, self.desire_q = self._empty()

  def _empty(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    _, _, height, width = self.layout.warped_shape
    return (np.zeros((2, FRAME_SKIP + 1, 6, height, width), np.uint8),
            np.zeros((FRAME_SKIP * (self.steps - 1) + 1, self.feat_dim), np.float32),
            np.zeros((FRAME_SKIP * self.steps, self.desire_len), np.float32))

  def infer(self, frame_id: int, warped: np.ndarray, packed: np.ndarray, reset: bool, hold_s: float) -> Reply:
    packed = _finite_inputs(warped, packed, self.layout)
    t0 = time.perf_counter()
    desire, traffic_convention, action_t = packed[:self.desire_len], packed[self.desire_len:self.desire_len + 2], packed[self.desire_len + 2:]
    # a reset starts this frame from empty queues; the backend's own are replaced only at the commit below
    old_img_q, old_feat_q, old_desire_q = self._empty() if reset else (self.img_q, self.feat_q, self.desire_q)
    img_q = np.concatenate([old_img_q[:, 1:], np.asarray(warped, np.uint8).reshape(2, 1, *old_img_q.shape[2:])], axis=1)
    desire_q = np.concatenate([old_desire_q[1:], desire[None]])
    frames = img_q[:, ::FRAME_SKIP].reshape(2, 1, -1, *img_q.shape[3:])
    # each graph is asked for its driving output by name: whichever of its outputs comes first is not taken for it
    vision = np.asarray(self.vision.run([SPLIT_OUTPUT], _feed(self.vision, {'img': frames[0], 'big_img': frames[1]}))[0], np.float32).reshape(-1)
    if vision.size != self.n_vision:
      # said outright: a vision output as wide as the whole pair's would otherwise pass for the pair's. Nothing is kept
      return Reply(None, frame_id, server_ms=(time.perf_counter() - t0) * 1e3,
                   fault=f"the vision graph answered {vision.size} values, its output is {self.n_vision}")
    start, stop = self.hidden
    feat_q = np.concatenate([old_feat_q[1:], vision[start:stop][None]])
    values = {'desire_pulse': desire_q.reshape(self.steps, FRAME_SKIP, -1).max(axis=1), 'traffic_convention': traffic_convention,
              'features_buffer': feat_q[::FRAME_SKIP]}
    if self.takes_action_t:
      values['action_t'] = action_t
    policy = np.asarray(self.policy.run([SPLIT_OUTPUT], _feed(self.policy, values))[0], np.float32).reshape(-1)
    output = np.concatenate([vision, policy])
    server_ms = (time.perf_counter() - t0) * 1e3
    if policy.size != self.n_policy:
      return Reply(None, frame_id, server_ms=server_ms, fault=f"the policy graph answered {policy.size} values, its output is {self.n_policy}")
    # the three queues are this layout's whole state: built beside the old ones above, they replace them together,
    # and only when the frame's output (which carries the features that joined the queue) is all finite
    if not (np.isfinite(output).all() and np.isfinite(feat_q).all() and np.isfinite(desire_q).all()):
      return Reply(None, frame_id, not_finite=True, server_ms=server_ms)
    self.img_q, self.desire_q, self.feat_q = img_q, desire_q, feat_q
    return Reply(zero_hidden(output, self.layout), frame_id, server_ms=server_ms)


# --- a JetLink server over TCP --------------------------------------------------------------------------------

STAND_IN_BACKEND, STAND_IN_CHECKPOINT = 'loopback', 'synthetic'
SHA256 = re.compile(r'[0-9a-f]{64}')
_STALE = re.compile(r'inference response frame (\d+), expected (\d+)')


class LinkBackend(Backend):
  """A JetLink server reached as a comma reaches it, through the pinned checkout's own client, over TCP.

  This is the path to a Mac's real backend without a comma: `jetlink-server --listen` on the Mac, this on the same
  Mac (loopback) or a wired peer. It is not the USB link: the cable, the gadget and the comma's send path are not in it.

  What a server says cannot be checked from here. The bench asks for a model by hash and the server answers that it
  has it; which weights it then computes with is the server's word. So the result records the hash as asked for and
  as reported, marked as unverified.

  What can be checked is that the server's account of itself hangs together and is the one the caller expects.
  The caller says whether it means to talk to this tool's stand-in (`stand_in`). The server says what it is three
  times: its hello names a backend, its spec names a checkpoint, and its spec names a model hash. The three are read
  separately and must agree, and must agree with the caller. The synthetic model's hash and the stand-in's names are
  reserved: a server that uses one of them is the stand-in in every respect or it is refused. Where the hello states
  the server's release or link protocol, they must be the pinned ones.
  """

  def __init__(self, host: str, port: int, sha256: str, nbytes: int, jetlink_dir: str | Path | None, onnx_path: str | Path | None = None,
               name: str = 'link', build_timeout: float = 900.0, progress: Callable[[str, float, str], None] | None = None,
               stand_in: bool = False, frames: tuple[tuple[int, ...], int] | None = None):
    if not isinstance(sha256, str) or not SHA256.fullmatch(sha256) or isinstance(nbytes, bool) or not isinstance(nbytes, int) or nbytes <= 0:
      raise BackendError('a model is asked of a server by its sha256 (64 hex digits) and its size in bytes')
    if stand_in and nbytes != SYNTHETIC_NBYTES:
      raise BackendError(f"the stand-in serves only the synthetic model, which is {SYNTHETIC_NBYTES} in size: it is not asked for at {nbytes}")
    if (sha256 == SYNTHETIC_SHA256) != stand_in:
      raise BackendError("the synthetic model's hash is reserved for this tool's stand-in: it is asked for with stand_in, and nothing else is"
                         if not stand_in else 'the stand-in serves only the synthetic model')
    pinned = pins.load()['jetlink']
    client_module = import_jetlink(jetlink_dir, 'jetlink.client')
    self.protocol = import_jetlink(jetlink_dir, 'jetlink.protocol')
    _pinned_protocol(self.protocol)
    self.link_error = import_jetlink(jetlink_dir, 'jetlink.transport.base').LinkError
    package = import_jetlink(jetlink_dir)
    local = None
    if onnx_path is not None:
      # A file given here is what a server that lacks the model is sent. What can be told of it here is told before
      # any server is reached: that it is a model at all, that it is the pinned one's kind if it runs under a pinned
      # name, and that the frames to be sent (`frames`: their shape and the width of the packed inputs) are its own.
      # With no file the model is known by its hash alone, and the server's spec is the first word on it.
      local = local_spec(onnx_path, jetlink_dir, sha256, nbytes, name)
      _held_to_pin(name, local.checkpoint, int(local.output_nelem), 'stateful' if local.stateful else 'queued', nbytes)
      if not isinstance(local.checkpoint, str):
        # a server's record states its model's checkpoint or is refused as incomplete (compare._server_problems), and
        # a server that agrees with this file would state none: no run of it over a link could be reported
        raise BackendError(f"{Path(onnx_path).name} states no checkpoint: a server's record of a model gives its checkpoint, "
                           + 'so a link run of this file could not be reported, and nothing is asked of a server for it')
      if frames is not None and (tuple(frames[0]), int(frames[1])) != (tuple(local.warped_shape), int(local.packed_nelem)):
        raise BackendError(f"the frames to send are {tuple(frames[0])} with {frames[1]} packed inputs, and {Path(onnx_path).name} takes "
                           + f"{tuple(local.warped_shape)} with {int(local.packed_nelem)}")
    try:
      self.client = client_module.JetlinkClient.open_tcp(host, port, name='rivpilot-jetlink-bench')
      hello = self.client.hello()
    except (OSError, self.link_error) as e:
      raise BackendError(f"no usable JetLink server at {host}:{port}: {e}") from e
    # what the hello alone shows to be wrong is refused before the model is asked for: asking can upload the file and
    # build an engine on a server that is not the one meant
    problem = self.hello_problem(hello, stand_in, pinned)
    if problem:
      self.client.close()
      raise BackendError(problem)
    try:
      spec = self.client.ensure_engine(sha256, nbytes, onnx_path=onnx_path, progress=progress, build_timeout=build_timeout)
    except (OSError, self.link_error) as e:
      self.client.close()
      raise BackendError(f"no usable JetLink server at {host}:{port}: {e}") from e
    problem = self.declaration_problem(hello, spec, sha256, nbytes, stand_in, pinned)
    if problem:
      self.client.close()
      raise BackendError(problem)
    kind = None if getattr(spec, 'stateful', None) is None else 'stateful' if spec.stateful else 'queued'
    try:
      # the hash is the one asked for; the rest of what the server says of the model has to be that model's too
      _held_to_pin(name, spec.checkpoint, int(spec.output_nelem), kind, spec.nbytes)
    except BackendError:
      self.client.close()
      raise
    try:
      self.layout = layout_from_spec(spec, name)
    except BackendError:
      self.client.close()
      raise
    # Before a frame is sent, whether the model was given as a file or asked for by hash alone, pinned or not: the
    # server's layout can be read as what it names, and the frames to be sent are the ones its model takes. Where a
    # file was read here the server's account is that reading, in every part; and under a pinned name its slices are
    # the ones the pin declares.
    problem = self.agreement_problem(local, spec, self.layout, name, kind)
    try:
      layout_held(self.layout)
    except BackendError as e:
      problem = problem or f"the server's layout of the model cannot be read as what it names: {e}"
    if not problem and frames is not None and (tuple(frames[0]), int(frames[1])) != (tuple(self.layout.warped_shape), self.layout.packed_nelem):
      problem = (f"the frames to send are {tuple(frames[0])} with {frames[1]} packed inputs, and the server's model takes "
                 + f"{tuple(self.layout.warped_shape)} with {self.layout.packed_nelem}")
    if problem:
      self.client.close()
      raise BackendError(problem)
    if stand_in and replace(self.layout, name=SYNTHETIC_LAYOUT.name) != SYNTHETIC_LAYOUT:
      # the stand-in's layout is fixed, and its record is held to it: a server that lays the outputs out otherwise is not it
      self.client.close()
      raise BackendError(f"the stand-in's frames and outputs are laid out as {SYNTHETIC_LAYOUT}: the server's spec gives {self.layout}")
    # what the server says it is: the only evidence of which backend and device ran, and it is the server's word
    self.info = {'backend': hello.get('backend'), 'device': hello.get('device'), 'runtime_version': hello.get('runtime_version'),
                 'server_version': hello.get('version'), 'server_protocol': hello.get('protocol'), 'client_version': package.__version__,
                 'protocol': self.protocol.VERSION,
                 'handshake': {'pinned_version': pinned['version'], 'pinned_protocol': pinned['protocol'],
                               'version_stated': 'version' in hello, 'protocol_stated': 'protocol' in hello,
                               'note': 'a stated release or protocol was held to the pin; one the hello does not state could not be'},
                 'sha256': spec.sha256, 'requested_sha256': sha256, 'nbytes': spec.nbytes, 'checkpoint': spec.checkpoint,
                 'layout': kind, 'transport': 'tcp', 'host': host, 'stand_in': stand_in, 'server_verified': False}

  @staticmethod
  def agreement_problem(local: Any, spec: Any, layout: Layout, name: str, kind: str | None) -> str | None:
    """Does what the server says of the model agree with what is known of it here? `local` is the reading of the file
    given here (local_spec), or None when the model was asked for by hash alone."""
    if local is None:   # asked for by hash alone: under a pinned name the server's slices were held to the pin's as its layout was made
      return None
    ours = layout_from_spec(local, name)
    differs = [what for what, here, there in (('frames', ours.warped_shape, layout.warped_shape), ('packed inputs', ours.packed_nelem, layout.packed_nelem),
                                              ('output width', ours.output_nelem, layout.output_nelem), ('hidden range', ours.hidden_range,
                                                  layout.hidden_range),
                                              ('output slices', ours.output_slices, layout.output_slices), ('checkpoint', local.checkpoint, spec.checkpoint),
                                              ('kind of graph', 'stateful' if local.stateful else 'queued', kind)) if here != there]
    if differs:
      return (f"the server's account of the model differs from the file read here in its {', '.join(differs)}: "
              + 'no frame is sent to a model that is not, by its own description, the one given')
    return None

  @staticmethod
  def hello_problem(hello: Any, stand_in: bool, pinned: dict) -> str | None:
    """What the hello alone shows to be wrong, before any model is asked for: what it says of itself, and whether it is
    the kind of server, the stand-in or a real one, that was asked for."""
    problem = LinkBackend._hello_statement_problem(hello, pinned)
    if problem:
      return problem
    if hello['backend'] == STAND_IN_BACKEND and not stand_in:
      return "the server is this tool's synthetic stand-in and was asked as if it were a real one: it runs no real model (see --stand-in)"
    if stand_in and hello['backend'] != STAND_IN_BACKEND:
      return 'the stand-in was asked for, and the server does not say it is the stand-in'
    return None

  @staticmethod
  def _hello_statement_problem(hello: Any, pinned: dict) -> str | None:
    if not isinstance(hello, dict):
      return 'the hello reply is not an object'
    backend = hello.get('backend')
    if not isinstance(backend, str) or not backend.strip():
      # the pinned server's hello always names its backend: one that does not has not said what it is
      return f"the hello names its backend as {backend!r}: a server says what it runs on"
    if backend == 'synthetic':
      # the name the stand-in goes by inside this process, where there is no server: reserved here as in a saved record
      return "the hello names its backend 'synthetic', the name of this tool's stand-in when it runs in this process: no server is that"
    if 'version' in hello and hello['version'] != pinned['version']:
      return f"the server says it is JetLink {hello['version']!r}, the pin is {pinned['version']}"
    if 'protocol' in hello and hello['protocol'] != pinned['protocol']:
      return f"the server says it speaks link protocol {hello['protocol']!r}, the pin is {pinned['protocol']}"
    return None

  @staticmethod
  def declaration_problem(hello: Any, spec: Any, sha256: str, nbytes: int, stand_in: bool, pinned: dict) -> str | None:
    """What is wrong with a server's account of itself, if anything. Each statement is read on its own."""
    problem = LinkBackend._hello_statement_problem(hello, pinned)
    if problem:
      return problem
    backend = hello['backend']
    if spec.sha256 != sha256:
      return f"asked for model {sha256[:16]}, the server's spec names {str(spec.sha256)[:16]}"
    if int(spec.nbytes) != nbytes:
      return f"asked for a model of {nbytes} bytes, the server's spec says {spec.nbytes}"
    if not isinstance(spec.checkpoint, str):
      # the saved record of a server is held to this too, and is refused without it: no frame is sent to make one
      return ("the server's spec states no checkpoint for the model (a text is expected): its record would be incomplete, "
              + 'and no frame is sent to make one')
    says = {'the hello backend': backend == STAND_IN_BACKEND, 'the spec checkpoint': spec.checkpoint == STAND_IN_CHECKPOINT,
            'the spec model hash': spec.sha256 == SYNTHETIC_SHA256}
    if len(set(says.values())) != 1:
      yes, no = [k for k, v in says.items() if v], [k for k, v in says.items() if not v]
      return f"the server contradicts itself: {' and '.join(yes)} say it is this tool's synthetic stand-in, {' and '.join(no)} say it is not"
    if all(says.values()) and not stand_in:
      return "the server is this tool's synthetic stand-in and was asked as if it were a real one: it runs no real model (see --stand-in)"
    if stand_in and not all(says.values()):
      return 'the stand-in was asked for, and the server does not say it is the stand-in'
    if stand_in and (isinstance(spec.nbytes, bool) or not isinstance(spec.nbytes, int) or spec.nbytes != SYNTHETIC_NBYTES):
      # its hash, its names and its size are the stand-in's own, live and in a saved record: one that gives another size is not it
      return f"the stand-in's synthetic model is {SYNTHETIC_NBYTES} in size, and the server's spec says {spec.nbytes}"
    return None

  def infer(self, frame_id: int, warped: np.ndarray, packed: np.ndarray, reset: bool, hold_s: float) -> Reply:
    # The client's send and its read are two calls, and a failure says something different in each. A link already
    # known to be dead is refused before the transport is touched: nothing went. Any other failure of the send
    # leaves it unknown how much of the frame went. Only once the send has returned is the frame known to be out.
    if self.client.dead:
      raise BackendError('the link has already failed: nothing of this frame was sent', stage=BEFORE_SEND)
    try:
      seq = self.client.infer_begin(np.ascontiguousarray(warped, np.uint8), np.ascontiguousarray(packed, np.float32), frame_id=frame_id, reset=reset)
    except self.link_error as e:
      raise BackendError(f"the send failed: {e}", stage=IN_SEND) from e
    try:
      output = self.client.infer_end(seq, hold=hold_s)
    except self.protocol.NotFinite:
      return Reply(None, frame_id, not_finite=True, server_ms=self.client.last_timings[2] / 1e3)
    except self.link_error as e:
      stale = _STALE.search(str(e))
      raise BackendError(str(e), stale_frame_id=int(stale.group(1)) if stale else None, stage=IN_RECEIVE) from e
    if output is None:
      return Reply(None)
    return Reply(np.array(output, np.float32), frame_id, server_ms=self.client.last_timings[2] / 1e3)

  def close(self) -> None:
    try:
      self.client.leave(self.protocol.LEAVE_STOPPED)
    finally:
      self.client.close()
