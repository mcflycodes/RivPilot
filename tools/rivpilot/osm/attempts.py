"""Durable parked-session admission; no wall-clock retry or download timers."""
import json
from pathlib import Path
from uuid import uuid4

from tools.rivpilot.osm.provisioning import Unavailable, atomic_json

MAX_FAILURES = 3
BLOCKED = 'Map setup failed 3 times; will retry after a software update'
DEFERRED = 'Map setup temporarily unavailable; will retry next parked session'


class CorruptState(Unavailable):
  """State parsed incorrectly or failed validation; I/O failures are not corruption."""


def load_state(path: Path) -> dict:
  try:
    value = json.loads(path.read_text())
    if not isinstance(value, dict):
      raise ValueError
    return value
  except FileNotFoundError:
    return {}
  except (ValueError, RecursionError) as exc:
    raise CorruptState('map_attempt_state_unavailable') from exc


class Attempts:
  def __init__(self, root: Path, version: str):
    if not version:
      raise Unavailable('map_software_version_unknown')
    self.root, self.version = root, version
    self.session = None
    self.session_error = None
    self.drive_observed = False
    self.load_session()

  def load_session(self) -> None:
    self.session_error = None
    try:
      self.session = load_state(self.root / 'park-session.json')
      if self.session and (not isinstance(self.session.get('onroad'), bool) or not isinstance(self.session.get('id'), str)
                           or not isinstance(self.session.get('version'), str) or not self.session['version']):
        raise CorruptState('map_session_state_unavailable')
    except Exception as exc:
      self.session_error = exc

  def block_unreadable(self, allowed) -> None:
    # Repair only while parked. A versioned block survives restart but not an update.
    self.root.mkdir(parents=True, exist_ok=True)
    atomic_json(self.root / 'attempt.json', {'version': self.version, 'session': '', 'token': '',
                'failures': MAX_FAILURES, 'status': 'map state unreadable'}, allowed)
    state = {'version': self.version, 'id': uuid4().hex, 'onroad': False}
    atomic_json(self.root / 'park-session.json', state, allowed)
    self.session, self.session_error = state, None

  def refund(self, token: str, status: str, allowed) -> None:
    state = self.state()
    if state.get('token') == token and state.get('status') == 'running':
      state['failures'] = max(0, state['failures'] - 1)
      state['status'] = status
      atomic_json(self.root / 'attempt.json', state, allowed)

  def observe(self, *, offroad: bool, onroad: bool) -> str | None:
    if not offroad and not onroad:
      return None  # Unknown/stale state never creates a parked session.
    if onroad and self.drive_observed:
      return None  # No per-tick filesystem reads or repeated write attempts while driving.
    new_park = offroad and self.drive_observed
    self.drive_observed = onroad
    if new_park and isinstance(self.session_error, OSError):
      # Retry transient storage only after a confirmed drive, never every tick.
      # A failed drive-start save still has the observed onroad state in memory.
      if self.session is None:
        self.load_session()
      else:
        self.session_error = None
      if self.session_error is None and self.session:
        self.session['onroad'] = True
    if self.session_error is not None:
      raise self.session_error
    path = self.root / 'park-session.json'
    state = dict(self.session or {})
    if not state or state.get('version') != self.version or (offroad and state['onroad']):
      state = {'version': self.version, 'id': uuid4().hex, 'onroad': onroad}
      self.save_session(path, state, lambda: offroad or onroad)
    elif onroad and not state['onroad']:
      # Only session bookkeeping is written onroad, from fresh started=True.
      # Persist before returning so a reboot in this drive cannot lose the transition.
      state['onroad'] = True
      self.save_session(path, state, lambda: onroad)
    self.session = state
    session = state['id']
    if not isinstance(session, str):
      raise CorruptState('map_session_state_unavailable')
    return session if offroad else None

  def save_session(self, path, state, allowed) -> None:
    self.session = state
    try:
      self.root.mkdir(parents=True, exist_ok=True)
      atomic_json(path, state, allowed)
    except Exception as exc:
      self.session_error = exc
      raise

  def state(self) -> dict:
    state = load_state(self.root / 'attempt.json')
    if set(state) == {'after'} and isinstance(state['after'], (int, float)):
      return {}  # Build 4's obsolete six-hour deadline does not block admission.
    if not state:
      return {}
    if not isinstance(state.get('version'), str) or not state['version']:
      raise CorruptState('map_attempt_state_unavailable')
    if state['version'] != self.version:
      return {}
    if (type(state.get('failures')) is not int or not 0 <= state['failures'] <= MAX_FAILURES
        or not all(isinstance(state.get(k), str) for k in ('session', 'token', 'status'))):
      raise CorruptState('map_attempt_state_unavailable')
    return state

  def reserve(self, session: str, allowed) -> str:
    state = self.state()
    if state.get('failures', 0) >= MAX_FAILURES or state.get('session') == session:
      raise Unavailable('map_attempt_not_eligible')
    token = uuid4().hex
    # Charge failure before spawning: crash, reboot or cancellation cannot evade
    # the cap. Only a completed successful attempt resets consecutive failures.
    atomic_json(self.root / 'attempt.json', {'version': self.version, 'session': session, 'token': token,
                'failures': state.get('failures', 0) + 1, 'status': 'running'}, allowed)
    return token

  def finish(self, token: str, status: str, allowed) -> str:
    state = self.state()
    if state.get('token') != token:
      raise Unavailable('map_attempt_changed')
    if status == 'ready':
      state['failures'] = 0
    elif state['failures'] >= MAX_FAILURES:
      status = BLOCKED
    state['status'] = status
    atomic_json(self.root / 'attempt.json', state, allowed)
    return status
