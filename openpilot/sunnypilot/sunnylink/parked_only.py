"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Device-side enforcement of the settings schema's parked-only rule for remote writes.

The Sunnylink page grays out a setting whose enablement rules include `offroad_only` while the car is driving,
but the device used to write whatever arrived, so a stale page, a queued write or a crafted request could change
a parked-only setting mid-drive. The rules come from the compiled settings schema (settings_ui.json) rather than
a hand-kept list, so a new parked-only setting is covered as soon as the schema is recompiled.

Policy adapted from AdventurePilot PR #27 (Geomglot) and RivPilot PR #103 (see ATTRIBUTION.md).
"""
from __future__ import annotations

import base64
import contextlib
import functools
import gzip
import json
import math
import operator
import re
import time
from collections.abc import Callable, Iterable
from typing import Any, Protocol

from opendbc.car.structs import car
import openpilot.cereal.messaging as messaging
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.car.helpers import is_car_recognized
from openpilot.selfdrive.controls.lib.rivian_gap import FOLLOW, SPEED, STOP
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import PARAM_KEYS as LANE_CENTERING_KEYS, TUNING_KEYS as LANE_CENTERING_TUNING_KEYS, \
                                                                        TUNING_RANGES, tuning_usable
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import PARKED_FRESH, parked_by_device
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import CENTERING_KEY, CHOICE_KEY, CONFIRMED, HOLD_KEY, REJECTED, RETIRED_KEY, \
                                                                         UNCONFIRMED, WRITER_WAIT, Configuration, Outcome, Reading, Turn, \
                                                                         configuration, selection_lock, store_value, turn_off, turn_on
from openpilot.sunnypilot.sunnylink.capabilities import generate_capabilities
from openpilot.sunnypilot.sunnylink.tools.generate_settings_schema import DEFINITION_PATH

OFFROAD_ONLY = "offroad_only"
# A parked-only setting's rule chains: one list per place it appears, each an implicit AND of its section's,
# sub-panel's, parent item's and own enablement rules. Only chains that mention offroad_only are kept.
ParkedRules = dict[str, list[list[Any]]]

_COMPARE = {">": operator.gt, "<": operator.lt, ">=": operator.ge, "<=": operator.le}

# Settings the device's own screens lock while driving, or that must not change mid-drive, but that the Sunnylink
# schema does not mark parked-only (most are not on the Sunnylink page, so the page cannot change). Written in the
# schema's rule language; `current_car` is the brand in CarParams, which is not remotely writable.
_PARKED = [{"type": OFFROAD_ONLY}]
# writable while driving only once this drive's CarParams names a recognized car other than a Rivian; the manager
# clears CarParams at drive start, so a missing or pending CarParams (or an unrecognized car) keeps them parked-only
_PARKED_ON_RIVIAN = [{"type": "any", "conditions": [{"type": OFFROAD_ONLY}, {"type": "current_car", "recognized_except": "rivian"}]}]
RIVPILOT_PARKED_RULES: ParkedRules = {
  # rivian_gap.py: per-profile follow distance and speed, and the stop gap. Only the Rivian planner reads them.
  **{key: [_PARKED] for key in (*FOLLOW.values(), *SPEED.values(), STOP)},
  # rivian_camera.py: camera speed offset from the driving profile. Only the Rivian planner reads it.
  "RivPilotPersonalitySpeedOffset": [_PARKED],
  # rivian_camera.py: camera speed mode and offset. The Rivian screens lock them while driving; the schema leaves
  # them writable on other recognized cars, so they stay writable there.
  **{key: [_PARKED_ON_RIVIAN] for key in ("SpeedLimitMode", "SpeedLimitOffsetType", "SpeedLimitValueOffset")},
  # lane_centering.py: a steering correction controlsd re-reads while driving. The schema marks these parked-only
  # too; listed here so they stay parked-only whatever the page says.
  **{key: [_PARKED] for key in LANE_CENTERING_KEYS},
  # maneuver test modes swap plannerd for a maneuver process the moment they change while driving
  "LongitudinalManeuverMode": [_PARKED],
  "LateralManeuverMode": [_PARKED],
}

# Lane centering's switch and its seven own settings. They are read back after every write, and every write of
# one, a remote write or a backup being put back, needs fresh, valid parked device evidence, on every car.
PARKED_EVIDENCE_KEYS = frozenset(LANE_CENTERING_KEYS)
# What only lane_correction itself stores: the record that the switch was turned on while parked, and the hold.
# No request and no backup stores either. A backup's record is read, as what the backup says of the choice
DEVICE_KEPT_KEYS = frozenset((CHOICE_KEY, HOLD_KEY))


class RemoteWriteRefused(Exception):
  pass


class RuleInputs(Protocol):
  def param(self, key: str) -> Any: ...
  def capability(self, field: str) -> Any: ...
  def current_brand(self) -> str: ...


class DeviceRuleInputs:
  """The values the Sunnylink page evaluates rules against: params and the capabilities getParamsMetadata sends."""
  def __init__(self, params):
    self.params = params

  def param(self, key: str) -> Any:
    return self.params.get(key, return_default=True)

  @functools.cached_property
  def _capabilities(self) -> dict:
    return generate_capabilities(self.params)

  def capability(self, field: str) -> Any:
    return self._capabilities[field]

  @functools.cached_property
  def _current_brand(self) -> str:
    cp_bytes = self.params.get("CarParams")  # this drive's, cleared at drive start; not CarParamsPersistent
    if not cp_bytes:
      raise LookupError("no CarParams for this drive yet")
    with car.CarParams.from_bytes(cp_bytes) as CP:
      return str(CP.brand)

  def current_brand(self) -> str:
    return self._current_brand


def _mentions(node: Any, rule_type: str) -> bool:
  if isinstance(node, dict):
    return node.get("type") == rule_type or any(_mentions(v, rule_type) for v in node.values())
  if isinstance(node, list):
    return any(_mentions(v, rule_type) for v in node)
  return False


def _rules(node: dict) -> list:
  rules = node.get("enablement") or []
  return rules if isinstance(rules, list) else [rules]


def parked_rules(schema: dict) -> ParkedRules:
  """Every setting whose enablement, or an enclosing section's or sub-panel's, mentions offroad_only anywhere."""
  result: ParkedRules = {}

  def item(node: Any, chain: list) -> None:
    if not isinstance(node, dict):
      return
    own = chain + _rules(node)
    key = node.get("key")
    if isinstance(key, str):
      if _mentions(own, OFFROAD_ONLY):
        result.setdefault(key, []).append(own)
      # a per-option rule depends on the value written, which is not checked here: parked-only for any value
      if any(isinstance(o, dict) and _mentions(_rules(o), OFFROAD_ONLY) for o in node.get("options") or []):
        result.setdefault(key, []).append([{"type": OFFROAD_ONLY}])
    for sub in node.get("sub_items") or []:
      item(sub, own)

  def container(node: Any, chain: list) -> None:
    """A panel, section, sub-panel or vehicle brand: its rules apply to everything inside it."""
    if not isinstance(node, dict):
      return
    own = chain + _rules(node)
    for child in node.get("items") or []:
      item(child, own)
    for child in (node.get("sections") or []) + (node.get("sub_panels") or []):
      container(child, own)

  for panel in schema.get("panels") or []:
    container(panel, [])
  for brand in (schema.get("vehicle_settings") or {}).values():
    container({"items": brand} if isinstance(brand, list) else brand, [])
  return result


def _onroad_value(rule: Any, inputs: RuleInputs) -> bool | None:
  """Whether a rule passes while the car is driving: True, False, or None when the device cannot tell."""
  if not isinstance(rule, dict):
    return None
  kind = rule.get("type")
  if kind == OFFROAD_ONLY:
    return False
  if kind in ("param", "capability"):
    try:
      value = inputs.param(rule["key"]) if kind == "param" else inputs.capability(rule["field"])
      return bool(value == rule["equals"])
    except Exception:
      return None
  if kind == "current_car":
    try:
      brand = inputs.current_brand()
      return is_car_recognized(brand) and brand != rule["recognized_except"]
    except Exception:
      return None
  if kind == "param_compare":
    try:
      return bool(_COMPARE[rule["op"]](float(inputs.param(rule["key"])), float(rule["value"])))
    except Exception:
      return None
  if kind == "not":
    value = _onroad_value(rule.get("condition"), inputs)
    return None if value is None else not value
  if kind in ("all", "any"):
    conditions = rule.get("conditions")
    if not isinstance(conditions, list) or not conditions:
      return None
    return _combine(kind, [_onroad_value(c, inputs) for c in conditions])
  # not_engaged (engagement is not known here) and any rule type this file does not know
  return None


def _combine(kind: str, values: list[bool | None]) -> bool | None:
  decisive = kind == "any"  # True decides an `any`, False decides an `all`
  if decisive in values:
    return decisive
  return None if None in values else not decisive


def writable_onroad(chains: list[list[Any]], inputs: RuleInputs) -> bool:
  """A parked-only setting may change while driving only where every chain certainly passes without offroad_only,
  e.g. a torque override value while live torque override is on."""
  return all(_combine("all", [_onroad_value(r, inputs) for r in chain]) is True for chain in chains)


def refused_keys(keys: Iterable[str], onroad: bool, rules: ParkedRules | None, inputs: RuleInputs) -> list[str]:
  if not onroad:
    return []
  if rules is None:  # schema unreadable: no way to tell which settings are parked-only
    return list(keys)
  return [k for k in keys if k in rules and not writable_onroad(rules[k], inputs)]


def device_onroad(params, started: bool | None = None) -> bool:
  """Onroad if deviceState says started (when the caller sees it) or IsOffroad is not true. The manager flips IsOffroad
  only after it sees deviceState change, so started closes that lag. Missing or unreadable IsOffroad counts as driving."""
  if started:
    return True
  try:
    return not params.get_bool("IsOffroad")
  except Exception:
    cloudlog.exception("sunnylink.parked_only: IsOffroad unreadable, treating the device as onroad")
    return True


def with_rivpilot_rules(rules: ParkedRules) -> ParkedRules:
  merged = {key: list(chains) for key, chains in rules.items()}
  for key, chains in RIVPILOT_PARKED_RULES.items():
    merged.setdefault(key, []).extend(chains)
  return merged


@functools.cache
def schema_rules(path: str = DEFINITION_PATH) -> ParkedRules | None:
  try:
    with open(path) as f:
      schema = json.load(f)
    rules = parked_rules(schema) if isinstance(schema, dict) and schema.get("panels") else {}
    if not rules:  # every real schema has parked-only settings: an empty result means a truncated or wrong file
      raise ValueError("settings schema has no panels or no parked-only settings")
    return with_rivpilot_rules(rules)
  except Exception:
    cloudlog.exception("sunnylink.parked_only: settings schema unreadable, refusing every remote write while onroad")
    return None


def _no_started() -> bool | None:
  return None


def _refused_now(keys: list[str], params, rules: ParkedRules | None, started: Callable[[], bool | None]) -> list[str]:
  return refused_keys(keys, device_onroad(params, started()), rules, DeviceRuleInputs(params))


def check_remote_write(keys: Iterable[str], params, rules: ParkedRules | None, source: str,
                       started: Callable[[], bool | None] = _no_started) -> None:
  """Raise RemoteWriteRefused if any key may not be written now. Call before writing anything."""
  keys = list(keys)
  if keys and (refused := _refused_now(keys, params, rules, started)):
    cloudlog.warning(f"{source}.parked_only: refused while onroad: {', '.join(refused)}")
    raise RemoteWriteRefused(f"refused while driving, nothing was saved: {', '.join(refused)} can only change while parked")


def device_seen(sm) -> tuple[bool, float] | None:
  """From a subscriber's own deviceState: whether a drive had started in the last one it received, and the
  monotonic time that arrived. None when none was received yet or the last one is marked invalid."""
  if not sm.seen["deviceState"] or not sm.valid["deviceState"]:
    return None
  return bool(sm["deviceState"].started), float(sm.recv_time["deviceState"])


class DeviceStateSeen:
  """The device state as a writer's own subscriber receives it, for a writer that has no loop of its own that
  follows it (a backup being put back). Called, it takes in what has arrived, without waiting, and gives what
  lane_correction.parked_by_device() judges: whether a drive had started and how many seconds ago that arrived."""
  def __init__(self, sm=None):
    self.sm = sm if sm is not None else messaging.SubMaster(["deviceState"])

  def __call__(self) -> tuple[bool, float] | None:
    self.sm.update(0)
    seen = device_seen(self.sm)
    return None if seen is None else (seen[0], time.monotonic() - seen[1])

  def wait(self, seconds: float) -> None:
    """Until a valid device state has arrived, or that long. A new subscriber has none until the next is sent."""
    end = time.monotonic() + seconds
    while self() is None and time.monotonic() < end:
      self.sm.update(100)


def _device_parked(device: Callable[[], tuple[bool, float] | None] | None,
                   started: Callable[[], bool | None] = _no_started) -> bool:
  """For PARKED_EVIDENCE_KEYS: the writer's own device state is valid, no older than PARKED_FRESH and says no drive
  has started. Sunnylink publishes raw started separately from its last valid sample, so a newer raw started=True
  vetoes an older fresh parked sample rather than letting that sample authorize a write during the transition."""
  try:
    return started() is not True and device is not None and parked_by_device(device())
  except Exception:
    return False


def _needs_parked_evidence(key: str) -> bool:
  """Whether this write needs fresh parked evidence: every write of one of lane centering's settings does."""
  return key in PARKED_EVIDENCE_KEYS


