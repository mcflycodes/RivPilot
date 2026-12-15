"""Make the rivpilot tests importable on a build host that has not run scons.

The tests exercise pure-Python decision code (Speed Limit Assist and the longitudinal planner's
cruise source). Two compiled pieces sit in their import chains but are never
used by that code: msgq (the IPC transport behind openpilot.cereal.messaging) and libparams_c (the
C store behind openpilot.common.params). When the compiled versions exist (on the comma, or after a
scons build) they are used unchanged; when they are missing, this module puts stand-ins in place:

- msgq: a module whose names resolve to inert placeholders, so `from msgq import ...` succeeds.
  Opening a real socket through it is not possible; none of the tested code does.
- libparams_c: openpilot.common.params is loaded from its real source, and its Params class is
  swapped for HostParams: a subclass of the real one whose storage is a dict shared per params
  directory and OPENPILOT_PREFIX (as the real store's path is, so OpenpilotPrefix still isolates
  tests) and whose key names, types and defaults are read from the real
  openpilot/common/params_keys.h. Type casting is the real module's code.

Independent of this, every test hands the code under test an in-memory MemoryParams, so a test run on
the comma never reads or writes the device's real settings.
"""
import ctypes
import importlib.util
import os
import re
import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]


class MemoryParams:
  """In-memory stand-in for openpilot.common.params.Params (only what the tested code calls). With
  param_dir, a folder stands in for the params directory: put also writes the value to the file
  get_param_path names, so its modification time models when a producer last wrote the param."""

  def __init__(self, values=None, *_args, param_dir=None, **_kwargs):
    self.v = dict(values or {})
    self.param_dir = param_dir

  def get(self, key, block=False, return_default=False):
    return self.v.get(key)

  def get_bool(self, key, block=False):
    return bool(self.v.get(key))

  def get_param_path(self, key=""):
    if self.param_dir is None:
      raise FileNotFoundError(f"MemoryParams without param_dir has no param files: {key}")
    return os.path.join(self.param_dir, key)

  def put(self, key, dat, block=False):
    """With param_dir, written the way Params and native mapd write: a new temporary file renamed over
    the param, so every put is a new file (inode and modification time)."""
    self.v[key] = dat
    if self.param_dir is not None:
      fd, tmp = tempfile.mkstemp(dir=self.param_dir, prefix=f".{key}.")
      with os.fdopen(fd, "w") as f:
        f.write(str(dat))
      os.replace(tmp, self.get_param_path(key))

  def put_bool(self, key, val, block=False):
    self.v[key] = bool(val)
    if self.param_dir is not None:  # as Params stores a boolean: the bytes "1" or "0"
      fd, tmp = tempfile.mkstemp(dir=self.param_dir, prefix=f".{key}.")
      with os.fdopen(fd, "w") as f:
        f.write("1" if val else "0")
      os.replace(tmp, self.get_param_path(key))

  put_nonblocking = put
  put_bool_nonblocking = put_bool

  def remove(self, key):
    self.v.pop(key, None)

  def check_key(self, key):
    return key


def _add_path(p):
  if str(p) not in sys.path:
    sys.path.insert(0, str(p))


def _msgq_stub():
  mod = types.ModuleType("msgq")
  mod.__doc__ = "rivpilot host stand-in for the compiled msgq IPC module (no sockets)"

  def __getattr__(name):
    if name.startswith("__"):
      raise AttributeError(name)
    # exception classes appear in except clauses, so every placeholder is an Exception subclass
    placeholder = type(name, (Exception,), {"__module__": "msgq"})
    setattr(mod, name, placeholder)
    return placeholder

  mod.__getattr__ = __getattr__
  return mod


KEY_RE = re.compile(r'\{"(\w+)",\s*\{[A-Z_ |]+,\s*(STRING|BOOL|INT|FLOAT|TIME|JSON|BYTES)(?:,\s*(.+?))?\}\},')


def _key_table():
  """{key: (type name, default bytes or None)} from the real params_keys.h."""
  from openpilot.cereal import log
  table = {}
  for name, type_name, default in KEY_RE.findall((ROOT / "openpilot/common/params_keys.h").read_text()):
    if default.startswith('"'):
      value = default.strip('"').encode()
    elif m := re.search(r"LongitudinalPersonality::(\w+)", default):
      value = str(log.LongitudinalPersonality.schema.enumerants[m.group(1).lower()]).encode()
    elif default:
      raise ValueError(f"params_keys.h: cannot read the default of {name}: {default}")
    else:
      value = None
    table[name.encode()] = (type_name, value)
  return table


def _params_with_memory_store():
  spec = importlib.util.spec_from_file_location("openpilot.common.params", ROOT / "openpilot/common/params.py")
  mod = importlib.util.module_from_spec(spec)
  with mock.patch.object(ctypes, "CDLL", return_value=mock.MagicMock(name="libparams_c (stand-in)")):
    spec.loader.exec_module(mod)
  keys = _key_table()
  stores = {}

  class HostParams(mod.Params):
    """The real Params with a dict in place of the C store, one per params path like the real one."""

    def __init__(self, d=""):
      self.d = d
      # the real store resolves its directory from OPENPILOT_PREFIX when it is created
      self.store = stores.setdefault((os.environ.get("OPENPILOT_PREFIX", ""), d), {})

    def check_key(self, key):
      key = mod.ensure_bytes(key)
      if key not in keys:
        raise mod.UnknownKeyName(key)
      return key

    def get_type(self, key):
      return mod.ParamKeyType[keys[self.check_key(key)][0]]

    def _default(self, key):
      return keys[self.check_key(key)][1]

    def get(self, key, block=False, return_default=False):
      k = self.check_key(key)
      t = self.get_type(k)
      default = self._default(k) if return_default else None
      value = self.store.get(k, b"")
      if value == b"":
        return self._cpp2python(t, default, None, key)
      return self._cpp2python(t, value, default, key)

    def get_bool(self, key, block=False):
      return self.store.get(self.check_key(key)) == b"1"

    def put(self, key, dat, block=False):
      k = self.check_key(key)
      self.store[k] = self._put_cast(k, dat)

    def put_bool(self, key, val, block=False):
      self.store[self.check_key(key)] = b"1" if val else b"0"

    def remove(self, key):
      self.store.pop(self.check_key(key), None)

    def clear_all(self, tx_flag=mod.ParamKeyFlag.ALL):
      self.store.clear()

    def get_param_path(self, key=""):
      return f"/rivpilot-host-params/{self.d}/{mod.ensure_bytes(key).decode()}"

    def all_keys(self, flag=mod.ParamKeyFlag.ALL):
      return list(keys)

  mod.Params = HostParams
  return mod


def setup():
  _add_path(ROOT)
  if importlib.util.find_spec("opendbc") is None:
    _add_path(ROOT / "opendbc_repo")

  try:
    import msgq  # noqa: F401
  except ImportError:
    sys.modules["msgq"] = _msgq_stub()

  if "openpilot.common.params" not in sys.modules and not any((ROOT / "openpilot/common").glob("libparams_c.*")):
    import openpilot.common  # noqa: F401  (parent package first)
    sys.modules["openpilot.common.params"] = _params_with_memory_store()


setup()
