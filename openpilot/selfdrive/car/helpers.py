import capnp
from dataclasses import fields
from functools import cache
from typing import Any

from openpilot.cereal import custom
from openpilot.common.swaglog import cloudlog
from opendbc.car import structs

_FIELDS = '__dataclass_fields__'  # copy of dataclasses._FIELDS


def is_dataclass(obj):
  """Similar to dataclasses.is_dataclass without instance type check checking"""
  return hasattr(obj, _FIELDS)


def _asdictref_inner(obj) -> dict[str, Any] | Any:
  if is_dataclass(obj):
    ret = {}
    for field in getattr(obj, _FIELDS):  # similar to dataclasses.fields()
      ret[field] = _asdictref_inner(getattr(obj, field))
    return ret
  elif isinstance(obj, (tuple, list)):
    return type(obj)(_asdictref_inner(v) for v in obj)
  else:
    return obj


def asdictref(obj) -> dict[str, Any]:
  """
  Similar to dataclasses.asdict without recursive type checking and copy.deepcopy
  Note that the resulting dict will contain references to the original struct as a result
  """
  if not is_dataclass(obj):
    raise TypeError("asdictref() should be called on dataclass instances")

  return _asdictref_inner(obj)


def convert_to_capnp(struct: structs.CarParamsSP | structs.CarStateSP) -> capnp.lib.capnp._DynamicStructBuilder:
  struct_dict = asdictref(struct)

  if isinstance(struct, structs.CarParamsSP):
    struct_capnp = custom.CarParamsSP.new_message(**struct_dict)
  elif isinstance(struct, structs.CarStateSP):
    struct_capnp = custom.CarStateSP.new_message(**struct_dict)
  else:
    raise ValueError(f"Unsupported struct type: {type(struct)}")

  return struct_capnp


@cache
def _init_fields(cls) -> frozenset[str]:
  return frozenset(f.name for f in fields(cls) if f.init)


@cache
def _warn_unknown_field(cls, name: str) -> None:
  try:
    cloudlog.warning(f"card: dropping unknown field {cls.__qualname__}.{name}")
  except Exception:
    pass  # A logging failure must not interrupt the control loop.


def _control_fields(cls, data: dict) -> dict:
  # Cereal can carry fields for other consumers (e.g. laneShaping) ahead of opendbc.
  # Filter at each level and warn only once per field in the control loop.
  known = _init_fields(cls)
  values = {}
  for name, value in data.items():
    if name.endswith('DEPRECATED'):
      continue
    if name not in known:
      _warn_unknown_field(cls, name)
    elif not isinstance(value, dict):
      values[name] = value
  return values


def convert_carControlSP(struct: capnp.lib.capnp._DynamicStructReader) -> structs.CarControlSP:
  def nested(cls, values):
    return cls(**_control_fields(cls, values))

  data = struct.to_dict()
  values = _control_fields(structs.CarControlSP, data)
  values['params'] = [nested(structs.CarControlSP.Param, p) for p in values.get('params', [])]
  return structs.CarControlSP(
    **values,
    mads=nested(structs.ModularAssistiveDrivingSystem, data.get('mads', {})),
    leadOne=nested(structs.LeadData, data.get('leadOne', {})),
    leadTwo=nested(structs.LeadData, data.get('leadTwo', {})),
    intelligentCruiseButtonManagement=nested(structs.IntelligentCruiseButtonManagement, data.get('intelligentCruiseButtonManagement', {})),
    laneCentering=nested(structs.CarControlSP.LaneCentering, data.get('laneCentering', {})),
  )