def _stopped(key: str, saved: str, params, rules: ParkedRules | None, started: Callable[[], bool | None]) -> RemoteWriteRefused:
  """What a request is told when it stops part way because the car is no longer known to be parked."""
  if key in PARKED_EVIDENCE_KEYS and not _refused_now([key], params, rules, started):
    return RemoteWriteRefused(f"refused: no device state from the last {PARKED_FRESH:g} seconds says the car is still parked; " +
                              f"saved: {saved}; not saved from {key} on")
  return RemoteWriteRefused(f"refused while driving: the drive started during the request; saved: {saved}; not saved from {key} on")


def _not_confirmed(source: str, key: str, saved: str, unconfirmed: list[str] | None) -> None:
  """A write that was handed to the store and could not be read back. It may have landed, so it is reported as
  neither saved nor not saved, and the request stops there."""
  if unconfirmed is not None:
    unconfirmed.append(key)
  cloudlog.error(f"{source}.parked_only: {key} was written and could not be read back, stopped after it")
  raise RemoteWriteRefused(f"not confirmed: {key} was written and could not be read back, so it may or may not be saved; " +
                           f"saved: {saved}; nothing after {key} was written")


_SWITCH_ON = ("true", "1", "yes")  # how a request or a backup spells a switch that is on, in any case
_RETIRED_OFF = _SWITCH_OFF = ("false", "0", "no")  # and one that is off
_NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?", re.ASCII)  # a plain decimal number, and nothing around it


