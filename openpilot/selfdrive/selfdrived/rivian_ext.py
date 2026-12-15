"""RivPilot: selfdrived's side of the Rivian xnor angle harness (opendbc/car/rivian/harness.py)."""
from openpilot.cereal import log
from opendbc.car.structs import car
from openpilot.selfdrive.selfdrived.events import ET, Events

EventName = log.OnroadEvent.EventName

RIVIAN_FLAG_ANGLE_HARNESS = 2  # opendbc RivianFlags.ANGLE_HARNESS


def filter_events(CP: car.CarParams, events: Events) -> None:
  """card reports an ACC stalk press that could not engage as buttonEnable, so the driver gets the no-entry
  alert that says why (car/rivian_ext.py). That is all it may do. openpilot engages when the ACM enters ACC,
  which is the only thing the panda allows controls on, so without a no-entry reason the event is dropped."""
  if CP.brand != "rivian" or not (CP.flags & RIVIAN_FLAG_ANGLE_HARNESS):
    return
  if EventName.buttonEnable in events.events and not events.contains(ET.NO_ENTRY):
    events.events = [e for e in events.events if e != EventName.buttonEnable]
