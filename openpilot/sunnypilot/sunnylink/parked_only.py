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
from collections.abc import Iterable
from typing import Any, Protocol

from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.sunnylink.capabilities import generate_capabilities
from openpilot.sunnypilot.sunnylink.tools.generate_settings_schema import DEFINITION_PATH

OFFROAD_ONLY = "offroad_only"
# A parked-only setting's rule chains: one list per place it appears, each an implicit AND of its section's,
# sub-panel's, parent item's and own enablement rules. Only chains that mention offroad_only are kept.
ParkedRules = dict[str, list[list[Any]]]

_COMPARE = {">": operator.gt, "<": operator.lt, ">=": operator.ge, "<=": operator.le}


class RemoteWriteRefused(Exception):
  pass


class RuleInputs(Protocol):
  def param(self, key: str) -> Any: ...
  def capability(self, field: str) -> Any: ...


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


def device_onroad(params) -> bool:
  """The manager keeps IsOffroad current. Missing or unreadable counts as driving."""
  try:
    return not params.get_bool("IsOffroad")
  except Exception:
    cloudlog.exception("sunnylink.parked_only: IsOffroad unreadable, treating the device as onroad")
    return True


@functools.cache
def schema_rules(path: str = DEFINITION_PATH) -> ParkedRules | None:
  try:
    with open(path) as f:
      return parked_rules(json.load(f))
  except Exception:
    cloudlog.exception("sunnylink.parked_only: settings schema unreadable, refusing every remote write while onroad")
    return None


def check_remote_write(keys: Iterable[str], params, rules: ParkedRules | None, source: str) -> None:
  """Raise RemoteWriteRefused if any key may not be written now. Call before writing anything."""
  keys = list(keys)
  if not keys:
    return
  refused = refused_keys(keys, device_onroad(params), rules, DeviceRuleInputs(params))
  if refused:
    cloudlog.warning(f"{source}.parked_only: refused while onroad: {', '.join(refused)}")
    raise RemoteWriteRefused(f"refused while driving, nothing was saved: {', '.join(refused)} can only change while parked")