def sent_bytes(encoded: Any, compressed: bool = False) -> bytes:
  """The bytes a request or a backup holds for one setting: text that is base64 from end to end, decoded, and
  unpacked where the request says it is packed. Raises for anything else: a value that is not text (a number or
  a true where the encoded text belongs), or text with anything in it that is not base64."""
  if not isinstance(encoded, str):
    raise ValueError("not base64 text")
  raw = base64.b64decode(encoded, validate=True)
  return gzip.decompress(raw) if compressed else raw


def switch_sent(raw: bytes) -> bool:
  """A switch as a request or a backup spells it: exactly one of the spellings of on or of off, in any case, with
  nothing before or after it. Raises for anything else. Nothing is read as off for want of being on."""
  text = raw.decode("ascii").lower()
  if text in _SWITCH_ON:
    return True
  if text in _SWITCH_OFF:
    return False
  raise ValueError("neither a spelling of on nor of off")


def lane_centering_sent(key: str, raw: bytes) -> bool | float:
  """The value a request or a backup holds for lane centering's switch or one of its seven own settings, judged
  as the bytes that were sent, before anything is made of them: a switch exactly spelled on or off (switch_sent),
  a number written as a plain decimal number that is finite and within that setting's own range
  (lane_centering.tuning_usable). Raises for anything else: other text, an empty value, a number out of range.
  The general decoding takes every text that is no spelling of on for off, and any number at all."""
  if key not in LANE_CENTERING_KEYS:
    raise KeyError(key)
  if key not in TUNING_RANGES:
    return switch_sent(raw)
  text = raw.decode("ascii")
  if not _NUMBER.fullmatch(text):
    raise ValueError("not a plain number")
  value = float(text)
  if not tuning_usable(key, value):
    raise ValueError("not a finite number within the setting's range")
  return value


