"""
RivPilot: the Blendful and lane centering switches on the device's own screens, on a Rivian.

Only one of the two runs on a Rivian, so there they are chosen one at a time, while parked. A switch that is on
can always be turned off. One that is off can be turned on only while the other is off: the screen does not
turn the other off for the driver. With both stored on, neither is running, and both screens say so.

Other cars are not touched by any of this: lane centering is not shown there and Blendful is as before.
"""
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import BLENDFUL_KEY, CENTERING_KEY, KEYS, in_conflict, may_turn_on, other, turn_on

NAMES = {BLENDFUL_KEY: "Blendful", CENTERING_KEY: "Lane Centering"}
CONFLICT = "Blendful and Lane Centering are both on, so neither is running. Turn one of them off."
PARKED_ONLY = "On a Rivian only one of Blendful and Lane Centering can be on, and they can only be changed while parked."


def is_rivian() -> bool:
  return ui_state.CP is not None and ui_state.CP.brand == "rivian"


def stored_on(key: str) -> bool:
  try:
    return ui_state.params.get(key, return_default=True) is True
  except Exception:
    return False


def changeable(key: str) -> bool:
  """On a Rivian: only while parked, and off to on only while the other is off."""
  return ui_state.is_offroad() and (stored_on(key) or may_turn_on(ui_state.params, key))


def notice(key: str) -> str:
  """What to tell the driver beside the switch, on a Rivian. Empty when there is nothing to say."""
  if in_conflict(ui_state.params):
    return CONFLICT
  if not stored_on(key) and not may_turn_on(ui_state.params, key):
    return f"Turn off {NAMES[other(key)]} first. Only one of the two can be on."
  return ""


def short_notice(key: str) -> str:
  """The same, for the small screen's one line beside a switch."""
  if in_conflict(ui_state.params):
    return "both on: neither runs"
  if not stored_on(key) and not may_turn_on(ui_state.params, key):
    return f"turn off {NAMES[other(key)].lower()} first"
  return ""


def refused(key: str, turning_on: bool) -> bool:
  """Whether a press may not go through, on a Rivian: while driving, or off to on while the other is on. The
  screens also lock the switch, from the stored values, but those can change between two frames."""
  return bool(not ui_state.is_offroad() or (turning_on and not may_turn_on(ui_state.params, key)))


class OwnWrite:
  """The store a switch for one of the two settings writes its own value to. A switch calls back when it is
  pressed, and afterwards stores the value it was pressed to. On a Rivian the press has by then stored what may be
  stored, under the lock, and that is the only write a screen makes: the switch's own, made with a value that was
  judged earlier, could land after a remote change and put this one back on beside the other, or undo the change.
  It is dropped here. On any other car the switch stores its value as it always has."""
  def __init__(self, params):
    self._params = params

  def put_bool(self, key: str, value: bool, block: bool = False) -> None:
    if key in KEYS and is_rivian():
      return
    self._params.put_bool(key, value, block)

  def __getattr__(self, name):
    return getattr(self._params, name)


def only_through_press(switch) -> None:
  """For the widget that stores a switch's value: on a Rivian, press() is the only thing that stores it."""
  switch.params = OwnWrite(switch.params)


def press(key: str, state: bool) -> bool:
  """A switch was pressed to `state`. Called before the switch comes to store its own value, and returns what the
  switch has to show. On a Rivian this is the only place a screen stores either setting (see OwnWrite): a press
  that may not go through leaves what is stored as it was, and one that does is stored here, at once, so that a
  press on the other switch straight after is judged against it. Turning one on goes through turn_on: whether
  the truck is still parked and whether the other is off are read under the lock a remote write takes for the
  same thing, so a screen and a remote write cannot each turn theirs on."""
  if not is_rivian():
    return state
  if refused(key, state):
    return stored_on(key)
  if state:
    turn_on(ui_state.params, key, ui_state.is_offroad)
    return stored_on(key)
  ui_state.params.put_bool(key, False, block=True)
  return False
