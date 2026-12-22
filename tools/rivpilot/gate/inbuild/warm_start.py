"""Build gate: starts a replayed process with the state a mid-drive window cannot rebuild by itself.

The replay engine launches this module in place of the real one when the worker asks for a warm start. It
runs inside the build under test, so it only uses the standard library and that build. A hook whose target
the build does not have does nothing. Every value comes from the recording; nothing is tuned, and no output
of the build is replaced. Each hook acts at most once, before the part of the replay that is judged, and
says what it did: the worker puts that in its notes. After that each process follows its replayed inputs
with its own code.

Hooks, by process:

card
  lateral_permission  The Rivian angle harness port remembers that the driver switched steering assistance
                      on. That happened before the window, so without it the port would sit idle. It is
                      held through the first second, while the port's message readers fill.
  steer_channel       The recording was steering on the angle channel when the replay starts. The port only
                      starts an angle request when the rack reports the channel free, and a rack that is
                      already steering on it never does, so a port started mid-drive would take the torque
                      channel and stay there. Once, during the first second, when the car's own messages
                      show the rack steering on the angle channel without a fault, with no hands on the
                      wheel, no override and no pause, the port is told that steering was already on. A
                      fault, hands, an override, a pause or steering switched off ends this for good.
controlsd
  long_integrator     The integral term of the longitudinal PID is state from before the replay. It is set
                      once, in the control cycle of the last controller state recorded before the window,
                      to the term the recording had in that cycle, and only if both the recorded and the
                      replayed controller were regulating then. From there the build integrates by itself:
                      its gains, limits and resets are its own.
"""
import importlib
import json
import os

ENV = "RIVPILOT_GATE_WARM_START"
START_UP_FRAMES = 100

# where the decisions go; the worker names the file
REPORT: list = [None]
DECISIONS: list = []


def tell(hook, applied, why=""):
  """One line per decision, written at once: the process is killed when the replay ends."""
  decision = {"hook": hook, "applied": bool(applied), "why": why}
  DECISIONS.append(decision)
  if REPORT[0]:
    with open(REPORT[0], "a") as f:
      f.write(json.dumps(decision) + "\n")


def after_init(module_name, class_name, setup):
  try:
    cls = getattr(importlib.import_module(module_name), class_name)
  except (ImportError, AttributeError):
    return False
  original = cls.__init__

  def init(self, *args, **kwargs):
    original(self, *args, **kwargs)
    try:
      setup(self)
    except AttributeError:
      pass

  cls.__init__ = init
  return True


def lateral_permission(value):
  """Granted at the first frame, and granted again through the first second. A port that starts mid-drive
  reads its messages one at a time, sees two speed sources disagree until both have arrived, and takes the
  permission back for good."""
  if not value:
    return
  try:
    cls = importlib.import_module("opendbc.car.rivian.lateral_grant").LateralGrant
  except (ImportError, AttributeError):
    return
  original = cls.update
  left = [START_UP_FRAMES]

  def update(self, *args, **kwargs):
    out = original(self, *args, **kwargs)
    if left[0] > 0:
      left[0] -= 1
      self.granted, self.blocked = True, False
    return out

  cls.update = update


WAIT = "wait"


def already_steering(controller, CS, paused):
  """None when the car's messages show the rack steering on the angle channel as the recording did, WAIT
  while they do not show it yet, else why this start cannot be told from a fresh one."""
  if not all(hasattr(controller, name) for name in ("lat_active_last", "torque_active")):
    return "the steering controller of this build keeps its state differently"
  if not getattr(controller, "angle_supported", True):
    return "this car has no angle channel"
  if CS.eac_error_code != 0 or getattr(CS, "toi_fault", False):
    return "the rack reports a fault"
  if paused:
    return "the angle channel is paused"
  if getattr(controller, "hands_on", False) or CS.hands_on_level > 1 or CS.out.steeringPressed:
    return "hands are on the wheel"
  if CS.eac_status != 2 or not getattr(CS.out, "canValid", True):
    return WAIT
  can_start = getattr(controller, "_angle_can_start", None)
  if can_start is not None and not can_start(CS):
    return "the wheel is where an angle request cannot start"
  return None