def named_twice(keys: Iterable[Any]) -> list[str]:
  """The names a request or a backup holds more than once, whatever their case: the store has one setting for
  them, and which of two values was meant cannot be told. A name that is not text counts as well."""
  seen: set[str] = set()
  twice: list[str] = []
  for key in keys:
    lower = key.lower() if isinstance(key, str) else repr(key)
    if lower in seen:
      twice.append(str(key))
    seen.add(lower)
  return twice


def retired_value(raw: Any) -> bool | None:
  """What a request or a backup says of the Blendful switch of an earlier build: None when it does not name it,
  False when it names it as off, True for anything else. `raw` is the value as sent, decoded from base64 where it
  could be: a switch is sent as text, "False" or "0" for off. The builds that had the setting took every text but
  a spelling of on for off. Here only a spelling of off is off, so nothing that cannot be read counts as off."""
  if raw is None:
    return None
  if isinstance(raw, bool):
    return raw
  try:
    text = bytes(raw).decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
    return not (isinstance(text, str) and text.lower() in _RETIRED_OFF)
  except Exception:
    return True


def retired_sent(encoded: Any, compressed: bool = False) -> bool:
  """What a request or a backup that names the Blendful switch of an earlier build says of it, from the value as
  sent: off only for base64 text of a spelling of off. Anything else is on: a value that is not base64 text
  included, so nothing that cannot be read counts as off."""
  try:
    return retired_value(sent_bytes(encoded, compressed)) is not False
  except Exception:
    return True


