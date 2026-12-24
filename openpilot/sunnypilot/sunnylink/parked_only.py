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
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import BLENDFUL_KEY, CONFIRMED, KEYS as LANE_CORRECTION_KEYS, UNCONFIRMED, \
                                                                         WRITER_WAIT, other, read_switches, store_value, turn_off, turn_on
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
  # lane_correction.py: on a Rivian Blendful and lane centering are chosen one at a time, while parked. Other
  # recognized cars keep changing Blendful while driving, as before.
  BLENDFUL_KEY: [_PARKED_ON_RIVIAN],
  # maneuver test modes swap plannerd for a maneuver process the moment they change while driving
  "LongitudinalManeuverMode": [_PARKED],
  "LateralManeuverMode": [_PARKED],
}

# These settings are read back after every write. They need fresh, valid parked device evidence wherever their
# existing rules do not explicitly allow an onroad remote write. Every restore of one needs that evidence.
PARKED_EVIDENCE_KEYS = frozenset((*LANE_CENTERING_TUNING_KEYS, *LANE_CORRECTION_KEYS))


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


def _needs_parked_evidence(key: str, params, rules: ParkedRules | None, settings_write: bool,
                           device: Callable[[], tuple[bool, float] | None] | None) -> bool:
  """Whether this write needs fresh parked evidence, by the setting's existing onroad applicability. A restore always
  does. A remote write keeps Blendful's exemption only in an established current drive: fresh valid started=True,
  an explicit IsOffroad=False, and a recognized current-drive non-Rivian. Before the manager finishes the rising-edge
  transition, retained CarParams can still name the previous drive's car, so every other state needs the evidence."""
  if key not in PARKED_EVIDENCE_KEYS:
    return False
  if not settings_write or rules is None or key not in rules:
    return True
  try:
    state = device() if device is not None else None
    if state is None or not state[0] or not 0.0 <= state[1] <= PARKED_FRESH or params.get("IsOffroad") is not False:
      return True
    return not writable_onroad(rules[key], DeviceRuleInputs(params))
  except Exception:
    return True


def _stopped(key: str, saved: str, params, rules: ParkedRules | None, started: Callable[[], bool | None]) -> RemoteWriteRefused:
  """What a request is told when it stops part way because the car is no longer known to be parked."""
  if key in PARKED_EVIDENCE_KEYS and not _refused_now([key], params, rules, started):
    return RemoteWriteRefused(f"refused: no device state from the last {PARKED_FRESH:g} seconds says the car is still parked; " +
                              f"saved: {saved}; not saved from {key} on")
  return RemoteWriteRefused(f"refused while driving: the drive started during the request; saved: {saved}; not saved from {key} on")


def _is_rivian(inputs: RuleInputs) -> bool:
  """The car the Sunnylink page shows settings for, as the device's own screens tell it. A device that cannot
  read which car it has is taken as on a Rivian; one that has not met a car yet is not."""
  try:
    return bool(inputs.capability("brand") == "rivian")
  except Exception:
    return True


def _not_confirmed(source: str, key: str, saved: str, unconfirmed: list[str] | None) -> None:
  """A write that was handed to the store and could not be read back. It may have landed, so it is reported as
  neither saved nor not saved, and the request stops there."""
  if unconfirmed is not None:
    unconfirmed.append(key)
  cloudlog.error(f"{source}.parked_only: {key} was written and could not be read back, stopped after it")
  raise RemoteWriteRefused(f"not confirmed: {key} was written and could not be read back, so it may or may not be saved; " +
                           f"saved: {saved}; nothing after {key} was written")


def _stored_off(params, key: str) -> bool:
  """Known to be stored off: read from its own file, and a value that cannot be read or is not a plain on or off is
  not off."""
  return read_switches(params, (key,), WRITER_WAIT) == (False,)


def both_lane_corrections(items: dict[str, Any], params, inputs: RuleInputs) -> bool:
  """Whether a request that touches Blendful or lane centering would leave both on, on a Rivian: only one of the
  two runs there, and a remote write does not turn the other off for the driver (lane_correction.py). A value that
  is not a plain off counts as on."""
  if not any(key in items for key in LANE_CORRECTION_KEYS) or not _is_rivian(inputs):
    return False
  return not any(items[key] is False if key in items else _stored_off(params, key) for key in LANE_CORRECTION_KEYS)


