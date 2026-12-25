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

import functools
import json
import math
import operator
import time
from collections.abc import Callable, Iterable
from typing import Any, Protocol

from opendbc.car.structs import car
import openpilot.cereal.messaging as messaging
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.car.helpers import is_car_recognized
from openpilot.selfdrive.controls.lib.rivian_gap import FOLLOW, SPEED, STOP
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import PARAM_KEYS as LANE_CENTERING_KEYS, TUNING_KEYS as LANE_CENTERING_TUNING_KEYS
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import PARKED_FRESH, parked_by_device
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import CENTERING_KEY, CONFIRMED, REJECTED, RETIRED_KEY, UNCONFIRMED, \
                                                                         store_value, turn_off, turn_on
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


_RETIRED_OFF = ("false", "0", "no")  # how a request or a backup spells a switch that is off, in any case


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


def _retired_clear(retired: bool | None) -> bool:
  """Not named at all, or named as off: nothing an earlier build's Blendful switch says stands in the way of lane
  centering there. Named as anything else, lane centering was not what ran, or was not chosen alone."""
  return retired is None or retired is False


def _whole_configuration(items: dict[str, Any]) -> bool:
  """Whether a backup holds each of lane centering's seven own settings as a value that can be used: a switch
  as a plain on or off, a number as a finite one."""
  for key in LANE_CENTERING_TUNING_KEYS:
    value = items.get(key)
    if not isinstance(value, bool) and not (isinstance(value, (int, float)) and math.isfinite(value)):
      return False
  return True


def verified_restore(items: dict[str, Any], retired: bool | None, source: str) -> dict[str, Any]:
  """What a backup being put back may store of lane centering. It is turned on from a backup only as the whole
  configuration that was in effect where the backup was made: its switch on, each of its seven own settings in
  the backup as a value that can be used, and the backup holding nothing of Blendful, or holding it as
  off. A backup that holds the switch on without that puts it back off: with Blendful on beside it, neither ran,
  or both did, and a switch without its own settings is no configuration. Everything else the backup holds is
  put back as it is. A backup that does not name the switch leaves the stored one alone, and one that holds
  only Blendful puts nothing of it back: the store has no such setting."""
  if items.get(CENTERING_KEY) is not True or (_retired_clear(retired) and _whole_configuration(items)):
    return items
  cloudlog.warning(f"{source}.parked_only: the backup holds lane centering on without the whole configuration it ran with, " +
                   "or beside Blendful: put back off")
  return {**items, CENTERING_KEY: False}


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
  by lane_correction.turn_on alone, under the lock a settings screen takes for the same thing, with what an
  earlier build left in the store read as out of the way first, and it is written after everything else in the
  request, so it is not on beside settings of its own that did not land. It is turned off by
  lane_correction.turn_off, and its own settings are stored by lane_correction.store_value. One that did not
  land, or that the store could not write at all, stops the request there, with what was saved before it reported:
  it is never passed over in silence with the request answered as saved. One that was handed to the store and
  could not be read back is neither saved nor not saved. It stops the request too, is appended to `unconfirmed`
  and reported as such, so the caller can tell the page to look again.
  They need the parked evidence a settings screen needs: `device`, the writer's own device state, valid, no older
  than PARKED_FRESH and saying no drive has started (lane_correction.parked_by_device). The stored parked record
  still reads parked at the start of a drive, and `started` says nothing of how old or how valid what it goes by
  is. Without that evidence the request is refused whole, or stopped before that write."""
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
      if key != CENTERING_KEY:
        outcome = store_value(params, key, value, parked)
      elif value is True:
        outcome = turn_on(params, parked)
      elif value is False:
        outcome = turn_off(params, parked)
      else:  # neither on nor off: not something to store in a switch
        outcome = REJECTED
      if outcome == CONFIRMED:
        written.append(key)
        continue
      saved = ", ".join(written) or "nothing"
      if outcome == UNCONFIRMED:
        _not_confirmed(source, key, saved, unconfirmed)
      if not parked():
        cloudlog.warning(f"{source}.parked_only: drive started mid-request, stopped before {key}")
        raise _stopped(key, saved, params, rules, started)
      cloudlog.error(f"{source}.parked_only: {key} was not stored, stopped before it")
      raise RemoteWriteRefused(f"not saved: {key} could not be stored; saved: {saved}; not saved from {key} on")
    try:
      params.put(key, value, block=True)
      written.append(key)
    except Exception as e:
      cloudlog.error(f"{source}.exception {key}: {e}")