def _retired_clear(retired: bool | None) -> bool:
  """Not named at all, or named as off: nothing an earlier build's Blendful switch says stands in the way of lane
  centering there. Named as anything else, lane centering was not what ran, or was not chosen alone."""
  return retired is None or retired is False


def hold_sent(encoded: Any) -> bool:
  """What a backup that names the hold says of it, from the value as sent: not held only for base64 text of a
  spelling of off. Anything else holds: every spelling of on, and a value that cannot be read, so nothing that
  cannot be read counts as not held. The device that made the backup had lane centering held off, or could not
  tell that it ran as a parked choice (backed_up)."""
  try:
    return switch_sent(sent_bytes(encoded)) is not False
  except Exception:
    return True


_SENT_ON, _SENT_OFF = (base64.b64encode(text).decode("ascii") for text in (b"True", b"False"))  # a switch, as a backup holds it


def _as_sent(value: Any) -> str:
  """One stored value as a backup holds it: the text the store's value makes (utils._to_bytes), as base64."""
  return base64.b64encode(str(value).encode("utf-8")).decode("ascii")


def _chosen_whole(held: Configuration | None) -> dict[str, Any] | None:
  """Lane centering's seven own settings as one reading of the store held them, where that reading says lane
  centering runs as the whole configuration that was chosen while parked: the switch on beside its record,
  nothing holding it off, what an earlier build left not there or off, and each of the seven read, at that same
  moment, as a value of its own type within its own range. None for anything else."""
  try:
    if not isinstance(held, Configuration) or not isinstance(held.read, Reading) or held.chosen is not True or not isinstance(held.own, dict):
      return None
    own = {key: held.own[key] for key in LANE_CENTERING_TUNING_KEYS}
    return own if _whole_configuration(own) else None
  except Exception:
    return None


def _as_read_together(held: Configuration | None) -> dict[str, Any]:
  """Those of lane centering's seven own settings that one reading of the store held as a value of the
  setting's own type, by name: a switch as a plain on or off, a number as a finite one, whatever its range.
  Nothing where there is no such reading."""
  try:
    if not isinstance(held, Configuration) or not isinstance(held.read, Reading):
      return {}
    each = held.each if isinstance(held.each, dict) else held.own if isinstance(held.own, dict) else {}
    return {key: each[key] for key in LANE_CENTERING_TUNING_KEYS if key in each and
            (type(each[key]) is bool if key not in TUNING_RANGES else type(each[key]) is float and math.isfinite(each[key]))}
  except Exception:
    return {}