def write_guarded(items: dict[str, Any], params, rules: ParkedRules | None, source: str, written: list[str],
                  started: Callable[[], bool | None] = _no_started, one_lane_correction: bool = False,
                  unconfirmed: list[str] | None = None, device: Callable[[], tuple[bool, float] | None] | None = None) -> None:
  """Write already decoded values. Check the whole request first, then for each key check the drive state and write
  straight after, so nothing but that check sits between it and its write: a drive can start between two blocking
  writes. Keys written are appended to `written`. A drive that starts mid-request stops it there.

  With `one_lane_correction`, on a Rivian, a request that would leave Blendful and lane centering both on is refused
  whole, and the one being turned off is written before the one being turned on. The one being turned on is stored
  by lane_correction.turn_on, which reads the other setting and stores this one under the lock a settings screen
  takes for the same thing, so the two cannot each find the other off and both store theirs. Turning either off is
  an ordinary write and is never refused for the other's sake: that is how both on is cleared. For both, whatever
  has to be waited for comes first, and the drive state is checked last of all, straight before the write, by a
  check that waits for nothing. Neither is counted as saved until it has been read back from the
  store as the byte written: a write that did not land stops the request there, with what was saved before it
  reported, so the one to be turned on is never stored beside one whose off did not land. One that was handed to
  the store and could not be read back is neither saved nor not saved. It stops the request too, is appended to
  `unconfirmed` and reported as such, so the caller can tell the page to look again.
  On any other car the request is written as it came, in its own order. A settings write asks for this. A backup
  restore does not: it puts back what the backup holds, and both on then runs neither.

  PARKED_EVIDENCE_KEYS (lane centering's seven own settings and both lane correction switches) are stored the same
  way by every caller and on every car: the drive state checked last of all and straight before the write, and the
  setting counted as saved only once it has been read back from the store as the bytes written. On a Rivian a
  settings write of a switch keeps the one-at-a-time path above; every other protected write uses
  lane_correction.store_value, including a backup that intentionally restores both switches on. One that did not
  land, or that the store could not write at all, stops the request there, with what was saved before it reported:
  it is never passed over in silence with the request answered as saved. One that could not be read back is
  neither saved nor not saved, as above.
  They need the parked evidence a settings screen needs wherever their existing rules do not explicitly allow an
  onroad remote write: `device`, the writer's own device state, valid, no older than PARKED_FRESH and saying no
  drive has started (lane_correction.parked_by_device). Every restore of one needs it; a remote Blendful write keeps
  its onroad exemption only in an established current drive on a recognized non-Rivian. The stored parked record still reads parked at
  the start of a drive, and `started` says nothing of how old or how valid what it goes by is. Applicability is
  evaluated at admission and again last of all before every write, with fresh current-car identity each time.
  Without required evidence the request is refused whole, or stopped before that write."""
  check_remote_write(items, params, rules, source, started)
  protected = [key for key in items if _needs_parked_evidence(key, params, rules, one_lane_correction, device)]
  if protected and not _device_parked(device, started):
    cloudlog.warning(f"{source}.parked_only: refused, no fresh device state says parked: {', '.join(protected)}")
    raise RemoteWriteRefused(f"refused, nothing was saved: {', '.join(protected)} can only change while parked, and no device state " +
                             f"from the last {PARKED_FRESH:g} seconds says the car is parked")
  # asked only of a request that names one of the two: any other is written as it always was, on every car
  inputs = DeviceRuleInputs(params)
  rivian = one_lane_correction and any(key in items for key in LANE_CORRECTION_KEYS) and _is_rivian(inputs)
  if rivian:
    if both_lane_corrections(items, params, inputs):
      cloudlog.warning(f"{source}.parked_only: refused, Blendful and lane centering would both be on")
      raise RemoteWriteRefused("refused, nothing was saved: on a Rivian only one of Blendful and Lane Centering can be on. " +
                               "Turn the other off first")
    turned_on = [key for key in LANE_CORRECTION_KEYS if key in items and items[key] is not False]
    items = {**{k: v for k, v in items.items() if k not in turned_on}, **{k: items[k] for k in turned_on}}
  for key, value in items.items():
    def parked(key=key) -> bool:
      # the stored record and what the writer was told first, the writer's own device state last
      return not _refused_now([key], params, rules, started) and \
             (not _needs_parked_evidence(key, params, rules, one_lane_correction, device) or _device_parked(device, started))

    if not parked():
      cloudlog.warning(f"{source}.parked_only: drive started mid-request, stopped before {key}")
      saved = ", ".join(written) or "nothing"
      raise _stopped(key, saved, params, rules, started)
    if rivian and key in LANE_CORRECTION_KEYS and value is not False:
      if value is not True:  # neither on nor off: not something to store in a switch
        cloudlog.error(f"{source}.exception {key}: not a boolean")
        continue
      # under the lock: the other setting read as off, which may wait, the drive state checked after it and last
      # of all, and this one stored before the lock is given up
      outcome = turn_on(params, key, parked)
      if outcome == CONFIRMED:
        written.append(key)
        continue
      saved = ", ".join(written) or "nothing"
      if outcome == UNCONFIRMED:
        _not_confirmed(source, key, saved, unconfirmed)
      if not parked():
        cloudlog.warning(f"{source}.parked_only: drive started mid-request, stopped before {key}")
        raise _stopped(key, saved, params, rules, started)
      cloudlog.warning(f"{source}.parked_only: {other(key)} is on or being changed, or {key} was not stored, stopped before {key}")
      raise RemoteWriteRefused(f"refused: {other(key)} was turned on during the request, the settings were busy, or {key} " +
                               f"could not be stored; saved: {saved}; not saved from {key} on")
    if (rivian and key in LANE_CORRECTION_KEYS) or key in PARKED_EVIDENCE_KEYS:
      # A Rivian settings write turning a switch off keeps its ordinary write. Every other protected value,
      # switches in a backup included, is written and read back as its own bytes. The store does not say when a
      # write failed, so none is counted as saved until its actual value has been read back.
      outcome = turn_off(params, key, parked) if rivian and key in LANE_CORRECTION_KEYS else store_value(params, key, value, parked)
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
