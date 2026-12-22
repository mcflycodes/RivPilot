"""A stand-in JetLink server on a local TCP port, for exercising the bench and JetLink's own client with no host.

It speaks the pinned checkout's protocol through that checkout's own framing code (the checkout is verified
before anything is imported from it), serves the synthetic model of
backends.SyntheticModel, and can be scripted to answer late, not at all, for the wrong frame, with the previous
output, with a not-finite status, or to drop the connection. It runs no real model and proves nothing about a Mac.
"""
import json
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np

from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, SYNTHETIC_NBYTES, SYNTHETIC_SHA256, STAND_IN_BACKEND, STAND_IN_CHECKPOINT
from tools.rivpilot.jetlink_bench.backends import SyntheticModel, _pinned_protocol, import_jetlink


def synthetic_spec() -> dict:
  """The synthetic model as a JetLink spec: a stateful graph that takes the frame, the three packed inputs and nothing else.
  It carries the synthetic model's own hash, never one it was asked for."""
  layout = SYNTHETIC_LAYOUT
  return {'sha256': SYNTHETIC_SHA256, 'nbytes': SYNTHETIC_NBYTES, 'frame_skip': 4, 'checkpoint': STAND_IN_CHECKPOINT,
          'input_shapes': {'new_img': list(layout.warped_shape), 'desire': [8], 'traffic_convention': [1, 2], 'action_t': [1, 2]},
          'output_shapes': {'outputs': [1, layout.output_nelem]},
          'output_slices': {name: list(span) for name, span in layout.output_slices.items()}, 'extra_inputs': []}


