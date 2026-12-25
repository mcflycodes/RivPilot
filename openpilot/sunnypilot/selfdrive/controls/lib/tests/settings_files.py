"""For tests: stand-ins for the settings store whose lane centering switch, and the Blendful switch an earlier
build left, are real files, since lane_correction reads the two from their files and not through the store, and
ways to put a real store's files into the states a read has to tell apart. And what the model process of a build
that had Blendful said with a command, which nothing in this build says.

Lane centering stored on here means stored on as turn_on() leaves it: the switch, and beside it the record that
it was turned on while parked (CHOICE_KEY). A switch stored on without the record, as a default once stored it,
is asked for by name: `chosen=False`, or the switch's own file put in place."""
import contextlib
import fcntl
import os
import shutil
import tempfile
import threading
import time

from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import CENTERING_KEY, CHOICE_KEY, HOLD_ENV, HOLD_KEY, KEYS, RETIRED_KEY, \
                                                                         LaneCorrection, reading, stamp_command

DEFAULTS = {CENTERING_KEY: False}  # as declared in common/params_keys.h. The store declares nothing for the leftover


def publish_as_a_build_with_blendful(pm, model_v2_send, sp_send) -> None:
  """A command as the model process of a build that had Blendful published one that held some of it: the message
  named, the statement sent and logged first, and the statement saying Blendful. Nothing in this build says that."""
  log_mono_time = int(model_v2_send.logMonoTime)
  stamp_command(sp_send.modelDataV2SP, model_v2_send.modelV2, log_mono_time)
  sp_send.modelDataV2SP.command.laneCorrection = LaneCorrection.blendful
  if sp_send.logMonoTime >= log_mono_time:
    sp_send.logMonoTime = max(log_mono_time - 1, 0)
  pm.send('modelDataV2SP', sp_send)
  pm.send('modelV2', model_v2_send)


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


def leave(params, value: bool | bytes | None) -> None:
  """What an earlier build left of its Blendful switch: a file this build's store has no setting for, with those
  contents (True as 1, False as 0, None for no file). Put there as that build's store put it, holding the
  store's own lock, so that a read in progress does not see it change."""
  with store_busy(params):
    put_file(params, RETIRED_KEY, value if value is None or isinstance(value, bytes) else b"1" if value else b"0")


def record_choice(params, chosen: bool | bytes | None) -> None:
  """The record that lane centering was turned on while parked, as stored: True as turn_on() stores it, None for
  none, or those very bytes."""
  if chosen is None:
    params.remove(CHOICE_KEY)
  elif isinstance(chosen, bytes):
    with store_busy(params):
      put_file(params, CHOICE_KEY, chosen)
  else:
    params.put_bool(CHOICE_KEY, chosen, block=True)


def store_centering(params, centering: bool | None, chosen: bool | bytes | None = None) -> None:
  """Lane centering's switch through the store, and the record of the parked choice as turn_on() and turn_off()
  leave it beside that switch: there for on, none otherwise. `chosen` says otherwise: False for a switch that is
  on with no record, as a default once stored it."""
  record = (True if centering is True else None) if chosen is None else None if chosen is False else chosen
  if record is not None:  # in their order: the record before a switch that is on, and after one that is off
    record_choice(params, record)
  if centering is None:
    params.remove(CENTERING_KEY)
  else:
    params.put_bool(CENTERING_KEY, centering, block=True)
  if record is None:
    record_choice(params, None)


def store_pair(params, retired: bool | bytes | None, centering: bool | None, chosen: bool | bytes | None = None) -> None:
  """The pair as stored: the leftover as an earlier build stored it, lane centering as store_centering stores it."""
  leave(params, retired)
  store_centering(params, centering, chosen)


def store_switch(params, key: str, value: bool) -> None:
  """One of the pair, stored under the store's own lock by whoever stores it."""
  if key == RETIRED_KEY:
    leave(params, value)
  else:
    store_centering(params, value)


def hold(params, value: bool | bytes | None = True) -> None:
  """Lane centering held off in the store, as a start that could not store it off leaves it. None: no hold."""
  with store_busy(params):
    put_file(params, HOLD_KEY, value if value is None or isinstance(value, bytes) else b"1" if value else b"0")


def is_held(params) -> bool:
  """Whether lane centering is held off, by a reading of a store that is not busy."""
  read = reading(params)
  assert read is not None
  return read.held


@contextlib.contextmanager
def start_environment():
  """The environment as a start finds it and leaves it: nothing in it holds lane centering off going in, and
  whatever the start said there is taken out again afterwards, so no later test runs as a process of that start."""
  before = os.environ.pop(HOLD_ENV, None)
  try:
    yield
  finally:
    os.environ.pop(HOLD_ENV, None)
    if before is not None:
      os.environ[HOLD_ENV] = before


