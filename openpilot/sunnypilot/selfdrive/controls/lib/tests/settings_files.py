"""For tests: stand-ins for the settings store whose Blendful and lane centering switches are real files, since
lane_correction reads the two from their files and not through the store, and ways to put a real store's files
into the states a read has to tell apart."""
import contextlib
import fcntl
import os
import shutil
import tempfile
import threading
import time

from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import BLENDFUL_KEY, CENTERING_KEY, KEYS

DEFAULTS = {BLENDFUL_KEY: False, CENTERING_KEY: False}  # as declared in common/params_keys.h: neither is on until it is turned on


def values_folder(params) -> str:
  return os.path.normpath(params.get_param_path())


def put_file(params, key: str, contents: bytes | None) -> None:
  """That switch's file with exactly those contents, put in place in one step as the store does. None: no file."""
  path = os.path.join(values_folder(params), key)
  if os.path.isdir(path) and not os.path.islink(path):
    shutil.rmtree(path)
  if contents is None:
    with contextlib.suppress(FileNotFoundError):
      os.unlink(path)
    return
  with open(path + ".new", "wb") as f:
    f.write(contents)
  os.replace(path + ".new", path)


def put_folder(params, key: str) -> None:
  """A folder where that switch's file should be: something no read can take for a value, whoever runs the test."""
  put_file(params, key, None)
  os.mkdir(os.path.join(values_folder(params), key))


def put_link(params, key: str, to: str) -> None:
  put_file(params, key, None)
  os.symlink(to, os.path.join(values_folder(params), key))


class Switches(dict):
  """The values of a stand-in store. The two switches are kept as files as well, written as the store writes them:
  True as 1, False as 0. Any other value, a 0 or a 1 that is not a bool included, is written as something no read
  can take for either."""
  def __init__(self, params, values):
    super().__init__()
    self._params = params
    self.update(values)

  def __setitem__(self, key, value):
    super().__setitem__(key, value)
    if key in KEYS:
      put_file(self._params, key, b"1" if value is True else b"0" if value is False else b"not a switch: " + repr(value).encode())

  def update(self, *args, **kwargs):
    for key, value in dict(*args, **kwargs).items():
      self[key] = value


class SwitchFiles:
  """What a stand-in store needs for the two switches to be read from it: a folder of values with the store's own
  lock file beside it, and the declared defaults."""
  folder: tempfile.TemporaryDirectory
  values: Switches

  def keep(self, values: dict, unreadable=()) -> None:
    self.folder = tempfile.TemporaryDirectory()
    os.mkdir(os.path.join(self.folder.name, "d"))
    self.values = Switches(self, values)
    for key in unreadable:
      put_folder(self, key)

  def get_param_path(self, key=""):
    return os.path.join(self.folder.name, "d", key)

  def get_default_value(self, key):
    return DEFAULTS.get(key)


@contextlib.contextmanager
def store_busy(params):
  """As while the store is in the middle of changing a value: its own lock, held as a writer holds it."""
  fd = os.open(os.path.join(lane_correction._store_root(params), lane_correction.STORE_LOCK_NAME), os.O_RDONLY | os.O_CREAT, 0o775)
  try:
    fcntl.flock(fd, fcntl.LOCK_EX)
    yield
  finally:
    os.close(fd)


def hold_store(params, seconds: float) -> threading.Thread:
  """Another writer taking the store's own lock, on a thread of its own. Returns once it is held; it is given up
  `seconds` later."""
  taken = threading.Event()

  def hold():
    with store_busy(params):
      taken.set()
      time.sleep(seconds)

  thread = threading.Thread(target=hold, daemon=True)
  thread.start()
  assert taken.wait(5)
  return thread


class BusyOnceWritten:
  """A store that another writer takes the lock of, for `seconds`, the moment a write of one of the two switches
  through it has landed: what reading that value back then meets. `keys` are the settings it does that for, when
  they are not the two switches."""
  def __init__(self, params, seconds: float, keys=KEYS):
    self.params, self.seconds, self.keys, self.holders = params, seconds, tuple(keys), []

  def put_bool(self, key, value, block=False):
    self.params.put_bool(key, value, block=True)
    if key in self.keys:
      self.holders.append(hold_store(self.params, self.seconds))

  def put(self, key, value, block=False):
    self.params.put(key, value, block=True)
    if key in self.keys:
      self.holders.append(hold_store(self.params, self.seconds))

  def settle(self) -> None:
    for holder in self.holders:
      holder.join(10)

  def __getattr__(self, name):
    return getattr(self.params, name)
