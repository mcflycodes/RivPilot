"""Provision control maps while parked; collect only the latest usable GPS fix.

The supervisor stays responsive while the worker downloads/compiles. Ignition,
stale deviceState or metered connectivity clears permission and kills the whole
worker process group. No region is published by an onroad planner.
"""
from __future__ import annotations

import contextlib
import multiprocessing
import os
import signal
import time
from pathlib import Path

from tools.rivpilot.osm.provisioning import MAX_POSITION_AGE, RETRY_DELAY, ROOT, Unavailable, atomic_json, provision, read_json


def worker(root: Path, position: dict, permission) -> None:
  os.setsid()
  from openpilot.common.params import Params
  from openpilot.selfdrive.selfdrived.alertmanager import set_offroad_alert
  params = Params()

  def allowed() -> bool:
    return permission.is_set() and params.get_bool('IsOffroad') and not params.get_bool('IsOnroad')

  try:
    status = provision(root, position['lat'], position['lon'], allowed)
  except Exception as exc:
    # Do not log source URLs, coordinates or downloaded content.
    status = str(exc) if isinstance(exc, Unavailable) else type(exc).__name__
  if allowed():
    atomic_json(root / 'status.json', {'status': status, 'time': time.time()}, allowed)  # noqa: TID251 - persisted OSM timestamps use UTC epoch time
    set_offroad_alert('Offroad_ControlMapUnknown', status != 'ready', status.replace('_', ' '))


class Supervisor:
  """A fresh offroad/network decision is required on every supervisor tick."""
  def __init__(self, root: Path, *, event=None, factory=None, kill_group=os.killpg):
    self.root = root
    self.permission = event if event is not None else multiprocessing.Event()
    self.factory = factory if factory is not None else multiprocessing.Process
    self.kill_group = kill_group
    self.process = None
    self.last_attempt = -float('inf')
    self.last_offroad = False

  def tick(self, offroad: bool, connected: bool, position: dict, now: float) -> None:
    allowed = offroad and connected
    if allowed:
      self.permission.set()
    else:
      self.permission.clear()
      if self.process is not None and self.process.is_alive():
        with contextlib.suppress(ProcessLookupError):
          if self.process.pid is not None:
            self.kill_group(self.process.pid, signal.SIGKILL)
        self.process.kill()
        self.process.join()
        self.process = None
    if offroad and not self.last_offroad:
      self.last_attempt = -float('inf')
    self.last_offroad = offroad
    if self.process is not None and not self.process.is_alive():
      self.process.join()
      self.process = None
    recent = isinstance(position.get('time'), (int, float)) and 0 <= now - position['time'] <= MAX_POSITION_AGE
    if allowed and recent and self.process is None and now - self.last_attempt >= RETRY_DELAY:
      self.last_attempt = now
      self.process = self.factory(target=worker, args=(self.root, position, self.permission), daemon=True)
      self.process.start()


def main() -> None:
  import math
  from openpilot.cereal import messaging
  from openpilot.common.params import Params
  from openpilot.selfdrive.selfdrived.alertmanager import set_offroad_alert

  ROOT.mkdir(parents=True, exist_ok=True)
  params = Params()
  sm = messaging.SubMaster(['deviceState', 'gpsLocationSP'])
  supervisor = Supervisor(ROOT)
  last_save = 0.
  position = read_json(ROOT / 'position.json')
  while True:
    sm.update(500)
    now = time.time()  # noqa: TID251 - persisted position age across reboots
    gps = sm['gpsLocationSP']
    if (sm.updated['gpsLocationSP'] and sm.valid['gpsLocationSP'] and gps.hasFix
        and all(math.isfinite(x) for x in (gps.latitude, gps.longitude, gps.horizontalAccuracy))
        and -90 < gps.latitude < 90 and -180 <= gps.longitude <= 180 and 0 < gps.horizontalAccuracy <= 20):
      position = {'lat': gps.latitude, 'lon': gps.longitude, 'time': now}
      if now - last_save >= 60:
        # Position is a private local seed, not a map/database publication.
        atomic_json(ROOT / 'position.json', position, lambda: True)
        last_save = now
    offroad = (sm.all_checks(['deviceState']) and not sm['deviceState'].started
               and params.get_bool('IsOffroad') and not params.get_bool('IsOnroad'))
    connected = not sm['deviceState'].networkMetered and sm['deviceState'].networkType != 'none'
    if offroad and not supervisor.last_offroad:
      set_offroad_alert('Offroad_ControlMapUnknown', True, 'Checking maps; connect to unmetered internet while parked.')
    supervisor.tick(offroad, connected, position, now)


if __name__ == '__main__':
  main()
