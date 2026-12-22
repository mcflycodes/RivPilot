"""Build gate: starts a replayed process with the state a mid-drive window cannot rebuild by itself.

The replay engine launches this module in place of the real one when the worker asks for a warm start. It
runs inside the build under test, so it only uses the standard library and that build.

One rule holds for every hook: it may give a process state from before the replay, and it never replaces
something the build decided. State is written before the build's own step, so that step has the last word:
a reset, a limit or a revocation the build makes in the same cycle stands. Every value comes from the
recording, nothing is tuned, and no output of the build is touched. Each hook says what it did, and the
worker puts that in its notes. A hook whose target the build does not have does nothing and says so.

Hooks, by process:

card
  lateral_permission  The Rivian angle harness port remembers that the driver switched steering assistance
                      on. That happened before the window, so the port starts with it. A port started
                      mid-drive reads the car's messages one at a time and judges the permission on the
                      ones it has: until its message readers have all filled, in the first second at most,
                      what it concluded from half a bus is put back. From the first cycle on a complete bus
                      every decision is the build's own and nothing is put back, whatever it decides.
  steer_channel       The recording was steering on the angle channel when the replay starts. The port only
                      starts an angle request when the rack reports the channel free, and a rack that is
                      already steering on it never does, so a port started mid-drive would take the torque
                      channel and stay there. Once, during the first second and not before the recorded
                      frame that shows it, when the car's own messages show the rack steering on the angle
                      channel, the port is told before its step that steering was already on. A fault or a
                      pause in any cycle before that, steering or idle, hands on the wheel, an override, or
                      steering switched off ends this for good.
controlsd
  long_integrator     The integral term of the longitudinal PID is state from before the replay. It is given
                      once, before the build's step in the control cycle that follows the last controller
                      state recorded before the window, and only if the replayed controller was regulating
                      before that cycle and the term is one its own limits allow. The build's step then
                      integrates, limits and resets it as it would any term of its own.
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
  """Given at the start, and kept only against what the port concluded before its readers had filled."""
  hook = "lateral_permission"
  if not value:
    return
  module = "opendbc.car.rivian.harness_carstate"
  try:
    cls = importlib.import_module(module).HarnessCarState
    bus = importlib.import_module("opendbc.car").Bus.pt
  except (ImportError, AttributeError):
    tell(hook, False, "this build keeps the permission elsewhere")
    return

  def give(grant):
    grant.granted, grant.blocked  # noqa: B018  a build that keeps it differently is left alone
    grant.granted, grant.blocked = True, False

  after_init(module, "HarnessCarState", lambda car_state: give(car_state.grant) if getattr(car_state, "angle", True) else None)
  original = cls.update
  state = {"open": True, "frames": 0}

  def update(self, vdm_adas_status, ret, can_parsers, *args, **kwargs):
    out = original(self, vdm_adas_status, ret, can_parsers, *args, **kwargs)
    if state["open"]:
      state["frames"] += 1
      if not getattr(self, "angle", True):
        state["open"] = False
        tell(hook, False, "this car has no angle harness")
        return out
      try:
        complete = bool(can_parsers[bus].can_valid)
        if not complete and state["frames"] < START_UP_FRAMES:
          give(self.grant)
          return out
      except (AttributeError, KeyError, TypeError):
        state["open"] = False
        tell(hook, False, "this build keeps the permission differently")
        return out
      # from here on the port has judged a complete bus: what it decided stands, now and later
      state["open"] = False
      if complete:
        tell(hook, True)
      else:
        tell(hook, False, "the car's messages were not complete within the first second")
    return out

  cls.update = update


WAIT = "wait"


def rack_refuses(CS, paused):
  """Why the rack or the port is not simply steering in this cycle, whether steering is asked for or not."""
  if CS.eac_error_code != 0 or getattr(CS, "toi_fault", False):
    return "the rack reported a fault"
  if paused:
    return "the angle channel was paused"
  return None


def already_steering(controller, CS):
  """None when the car's messages show the rack steering on the angle channel as the recording did, WAIT
  while they do not show it yet, else why this start cannot be told from a fresh one."""
  if not all(hasattr(controller, name) for name in ("lat_active_last", "torque_active")):
    return "the steering controller of this build keeps its state differently"
  if not getattr(controller, "angle_supported", True):
    return "this car has no angle channel"
  if getattr(controller, "hands_on", False) or CS.hands_on_level > 1 or CS.out.steeringPressed:
    return "hands are on the wheel"
  if CS.eac_status != 2 or not getattr(CS.out, "canValid", True):
    return WAIT
  can_start = getattr(controller, "_angle_can_start", None)
  if can_start is not None and not can_start(CS):
    return "the wheel is where an angle request cannot start"
  return None


CLOCK_SLACK_NS = 60_000_000_000


def steer_channel(value):
  """Once, from the car's own messages, before the port's step. value: at, the log time (ns) of the recorded
  frame that shows steering on the angle channel. See the module text."""
  if not value:
    return
  try:
    cls = importlib.import_module("opendbc.car.rivian.ext_controller").ExternalController
  except (ImportError, AttributeError):
    tell("steer_channel", False, "this build has no such steering controller")
    return
  original = cls.update
  at = int(value["at"])
  state = {"open": True, "frames": 0, "steered": False}

  def decide(controller, CS, lat_active, now, paused):
    state["frames"] += 1
    if state["frames"] > START_UP_FRAMES:
      return "the rack was not seen steering on the angle channel in the first second"
    try:
      # a fault or a pause counts in every cycle up to the decision, also while steering is not asked for
      refused = rack_refuses(CS, paused)
      if refused is not None:
        return refused
      if not lat_active:
        return "steering was switched off" if state["steered"] else WAIT
      state["steered"] = True
      if not isinstance(now, int) or abs(now - at) > CLOCK_SLACK_NS:
        return "the port of this build does not run on the recording's time"
      if now < at:
        return WAIT  # the recording has not shown it yet
      return already_steering(controller, CS)
    except AttributeError:
      return "the car state of this build does not say what the rack is doing"

  def update(self, CS, lat_active, *args, **kwargs):
    if state["open"]:
      now = kwargs.get("now_nanos", args[1] if len(args) > 1 else None)
      paused = kwargs.get("angle_paused", args[2] if len(args) > 2 else False)
      why = decide(self, CS, lat_active, now, paused)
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
  """One seed, before the build's step of one cycle. value: i (the recorded term), at and until (log time, ns:
  the cycle is the first one started at or after at, and it has to start by until), trigger (the message
  that starts a control cycle)."""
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

  def unfit(controller, t):
    if t > until:
      return "no control cycle was replayed at the recorded moment"
    pid = getattr(controller, "pid", None)
    # the state its last step left: a controller that was off or stopping has reset the term itself
    if getattr(controller, "long_control_state", None) != regulating or not hasattr(pid, "i"):
      return "the replayed controller was not regulating before the recorded moment"
    low, high = getattr(pid, "neg_limit", None), getattr(pid, "pos_limit", None)
    if low is None or high is None or not low <= seed <= high:
      return "the recorded term is outside what this build's controller allows"
    return None

  def update(self, *args, **kwargs):
    if open_[0]:
      t = clock()
      if t is not None and t >= at:
        open_[0] = False
        why = unfit(self, t)
        if why is None:
          # before the build's own step: that step integrates it, limits it and resets it as it decides
          self.pid.i = seed
        tell(hook, why is None, why or "")
    return original(self, *args, **kwargs)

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
