"""Combined OFF is the upstream planner, bit for bit, over a long randomized drive.

The trace is the audit's OFF-equivalence probe: the setting never written, the Legacy toggle flipped now and then,
and every kind of moment (cruise, stops, leads, standstill, creeping, disengaged, NaN inputs) drawn from a seeded
generator through the real planner with the deterministic MPC. Its outputs are digested; the digests were recorded
on main at ea46ee62 (before the audit fixes), then updated for the upstream forceDecel port
7bee781af5a1ccb6b9624ea679734234044b4f15: these traces include forced braking even with Combined OFF.
The pinned pre-port update reproduced all six old digests before regeneration. ForceDecel OFF equivalence
is tested separately in test_force_decel.py. Legitimate upstream changes regenerate these in a reviewed commit.
"""
import hashlib
import json
import random
import struct

import numpy as np
import pytest

from . import host_env  # noqa: F401
from openpilot.cereal import log
from openpilot.sunnypilot.selfdrive.controls.lib.tests import test_model_controls_speed as tm
from opendbc.car import structs

T = np.linspace(0., 10., 33)
BT = structs.CarState.ButtonEvent.Type
FRAMES = 4000
DIGESTS = {
  1: '6ecde138150da5144d00c9fc768f3cae15a510447d7123ffaaaae7fce97c1766',
  2: '8ca899ead95ac9e7be7a47c94f66b762e7a88386db013fc9c956bfa4714ae926',
  3: '12caf7446c7cf7462acb7f07d603432234f36373d8610324db4ba15470164ac4',
}


def trace(monkeypatch, seed, frames=FRAMES, *, exact=False):
  rng = random.Random(seed)
  planner, sm = tm._setup(monkeypatch, True, raw=0., cruise=.5, lead=1.)
  sm['vehicleParameters'] = log.VehicleParameters.new_message(angleOffsetDeg=0.0)
  sm.logMonoTime['modelV2'] = 0
  t, v, rows, mode = 100., 20., [], 'cruise'
  packed = bytearray()
  for i in range(frames):
    t += .05
    sm.logMonoTime['modelV2'] = int(t * 1e9)
    if i % 97 == 0:
      mode = rng.choice(['cruise', 'cruise', 'stop', 'lead', 'standstill', 'disengaged', 'creep', 'nan'])
    if i % 157 == 0:
      planner.params.model_controls_speed = rng.random() < .8  # the Legacy toggle, now and then
    cs = sm['carState']
    if mode == 'standstill':
      v = 0.
    elif mode == 'creep':
      v = rng.uniform(0., 2.)
    else:
      v = max(0., v + rng.uniform(-.1, .1))
    cs.vEgo = float(v)
    cs.aEgo = rng.uniform(-1.5, 1.)
    cs.standstill = v < .01
    cs.vCruise = rng.choice([108., 72., 40., 255.]) if i % 53 == 0 else cs.vCruise
    cs.steeringAngleDeg = rng.uniform(-30., 30.)
    cs.gasPressed = rng.random() < .05
    cs.buttonEvents = ([structs.CarState.ButtonEvent(type=rng.choice([BT.accelCruise, BT.decelCruise, BT.resumeCruise, BT.cancel, BT.setCruise,
                                                                     BT.mainCruise, BT.gapAdjustCruise, BT.lkas]), pressed=rng.random() < .5)]
                       if rng.random() < .1 else [])
    sm['selfdriveState'].enabled = mode != 'disengaged'
    sm['selfdriveState'].personality = rng.choice(['aggressive', 'standard', 'relaxed'])
    sm['controlsState'].longControlState = 'off' if mode == 'disengaged' else rng.choice(['pid', 'pid', 'stopping'])
    sm['controlsState'].forceDecel = rng.random() < .02
    md = sm['modelV2']
    a = rng.uniform(-2.5, 1.5) if mode != 'nan' else rng.choice([float('nan'), rng.uniform(-1., 1.)])
    if mode == 'stop':
      a = rng.uniform(-2., -.3)
    vel = np.maximum(0., v + a * T + rng.uniform(-.5, .5))
    if mode == 'nan' and rng.random() < .3:
      vel[rng.randrange(33)] = float('nan')
    md.velocity.x = vel.tolist()
    md.position.x = np.concatenate([[0.], np.cumsum((vel[1:] + vel[:-1]) / 2. * np.diff(T))]).tolist()
    md.position.t = T.tolist()
    md.action.desiredAcceleration = float(a)
    md.action.shouldStop = bool(vel[-1] == 0.) or rng.random() < .05
    md.orientationRate.z = [rng.uniform(-.2, .2)] * 33
    planner.mpc = tm.DeterministicMPC(rng.uniform(-3.5, 1.5) if mode != 'lead' else rng.uniform(-3., -.5))
    planner.mpc.crash_cnt = rng.choice([0, 0, 0, 1, 3])
    lead_present = mode == 'lead' or rng.random() < .3
    sm['radarState'] = log.RadarState.new_message(leadOne={'present': lead_present, 'dRel': rng.uniform(0., 80.), 'vLead': rng.uniform(0., 30.), 'radar': True},
                                                   leadTwo={'present': rng.random() < .2, 'dRel': rng.uniform(0., 80.), 'vLead': rng.uniform(0., 30.)})
    planner.update(sm)
    assert not planner.combined_active and not planner.hold_stop
    if exact:
      packed.extend(struct.pack('<d?i??dd', float(planner.output_a_target), bool(planner.output_should_stop), int(planner.mpc.source),
                                bool(planner.model_controls_speed), bool(planner.model_switch_blending),
                                float(planner.a_cruise), float(planner.model_switch_prev_a)))
    rows.append([round(float(planner.output_a_target), 9) if np.isfinite(planner.output_a_target) else 'nan', bool(planner.output_should_stop),
                 int(planner.mpc.source), bool(planner.model_controls_speed), bool(planner.model_switch_blending),
                 round(float(planner.a_cruise), 9) if np.isfinite(planner.a_cruise) else 'nan',
                 round(float(planner.model_switch_prev_a), 9) if np.isfinite(planner.model_switch_prev_a) else 'nan'])
  return bytes(packed) if exact else rows


def digest(rows):
  return hashlib.sha256(json.dumps(rows, separators=(',', ':')).encode()).hexdigest()


@pytest.mark.parametrize('seed', sorted(DIGESTS))
def test_off_trace_is_bit_identical_to_the_recorded_upstream_planner(monkeypatch, seed):
  rows = trace(monkeypatch, seed)
  assert len(rows) == FRAMES
  assert digest(rows) == DIGESTS[seed]


# Raw IEEE-754 bytes, without decimal rounding or NaN normalization; refreshed for forceDecel as above.
EXACT_DIGESTS = {
  1: '4f7d901be7a5f373f52d4b29b3c34e00de7299d4f4fba78f58b5bdec5e42df0d',
  2: '56e2915a78b5c3cb98584f874f85446633d757cc741a0865cbadb29d54f98c06',
  3: '484ffc99761fc971f49c811fd3d5444bdc33e7ad13e86920b14a2618a2b33ea2',
}


@pytest.mark.parametrize('seed', sorted(EXACT_DIGESTS))
def test_off_trace_exact_ieee_bytes_match_main(monkeypatch, seed):
  data = trace(monkeypatch, seed, exact=True)
  assert len(data) == FRAMES * struct.calcsize('<d?i??dd')
  assert hashlib.sha256(data).hexdigest() == EXACT_DIGESTS[seed]