def backed_up(config: dict[str, str], held: Configuration | None) -> dict[str, str]:
  """What a backup being made holds of lane centering, given everything else it holds (`config`, each value as
  base64 text, as it was collected setting by setting) and one reading of the whole of lane centering's
  configuration (lane_correction.configuration, or None where the store stayed busy).

  A backup holds lane centering as on, with the record beside it, only where this device runs it as the whole
  configuration that was chosen while parked, at that moment: the switch on beside its record, nothing holding it
  off, what an earlier build left not there or off, and all seven of its own settings usable. Then all nine are
  put in from that one reading: the switch and the record as on, and each of the seven as that reading held it,
  in place of whatever was collected for it. Collected one at a time, a setting read before another writer
  changed it and a switch read after that writer turned it on would go into the backup together, as a choice
  nobody made, and be put back as one.

  Anywhere else the backup holds no record, whatever the store holds under that name, and a switch that is in
  the backup is in it as off. Its seven own settings are in it from that one reading there as well, each one
  the reading held as a value of its own type, and none as it was collected: collected one at a time, they
  could come from before and after another writer's change, off or on. One the reading did not hold that way is
  not in the backup, and none of them is where there was no reading at all. Where the switch does not plainly
  read as off, or lane centering is held off, or
  the store could not be read, the backup also holds the hold, as on, and the switch as off even where no value
  was collected for it: a switch stored on without its record, one beside a leftover that is on or cannot be
  read, one that cannot be read itself, one held off by the store or by this start, and one that is on beside
  settings of its own that are not all there and usable. So no backup made on a device in such a state turns
  lane centering on where it is put back, on this build or on one that knows nothing of the record. `config` is
  not changed."""
  made = {key: value for key, value in config.items() if key not in DEVICE_KEPT_KEYS}
  own = _chosen_whole(held)
  if own is not None:
    return {**made, **{key: _as_sent(value) for key, value in own.items()}, CENTERING_KEY: _SENT_ON, CHOICE_KEY: _SENT_ON}
  made = {**{key: value for key, value in made.items() if key not in LANE_CENTERING_TUNING_KEYS},
          **{key: _as_sent(value) for key, value in _as_read_together(held).items()}}
  read = held.read if isinstance(held, Configuration) and isinstance(held.read, Reading) else None  # anything else is not known
  if read is None or read.held is not False or read.switch is not False:
    return {**made, CENTERING_KEY: _SENT_OFF, HOLD_KEY: _SENT_ON}
  if CENTERING_KEY in made:
    made[CENTERING_KEY] = _SENT_OFF
  return made


def _whole_configuration(items: dict[str, Any]) -> bool:
  """Whether a backup holds each of lane centering's seven own settings as a value that can be used: a switch
  as a plain on or off, a number as a finite one within the setting's own range (lane_centering.tuning_usable)."""
  return all(tuning_usable(key, items.get(key)) for key in LANE_CENTERING_TUNING_KEYS)


def verified_restore(items: dict[str, Any], retired: bool | None, source: str, chosen: bool = False,
                     malformed: Iterable[str] = (), held: bool = False) -> dict[str, Any]:
  """What a backup being put back may store of lane centering. It is turned on from a backup only as the whole
  configuration that was chosen where the backup was made: its switch on, the record that it was turned on while
  parked in the backup as on (`chosen`), each of its seven own settings in the backup as a value of its own type
  within its own range, none of the eight in the backup as something that is no such value (`malformed`, the
  names of those that were), the backup holding nothing of Blendful, or holding it as off, and the backup not
  holding the hold as anything but off (`held`, hold_sent). A backup that holds the switch on without that puts
  it back off. Without the record, the switch and its settings may be what an earlier build stored by default.
  With Blendful on beside it, neither ran, or both did. A switch without its own settings is no configuration.
  And a backup that holds the hold was made where lane centering was held off, or could not be told to run as a
  parked choice: it did not run there. A switch the backup names as something that is neither on nor off is put
  back off as well: it is not left as it was, and never taken for on.

  `items` holds what was made of the backup, and never a value that was malformed. Everything else the backup
  holds is put back as it is. A backup that does not name the switch leaves the stored one alone, and one that
  holds only Blendful puts nothing of it back: the store has no such setting."""
  malformed = list(malformed)
  if CENTERING_KEY in malformed:
    cloudlog.warning(f"{source}.parked_only: the backup's lane centering switch is neither on nor off: put back off")
    return {**items, CENTERING_KEY: False}
  if items.get(CENTERING_KEY) is not True:
    return items
  if chosen is True and held is False and not malformed and _retired_clear(retired) and _whole_configuration(items):
    return items
  cloudlog.warning(f"{source}.parked_only: the backup holds lane centering on without the record of a parked choice, without the " +
                   "whole configuration it ran with, beside Blendful, or held off: put back off")
  return {**items, CENTERING_KEY: False}


def _off_before_its_settings(params, parked: Callable[[], bool], turn: Turn) -> Outcome:
  """Lane centering stored off, in the turn of a request that turns it on with settings of its own, before the
  first of those is stored. CONFIRMED without a write where its switch already reads as off: there is nothing on
  for those settings to change under. Otherwise what lane_correction.turn_off makes of it."""
  try:
    held = configuration(params, WRITER_WAIT)
  except Exception:
    held = None
  if held is not None and held.read.switch is False:
    return CONFIRMED
  return turn_off(params, parked, within=turn)


