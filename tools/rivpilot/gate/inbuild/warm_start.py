"""Build gate: starts a replayed process with the state a mid-drive window cannot rebuild by itself.

The replay engine launches this module in place of the real one when the worker asks for a warm start. It
runs inside the build under test, so it only uses the standard library and that build. A hook whose target
the build does not have does nothing. Every value comes from the log at the first replayed frame; nothing is
tuned. After the first frame each process follows its replayed inputs as usual.

Hooks, by process:

card
  lateral_permission  The Rivian angle harness port remembers that the driver switched steering assistance
                      on. That happened before the window, so without it the port would sit idle. It is
                      held through the first second, while the port's message readers fill.
  steer_channel       Which steering channel was in use and the last angle sent. The port only moves from
                      torque to angle when the rack reports the angle channel free, and in a recording made
                      while the angle channel was steering the rack never does.
controlsd
  long_integrator     The longitudinal PID's integral term cannot be replayed: in open loop it integrates an
                      error the replayed request never corrects, so it winds up. It follows the term the
                      recording ran with instead. A change to the integral gain is therefore not tested.
"""
import importlib
import json
import os

ENV = "RIVPILOT_GATE_WARM_START"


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


START_UP_FRAMES = 100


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


def steer_channel(value):
  def setup(controller):
    controller.lat_active_last = True
    controller.torque_active = bool(value["torque"])
    controller.angle_active = not controller.torque_active
    controller.apply_angle_last = float(value["angle"])
    for _ in range(controller.rate_budget.history.maxlen):
      controller.rate_budget.push(float(value["angle"]))
  if value:
    after_init("opendbc.car.rivian.ext_controller", "ExternalController", setup)


def long_integrator(value):
  """The integral term follows the one the recording ran with, frame for frame."""
  try:
    cls = importlib.import_module("openpilot.selfdrive.controls.lib.longcontrol").LongControl
  except (ImportError, AttributeError):
    return
  original = cls.update
  logged = [float(x) for x in value["i"]]
  frame = [0]

  def update(self, *args, **kwargs):
    out = original(self, *args, **kwargs)
    # a reset stays a reset: the term is only replaced while the controller is running
    if frame[0] < len(logged) and hasattr(self, "pid") and (self.pid.i != 0.0 or self.pid.f != 0.0):
      self.pid.i = logged[frame[0]]
    frame[0] += 1
    return out

  cls.update = update


HOOKS = {
  "card": {"lateral_permission": lateral_permission, "steer_channel": steer_channel},
  "controlsd": {"long_integrator": long_integrator},
}


def main():
  spec = json.loads(os.environ[ENV])
  name = os.environ["PROC_NAME"]
  for hook, value in spec["hooks"].get(name, {}).items():
    HOOKS[name][hook](value)
  importlib.import_module(spec["modules"][name]).main()
