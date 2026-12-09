"""Deliberately simple forward-only Rivian stress plant, integrated at 100 Hz.

Acceleration-equivalent forces are relative to nominal mass. Grade is rise/run;
load scales inertia. Static friction is a threshold, NOT a moving acceleration
subtraction. Brake holding resists grade up to hold_capacity. No planner stop flag
or scenario permission enters this model: only decoded CAN and physical pedals.
These ranges are hypotheses for robustness testing, not measured calibration.
"""
from collections import deque
from dataclasses import dataclass
import math
import random

DT = .01


@dataclass(frozen=True)
class PlantConfig:
  actuator_delay: float = .3
  brake_release: float = .15
  breakaway: float = .7
  moving_drag: float = .12
  grade: float = 0.
  inertia: float = 1.
  wheel_quantum: float = .02
  hold_capacity: float = 2.

  def __post_init__(self):
    if not all(math.isfinite(v) for v in vars(self).values()):
      raise ValueError('plant parameters must be finite')
    if self.inertia <= 0 or any(getattr(self, k) < 0 for k in vars(self) if k not in ('grade', 'inertia')):
      raise ValueError('invalid plant parameters')

  @classmethod
  def ideal(cls):
    return cls(actuator_delay=0., brake_release=0., breakaway=0., moving_drag=0., wheel_quantum=0.)


class RivianPlant:
  def __init__(self, config=None, speed=0.):
    self.config = config = config or PlantConfig()
    self.v, self.x, self.a = speed, 0., 0.
    self.queue = deque([-.2] * round(config.actuator_delay / DT))
    self.release_remaining = config.brake_release
    self.brake_held = speed == 0.
    self.applied = -.2
    self.measured_v = self.wheel_speed()
    self.measured_a = 0.

  def wheel_speed(self):
    q = self.config.wheel_quantum
    return round(self.v / q) * q if q else self.v

  def step(self, command, driver_brake=False, *, interface_enable=1, hold_request=0):
    if not math.isfinite(command):
      raise ValueError('nonfinite CAN acceleration')
    # DBC: 1 enables acceleration; 0/init, 2/disable and 3/unavailable do not.
    # Permission revocation and explicit hold take priority over delayed propulsion.
    # Flush pending commands so a brief disable/hold cannot replay an old request.
    requested_hold = hold_request == 1
    if interface_enable != 1 or requested_hold:
      self.queue = deque([0.] * len(self.queue))
      command = 0.
    self.queue.append(command)
    self.applied = self.queue.popleft()
    c = self.config
    gravity = 9.81 * math.sin(math.atan(c.grade))
    force = self.applied - c.inertia * gravity
    if requested_hold:
      force = -c.inertia * (c.hold_capacity + gravity)
    if driver_brake:
      force = -4. - abs(gravity) * c.inertia
    if self.v == 0. and (self.applied < 0. or driver_brake or requested_hold):
      self.brake_held = True
      self.release_remaining = c.brake_release
    elif self.brake_held:
      self.release_remaining = max(0., self.release_remaining - DT)
      self.brake_held = self.release_remaining > 1e-9
    holding = self.v == 0. and self.brake_held and abs(gravity) <= c.hold_capacity
    if holding or (self.v == 0. and force <= c.breakaway):
      force = 0.
    elif self.v > 0.:
      force -= c.moving_drag
    old_v = self.v
    self.v = max(0., old_v + DT * force / c.inertia)
    self.a = (self.v - old_v) / DT
    self.x += (old_v + self.v) * DT / 2
    measured = self.wheel_speed()
    # A simple sensor filter avoids differentiating quantization directly into PID.
    self.measured_a += DT / (.1 + DT) * ((measured - self.measured_v) / DT - self.measured_a)
    self.measured_v = measured


def stress_configs(seed=20261209):
  """Explicit threshold endpoints plus seeded independent nuisance parameters."""
  rng = random.Random(seed)
  return [PlantConfig(breakaway=b, actuator_delay=rng.choice([.2, .3, .4]), brake_release=rng.uniform(.05, .25),
                      moving_drag=rng.uniform(.05, .2), grade=rng.uniform(-.015, .025), inertia=rng.uniform(.85, 1.3),
                      wheel_quantum=rng.choice([.01, .02, .05])) for b in (0., .25, .5, .7, .9, 1.)]