def write_guarded(items: dict[str, Any], params, rules: ParkedRules | None, source: str, written: list[str],
                  started: Callable[[], bool | None] = _no_started, unconfirmed: list[str] | None = None,
                  device: Callable[[], tuple[bool, float] | None] | None = None, retired: bool | None = None) -> None:
  """Write already decoded values. Check the whole request first, then for each key check the drive state and write
  straight after, so nothing but that check sits between it and its write: a drive can start between two blocking
  writes. Keys written are appended to `written`. A drive that starts mid-request stops it there.

  `retired` is what the same request holds for the Blendful switch of an earlier build (retired_value), which is
  never among `items`: this build has no such setting, and nothing is stored for it. A request that names it as
  anything but off and turns lane centering on is refused whole. It asks for both, and both is what never ran.

  PARKED_EVIDENCE_KEYS (lane centering's switch and its seven own settings) are stored the same way by every
  caller and on every car: the drive state checked last of all and straight before the write, and the setting
  counted as saved only once it has been read back from the store as the bytes written. The switch is turned on
  by lane_correction.turn_on alone, in the turn a settings screen takes for the same thing, with what an
  earlier build left in the store read as out of the way first, and it is written after everything else in the
  request, so it is not on beside settings of its own that did not land.

  All a request holds of them is stored in one turn (lane_correction.Turn), from the first of them to the last,
  so no other writer stores one of them, or turns lane centering on, in between. Where the request turns lane
  centering on and holds settings of its own, it comes on with exactly those: lane centering is stored off
  before the first of them, where it does not already read as off, so that a request that stops part way, or a
  device that loses power, leaves it off and not on beside some of them, and turn_on is told the values, turns
  it on only where each is stored as that value, and keeps it on only where all seven still read as they did
  (`intended`). Where the request turns it off, that is the first thing the request stores at all, wherever
  the request names it: before its own settings, for the same reason, before every other setting the request
  holds, whatever that is, and before any turn is waited for, in a turn only where one is free that instant.
  Where another writer has the turn, a backup being put back
  that is about to turn lane centering on, say, off is stored all the same and that writer is told
  (lane_correction.turn_off). Waiting for its turn first, or storing anything else first, would leave that
  writer the time to turn lane centering
  on, and a drive the time to start, before an off that was asked for while parked was even tried. Only what
  the request holds beside off, settings of lane centering's own, then waits for a turn. A request that holds
  settings of its own and not the switch stores them one after the other
  beside a switch it leaves alone. Where no turn can be had, another writer keeping it for longer than a
  writer waits, nothing of them is stored but off, which waits for no turn. turn_on is handed this function's own
  parked check, which it asks straight before each of its two writes, and it stores the record of the parked
  choice with the switch. That record and the hold (DEVICE_KEPT_KEYS) are never stored from `items`. It is turned
  off by lane_correction.turn_off, and its own settings are stored by lane_correction.store_value, which writes
  one only where that can make nothing read as a choice at a later start that is none now. The switch is turned
  on only beside all seven of them stored as values that can be used, which turn_on reads at one moment with the
  rest. One that did not land, or that the store could not write at all, stops the request there, with what was
  saved before it reported: it is never passed over in silence with the request answered as saved. One that was
  handed to the store and could not be read back is neither saved nor not saved. It stops the request too, is
  appended to `unconfirmed` and reported as such, so the caller can tell the page to look again.
  They need the parked evidence a settings screen needs: `device`, the writer's own device state, valid, no older
  than PARKED_FRESH and saying no drive has started (lane_correction.parked_by_device). The stored parked record
  still reads parked at the start of a drive, and `started` says nothing of how old or how valid what it goes by
  is. Without that evidence the request is refused whole, or stopped before that write."""
  if kept := [key for key in items if key in DEVICE_KEPT_KEYS]:
    # never stored for a request or a backup: only turn_on stores the record, and only a start the hold
    cloudlog.warning(f"{source}.parked_only: nothing is saved for {', '.join(kept)}, which only the device itself stores")
    items = {key: value for key, value in items.items() if key not in DEVICE_KEPT_KEYS}
  check_remote_write(items, params, rules, source, started)
  protected = [key for key in items if _needs_parked_evidence(key)]
  if protected and not _device_parked(device, started):
    cloudlog.warning(f"{source}.parked_only: refused, no fresh device state says parked: {', '.join(protected)}")
    raise RemoteWriteRefused(f"refused, nothing was saved: {', '.join(protected)} can only change while parked, and no device state " +
                             f"from the last {PARKED_FRESH:g} seconds says the car is parked")
  if CENTERING_KEY in items and items[CENTERING_KEY] is not False:
    if not _retired_clear(retired):
      cloudlog.warning(f"{source}.parked_only: refused, the request turns lane centering on and names {RETIRED_KEY} as on")
      raise RemoteWriteRefused(f"refused, nothing was saved: the request also turns on {RETIRED_KEY}, which is no longer part of " +
                               "RivPilot. Turn Lane Centering on by itself, while parked")
    items = {**{k: v for k, v in items.items() if k != CENTERING_KEY}, CENTERING_KEY: items[CENTERING_KEY]}
  own = [key for key in items if key in PARKED_EVIDENCE_KEYS and key != CENTERING_KEY]
  if items.get(CENTERING_KEY) is False:
    # Off before everything else the request holds, of lane centering or not. Every write before it is time in
    # which a drive can start, or another writer can turn lane centering on, with the off that was asked for while
    # parked not yet tried. And a request that stops part way leaves it off, not on beside some of its settings
    items = {CENTERING_KEY: False, **{name: held for name, held in items.items() if name != CENTERING_KEY}}
  lane = [key for key in items if key in PARKED_EVIDENCE_KEYS]
  turning_on = bool(own) and items.get(CENTERING_KEY) is True
  intended = {key: items[key] for key in own} if turning_on else None  # what it comes on with, or not at all
  with contextlib.ExitStack() as turns:
    turn: Turn | None = None  # the one turn everything the request holds of lane centering is stored in
    waited = False  # whether a turn was waited for: once for a request, by the first thing it holds that needs one

    def a_turn(timeout: float | None) -> Turn | None:
      """A writers' turn, waited for no longer than `timeout` (LOCK_TIMEOUT where None, and not at all for 0)."""
      try:
        return turns.enter_context(selection_lock(params, timeout))
      except Exception:
        return None  # another writer has it, for longer than that

    for key, value in items.items():
      def parked(key=key) -> bool:
        # the stored record and what the writer was told first, the writer's own device state last
        return not _refused_now([key], params, rules, started) and (not _needs_parked_evidence(key) or _device_parked(device, started))

      if not parked():
        cloudlog.warning(f"{source}.parked_only: drive started mid-request, stopped before {key}")
        saved = ", ".join(written) or "nothing"
        raise _stopped(key, saved, params, rules, started)
      if key in PARKED_EVIDENCE_KEYS:
        # The store does not say when a write failed, so none is counted as saved until its actual value has been
        # read back. The switch goes on through turn_on and off through turn_off: nothing else stores it
        stored_off = CONFIRMED
        off = key == CENTERING_KEY and value is False
        if off and turn is None:
          # Off waits for nothing, a turn included: it is stored in one only where one is free this instant.
          # Where another writer has it, turn_off stores off all the same and tells that writer
          turn = a_turn(0.0)
        elif turn is None and not waited:
          waited = True
          turn = a_turn(None)
          if turn is not None and turning_on and key == lane[0]:
            stored_off = _off_before_its_settings(params, parked, turn)
        if stored_off != CONFIRMED:
          outcome, failed = stored_off, CENTERING_KEY
        elif off:
          outcome, failed = turn_off(params, parked, within=turn), key
        elif turn is None:
          outcome, failed = REJECTED, key
        elif key != CENTERING_KEY:
          outcome, failed = store_value(params, key, value, parked, within=turn), key
        elif value is True:
          outcome, failed = turn_on(params, parked, intended, within=turn), key
        else:  # neither on nor off: not something to store in a switch
          outcome, failed = REJECTED, key
        if key == lane[-1]:
          turns.close()  # the turn ends with the last of them, whatever became of it
          turn = None
        if outcome == CONFIRMED:
          written.append(key)
          continue
        saved = ", ".join(written) or "nothing"
        if outcome == UNCONFIRMED:
          _not_confirmed(source, failed, saved, unconfirmed)
        if not parked():
          cloudlog.warning(f"{source}.parked_only: drive started mid-request, stopped before {key}")
          raise _stopped(key, saved, params, rules, started)
        cloudlog.error(f"{source}.parked_only: {failed} was not stored, stopped before " + ("it" if failed == key else key))
        raise RemoteWriteRefused(f"not saved: {failed} could not be stored; saved: {saved}; not saved from {key} on")
      try:
        params.put(key, value, block=True)
        written.append(key)
      except Exception as e:
        cloudlog.error(f"{source}.exception {key}: {e}")