def put_folder(params, key: str) -> None:
  """A folder where that switch's file should be: something no read can take for a value, whoever runs the test."""
  put_file(params, key, None)
  os.mkdir(os.path.join(values_folder(params), key))


def put_link(params, key: str, to: str) -> None:
  put_file(params, key, None)
  os.symlink(to, os.path.join(values_folder(params), key))


def as_stored(key: str, value) -> bytes | None:
  """One of lane centering's seven own settings as the store writes it: its switch as 1 or 0, a number as its
  text. None, for one that is not stored, is no file. A value that is not of the setting's own type is written
  as something the store makes no value of."""
  if value is None:
    return None
  if isinstance(TUNING[key][0], bool):
    return (b"1" if value else b"0") if isinstance(value, bool) else b"not a switch: " + repr(value).encode()
  if isinstance(value, bool) or not isinstance(value, (int, float)):
    return b"not a number: " + repr(value).encode()
  return str(float(value)).encode()


class Switches(dict):
  """The values of a stand-in store. The two switches are kept as files as well, written as the store writes them:
  True as 1, False as 0. Any other value, a 0 or a 1 that is not a bool included, is written as something no read
  can take for either. Lane centering's switch set to True is stored as a parked choice, with its record beside
  it, and set to anything else with none. The record and the hold are kept as files too when set by name, and so
  is each of lane centering's seven own settings (as_stored): lane centering is selected only as the whole
  configuration, read from those files with the switch."""
  def __init__(self, params, values):
    super().__init__()
    self._params = params
    self.update(values)

  def __setitem__(self, key, value):
    super().__setitem__(key, value)
    if key in KEYS:
      put_file(self._params, key, b"1" if value is True else b"0" if value is False else b"not a switch: " + repr(value).encode())
      if key == CENTERING_KEY:
        put_file(self._params, CHOICE_KEY, b"1" if value is True else None)
    elif key in (CHOICE_KEY, HOLD_KEY):
      put_file(self._params, key, None if value is None else b"1" if value is True else b"0" if value is False else bytes(value))
    elif key in TUNING:
      put_file(self._params, key, as_stored(key, value))

  def update(self, *args, **kwargs):
    for key, value in dict(*args, **kwargs).items():
      self[key] = value


class SwitchFiles:
  """What a stand-in store needs for the two switches to be read from it: a folder of values with the store's own
  lock file beside it, and the declared defaults. Lane centering's seven own settings are files in it too, as
  every start leaves them in the real store: each at its declared default unless `values` names it."""
  folder: tempfile.TemporaryDirectory
  values: Switches

  def keep(self, values: dict, unreadable=()) -> None:
    self.folder = tempfile.TemporaryDirectory()
    os.mkdir(os.path.join(self.folder.name, "d"))
    for key, (default, _value, _held) in TUNING.items():
      if key not in values:
        put_file(self, key, as_stored(key, default))
    self.values = Switches(self, values)
    for key in unreadable:
      put_folder(self, key)

  def cpp2python(self, key, held: bytes):
    """One of lane centering's own settings made from its bytes, as the store makes it: a switch on for exactly 1,
    a number from its text. Raises for text that is no number."""
    return held == b"1" if isinstance(TUNING[key][0], bool) else float(held)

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


def PARKED() -> bool:
  """The caller's own check that the car is parked, for a test that is not about it: it is, exactly."""
  return True


def raw(params, key: str) -> bytes | None:
  """That setting's file as it is: None when there is none."""
  try:
    with open(os.path.join(values_folder(params), key), "rb") as f:
      return f.read()
  except FileNotFoundError:
    return None


def raw_or_none(params, key: str) -> bytes | None:
  """The same, with None for anything that is not a file that can be read."""
  try:
    return raw(params, key)
  except OSError:
    return None


# lane centering's own settings, each with its declared default and another value of its type, as the store writes them
TUNING = {"LaneCenteringOffset": (0.0, 0.29, b"0.29"), "LaneCenteringE2EAuthority": (1.0, 0.3, b"0.3"), "LaneCenteringGain": (0.6, 0.2, b"0.2"),
          "LaneCenteringDeadband": (0.02, 0.1, b"0.1"), "LaneCenteringSingleLine": (False, True, b"1"),
          "LaneCenteringSingleLineEdgeDist": (1.5, 1.7, b"1.7"), "LaneCenteringSingleLineLaneDist": (1.5, 1.3, b"1.3")}


def store_tuning(params, chosen: bool = False) -> None:
  """Lane centering's seven own settings stored as every start leaves them: each one that is missing at its
  declared default, which is what the manager stores for it. `chosen` stores each as the other value above, as
  somebody set it. turn_on() stores lane centering on only beside all seven stored as values that can be used."""
  for key, (default, value, held) in TUNING.items():
    if chosen:
      params.put(key, value, block=True)
      assert raw(params, key) == held
    elif raw_or_none(params, key) is None:
      params.put(key, default, block=True)
