import unittest
from types import SimpleNamespace
from typing import cast

from opendbc.car import structs
from openpilot.cereal import messaging
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc
from openpilot.selfdrive.controls.radard import RADAR_TO_CAMERA, RadarD


class Scene(dict):
  def __init__(self, brand="rivian"):
    super().__init__()
    self.rd = RadarD(structs.CarParams(brand=brand, steerRatio=15, wheelbase=3), structs.CarParamsSP())
    self.seen = {"modelV2": True}
    self.recv_frame = {"carState": 0}
    self.logMonoTime = {"modelV2": 0}

  def all_checks(self):
    return True

  def step(self, visible=False, distance=18., lateral=0., speed=0., ego=6., path_y=0.,
           radar=True, short=True, steering=0., fault=False):
    self.recv_frame["carState"] += 1
    self.logMonoTime["modelV2"] += 50_000_000
    self["carState"] = SimpleNamespace(vEgo=ego, steeringAngleDeg=steering)
    # Just over the threshold so that one missing frame drops the filtered probability below it.
    vision = SimpleNamespace(prob=.6 if visible else 0., x=[distance + RADAR_TO_CAMERA], y=[-lateral], v=[speed],
                             xStd=[1.], yStd=[1.], vStd=[1.], a=[0.])
    path = SimpleNamespace(x=[0., 10., distance + RADAR_TO_CAMERA, 40.], y=[0., path_y / 4, path_y, path_y * 2])
    self["modelV2"] = SimpleNamespace(velocity=SimpleNamespace(x=[ego]), leadsV3=[vision, SimpleNamespace(prob=0.)], position=path)
    data = structs.RadarData()
    data.errors.radarUnavailableTemporary = fault
    if radar:
      point = structs.RadarData.RadarPoint(trackId=self.recv_frame["carState"], dRel=distance, yRel=lateral, vRel=speed - ego)
      point.deprecated.measured = short
      data.points = [point]
    self.rd.update(cast(messaging.SubMaster, self), data)
    assert self.rd.radar_state is not None
    return self.rd.radar_state.leadOne

  def confirm(self, **kwargs):
    for _ in range(5):
      assert self.step(True, **kwargs).radar


class TestRivianLead(unittest.TestCase):
  def test_curve_and_id_churn(self):
    scene = Scene()
    mpc = LongitudinalMpc()
    for i in range(25):
      lateral = -5. + i * .14
      lead = scene.step(i < 5, distance=20. - .3 * i, lateral=lateral, path_y=-lateral, steering=-60., radar=i != 12)
      self.assertTrue(lead.present)
      self.assertEqual(lead.radarTrackId, -2 if i >= 5 else i + 1)
      mpc.set_cur_state(6., 0.)
      mpc.update(None, scene.rd.radar_state)
      if i >= 5:
        self.assertLess(mpc.a_solution[3], 0.)

  def test_confirmation_and_expiry(self):
    scene = Scene()
    for _ in range(4):
      scene.step(True)
    self.assertFalse(scene.step().present)
    scene.confirm()
    for _ in range(60):
      self.assertTrue(scene.step().present)
    self.assertFalse(scene.step().present)

  def test_adjacent_lane(self):
    scene = Scene()
    scene.confirm(lateral=3.6, speed=2.)
    self.assertFalse(scene.step(lateral=3.6, speed=2.).present)

  def test_cancel(self):
    for change in ({"speed": 5.1}, {"ego": 21.}, {"path_y": 4.}):
      with self.subTest(change=change):
        scene = Scene()
        scene.confirm(speed=4.)
        for _ in range(2):
          self.assertFalse(scene.step(**({"speed": 4.} | change)).present)

  def test_competing_match(self):
    scene = Scene()
    scene.confirm()
    self.assertEqual(scene.step(True, distance=35.).dRel, 35.)
    held = scene.step(distance=17.4)
    self.assertEqual(held.radarTrackId, -2)
    self.assertLess(held.dRel, 18.)
    self.assertEqual(held.modelProb, 0.)
    self.assertEqual(scene.step(True, distance=10.).dRel, 10.)

  def test_radar_fault(self):
    scene = Scene()
    scene.confirm()
    self.assertFalse(scene.step(fault=True).present)
    self.assertFalse(scene.step().present)

  def test_low_speed_cannot_confirm(self):
    scene = Scene()
    for _ in range(5):
      self.assertTrue(scene.step(ego=2., short=False).present)
    self.assertFalse(scene.step(ego=2.).present)

  def test_conflicting_speed(self):
    scene = Scene()
    scene.confirm()
    self.assertFalse(scene.step(speed=6.).present)

  def test_coast_limit(self):
    scene = Scene()
    scene.confirm()
    for _ in range(10):
      self.assertTrue(scene.step(radar=False).present)
    self.assertFalse(scene.step(radar=False).present)

  def test_low_speed_override(self):
    scene = Scene()
    self.assertFalse(scene.step(ego=2.).present)
    self.assertTrue(scene.step(ego=2., short=False).present)

  def test_other_brand(self):
    scene = Scene("toyota")
    scene.confirm()
    self.assertFalse(scene.step().present)
    self.assertTrue(scene.step(ego=2.).present)
