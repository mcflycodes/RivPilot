"""Durable parked-session admission; no wall-clock retry or download timers."""
import json
from pathlib import Path
from uuid import uuid4

from tools.rivpilot.osm.provisioning import Unavailable, atomic_json

MAX_FAILURES = 3
BLOCKED = 'Map setup failed 3 times; will retry after a software update'


def load_state(path: Path) -> dict:
  try:
    value = json.loads(path.read_text())
    if not isinstance(value, dict):
      raise ValueError
    return value
  except FileNotFoundError:
    return {}
  except (OSError, ValueError) as exc:
    raise Unavailable('map_attempt_state_unavailable') from exc


class Attempts:
  def __init__(self, root: Path, version: str):
    if not version:
      raise Unavailable('map_software_version_unknown')
    self.root, self.version = root, version

  def observe(self, *, offroad: bool, onroad: bool) -> str | None:
    if not offroad and not onroad:
      return None  # Unknown/stale state never creates a parked session.
    path = self.root / 'park-session.json'
    state = load_state(path)
    if state and (not isinstance(state.get('onroad'), bool) or not isinstance(state.get('id'), str)):
      raise Unavailable('map_session_state_unavailable')
    if not state or state.get('version') != self.version or (offroad and state['onroad']):
      state = {'version': self.version, 'id': uuid4().hex, 'onroad': onroad}
      self.root.mkdir(parents=True, exist_ok=True)
      atomic_json(path, state, lambda: offroad or onroad)
    elif onroad and not state['onroad']:
      # Only session bookkeeping is written onroad, from fresh started=True.
      # Persist before returning so a reboot in this drive cannot lose the transition.
      state['onroad'] = True
      atomic_json(path, state, lambda: onroad)
    session = state['id']
    if not isinstance(session, str):
      raise Unavailable('map_session_state_unavailable')
    return session if offroad else None

  def state(self) -> dict:
    state = load_state(self.root / 'attempt.json')
    if set(state) == {'after'} and isinstance(state['after'], (int, float)):
      return {}  # Build 4's obsolete six-hour deadline does not block admission.
    if not state or state.get('version') != self.version:
      return {}
    if (type(state.get('failures')) is not int or not 0 <= state['failures'] <= MAX_FAILURES
        or not all(isinstance(state.get(k), str) for k in ('session', 'token', 'status'))):
      raise Unavailable('map_attempt_state_unavailable')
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