def steer_channel(value):
  """Once, from the car's own messages. See the module text."""
  if not value:
    return
  try:
    cls = importlib.import_module("opendbc.car.rivian.ext_controller").ExternalController
  except (ImportError, AttributeError):
    tell("steer_channel", False, "this build has no such steering controller")
    return
  original = cls.update
  state = {"open": True, "frames": 0, "steered": False}

  def decide(controller, CS, lat_active, paused):
    state["frames"] += 1
    if state["frames"] > START_UP_FRAMES:
      return "the rack was not seen steering on the angle channel in the first second"
    if not lat_active:
      return "steering was switched off" if state["steered"] else WAIT
    state["steered"] = True
    try:
      return already_steering(controller, CS, paused)
    except AttributeError:
      return "the car state of this build does not say what the rack is doing"

  def update(self, CS, lat_active, *args, **kwargs):
    if state["open"]:
      paused = kwargs.get("angle_paused", args[2] if len(args) > 2 else False)
      why = decide(self, CS, lat_active, paused)
      if why != WAIT:
        state["open"] = False
        if why is None:
          # not a fresh engagement: the port goes on with the channel the rack is on
          self.lat_active_last, self.torque_active = True, False
        tell("steer_channel", why is None, why or "")
    return original(self, CS, lat_active, *args, **kwargs)

  cls.update = update


def cycle_clock(service):
  """Log time of the message that started the control cycle now running, or None when it cannot be read."""
  held = []
  if not after_init("openpilot.selfdrive.controls.controlsd", "Controls", lambda controls: held.append(controls.sm)):
    return None

  def clock():
    try:
      return int(held[-1].logMonoTime[service])
    except (IndexError, KeyError, AttributeError, TypeError, ValueError):
      return None
  return clock


def long_integrator(value):
  """One seed, in one cycle. value: i (the recorded term), at and until (log time, ns: the cycle is the first
  one started in that span), trigger (the message that starts a control cycle)."""
  hook = "long_integrator"
  try:
    module = importlib.import_module("openpilot.selfdrive.controls.lib.longcontrol")
    cls, regulating = module.LongControl, module.LongCtrlState.pid
  except (ImportError, AttributeError):
    tell(hook, False, "this build has no such controller")
    return
  clock = cycle_clock(value["trigger"])
  if clock is None:
    tell(hook, False, "this build does not say when a control cycle started")
    return
  original = cls.update
  seed, at, until = float(value["i"]), int(value["at"]), int(value["until"])
  open_ = [True]

  def update(self, *args, **kwargs):
    out = original(self, *args, **kwargs)
    if open_[0]:
      t = clock()
      if t is not None and t >= at:
        open_[0] = False
        if t > until:
          tell(hook, False, "no control cycle was replayed at the recorded moment")
        elif getattr(self, "long_control_state", None) != regulating or not hasattr(getattr(self, "pid", None), "i"):
          tell(hook, False, "the replayed controller was not regulating at the recorded moment")
        else:
          # the recorded term is the one after that cycle's own step, so it goes in after this one's
          self.pid.i = seed
          tell(hook, True)
    return out

  cls.update = update


HOOKS = {
  "card": {"lateral_permission": lateral_permission, "steer_channel": steer_channel},
  "controlsd": {"long_integrator": long_integrator},
}


def main():
  spec = json.loads(os.environ[ENV])
  name = os.environ["PROC_NAME"]
  REPORT[0] = spec.get("report")
  for hook, value in spec["hooks"].get(name, {}).items():
    HOOKS[name][hook](value)
  importlib.import_module(spec["modules"][name]).main()