class LoopbackServer:
  """`latency_ms(index)` delays the reply to the index-th frame; `faults` maps a frame index to `missing`, `stale`,
  `repeat`, `not_finite`, `nan` (a NaN in a reply sent as good) or `drop`. Frame indices count INFER_REQs over the
  server's life. Like the synthetic backend, it moves its model on only for a frame it answers as itself: a frame it
  drops, leaves unanswered, flags or answers wrongly changes nothing, the frame's reset included."""

  def __init__(self, jetlink_dir: str | Path | None, host: str = '127.0.0.1', port: int = 0,
               latency_ms: Callable[[int], float] = lambda index: 0.0, faults: dict[int, str] | None = None):
    self.P = import_jetlink(jetlink_dir, 'jetlink.protocol')
    _pinned_protocol(self.P)
    self.tcp = import_jetlink(jetlink_dir, 'jetlink.transport.tcp')
    self.base = import_jetlink(jetlink_dir, 'jetlink.transport.base')
    self.version = import_jetlink(jetlink_dir).__version__
    self.latency_ms, self.faults = latency_ms, faults or {}
    self.model = SyntheticModel()
    self.frames = 0
    self.last_reply: np.ndarray | None = None
    self.stopping = threading.Event()
    self.listener = socket.create_server((host, port))
    self.listener.settimeout(0.2)
    self.port = self.listener.getsockname()[1]
    self.thread = threading.Thread(target=self._serve, name='jetlink-loopback', daemon=True)

  def start(self) -> 'LoopbackServer':
    self.thread.start()
    return self

  def stop(self) -> None:
    self.stopping.set()
    self.thread.join(timeout=5)
    self.listener.close()

  def __enter__(self) -> 'LoopbackServer':
    return self.start()

  def __exit__(self, *exc) -> None:
    self.stop()

  def _serve(self) -> None:
    while not self.stopping.is_set():
      try:
        connection, _ = self.listener.accept()
      except TimeoutError:
        continue
      except OSError:
        return
      transport = self.tcp.TcpTransport(connection)
      try:
        self._session(transport)
      except self.base.LinkError:
        pass   # the client went away
      finally:
        transport.close()

  def _session(self, transport) -> None:
    P = self.P
    while not self.stopping.is_set():
      try:
        message = transport.recv(timeout=0.2)
      except self.base.LinkTimeout:
        continue
      kind, seq, payload = message.msg_type, message.seq, bytes(message.payload)
      if kind == P.Msg.HELLO_REQ:
        self.model.reset()
        transport.send_json(P.Msg.HELLO_RESP, seq, {'backend': STAND_IN_BACKEND, 'device': 'synthetic', 'runtime_version': 'none',
                                                    'version': self.version, 'protocol': P.VERSION, 'engine_state': 'none'})
      elif kind == P.Msg.ENGINE_REQ:
        request = json.loads(payload)
        if request.get('sha256') == SYNTHETIC_SHA256:
          transport.send_json(P.Msg.ENGINE_RESP, seq, {'state': 'ready', 'sha256': SYNTHETIC_SHA256, 'spec': synthetic_spec()})
        else:
          # the stand-in has one model. Asked for any other it says so; it never echoes a hash it does not compute with
          transport.send_json(P.Msg.ENGINE_RESP, seq, {'state': 'failed', 'sha256': str(request.get('sha256')),
                                                       'detail': 'this is the synthetic stand-in: it serves only the synthetic model'})
      elif kind == P.Msg.INFER_REQ:
        if not self._infer(transport, seq, payload):
          return
      elif kind == P.Msg.PING:
        transport.send(P.Msg.PONG, seq)
      elif kind == P.Msg.STATE_REQ:
        transport.send_json(P.Msg.STATE_RESP, seq, {'frames': self.frames})
      elif kind != P.Msg.LEAVE:
        transport.send_json(P.Msg.ERROR, seq, {'error': 'unknown_message', 'detail': str(kind)})

  def _infer(self, transport, seq: int, payload: bytes) -> bool:
    """Answer one frame. False when the scripted fault is to drop the connection."""
    P, layout = self.P, SYNTHETIC_LAYOUT
    index, fault = self.frames, self.faults.get(self.frames)
    self.frames += 1
    started = time.perf_counter()
    frame_id, flags = P.unpack_infer_req(payload)
    if len(payload) != P.INFER_REQ_SIZE + layout.warped_nbytes + layout.packed_nelem * 4:
      transport.send(P.Msg.INFER_RESP, seq, (P.pack_infer_resp(frame_id, P.Status.BAD_SHAPE, 0, 0, 0),))
      return True
    warped = np.frombuffer(payload, np.uint8, layout.warped_nbytes, P.INFER_REQ_SIZE)
    packed = np.frombuffer(payload, np.float32, layout.packed_nelem, P.INFER_REQ_SIZE + layout.warped_nbytes)
    if fault == 'drop':
      return False
    if fault == 'missing':
      return True
    time.sleep(self.latency_ms(index) / 1e3)
    if fault == 'not_finite':
      transport.send(P.Msg.INFER_RESP, seq, (P.pack_infer_resp(frame_id, P.Status.NOT_FINITE, 0, 0, 0),))
      return True
    reset = bool(flags & P.Flag.RESET_QUEUES)
    if fault == 'repeat' and self.last_reply is not None:
      output = self.last_reply
    elif fault in ('stale', 'nan'):
      beside = SyntheticModel()   # an answer that will not count is worked out beside the model
      beside.state = np.zeros_like(self.model.state) if reset else self.model.state.copy()
      output = beside.step(warped, packed)
      if fault == 'nan':
        output[0] = np.nan
    else:
      if reset:
        self.model.reset()
      output = self.model.step(warped, packed)
      self.last_reply = output
    if not flags & P.Flag.WANT_HIDDEN:
      start, stop = layout.hidden_range or (0, 0)
      output = np.concatenate([output[:start], output[stop:]])
    total_us = int((time.perf_counter() - started) * 1e6)
    answered = frame_id - 1 if fault == 'stale' else frame_id
    transport.send(P.Msg.INFER_RESP, seq, (P.pack_infer_resp(answered, P.Status.OK, total_us, 0, total_us), np.ascontiguousarray(output, np.float32)))
    return True
