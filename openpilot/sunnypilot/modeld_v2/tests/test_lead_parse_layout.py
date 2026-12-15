"""
Copyright (c) 2021-, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import numpy as np
import pytest

from openpilot.sunnypilot.modeld_v2.constants import ModelConstants
from openpilot.sunnypilot.modeld_v2.fill_model_msg import fill_xyvat
from openpilot.sunnypilot.modeld_v2.parse_model_outputs import Parser, _infer_mhp, safe_exp

# Cheddar, RivPilot's native model bundle, emits one 144-float lead vector: the 72 means of its three
# selections (LEAD_MHP_SELECTION x LEAD_TRAJ_LEN x LEAD_WIDTH, now / 2 s / 4 s) followed by their 72 log-stds.
# Shape inference reads 144 as three weightless 48-float hypotheses, so leadsV3[0] got exp(2 s means) as its
# stds, saturating at exp(11) = 59874.14 m (most lead frames of a recorded drive), leadsV3[1] the 4 s means and
# leadsV3[2] log-stds as distances. sunnypilot #2168 (8c35e9a5) parses the vector by its explicit layout.
SELECTIONS = (ModelConstants.LEAD_MHP_SELECTION, ModelConstants.LEAD_TRAJ_LEN, ModelConstants.LEAD_WIDTH)
SATURATED = float(safe_exp(np.float32(11.0)))


def cheddar_lead():
  """Means and log-stds for a lead 32 m ahead at 12 m/s, as the model would emit them (float32, 144 values)."""
  t = np.array(ModelConstants.LEAD_T_IDXS, dtype=np.float32)
  means = np.zeros(SELECTIONS, dtype=np.float32)
  stds = np.zeros(SELECTIONS, dtype=np.float32)
  for sel, offset in enumerate(ModelConstants.LEAD_T_OFFSETS):
    means[sel, :, 0] = 32.0 + 1.5 * (t + offset)  # x: the gap opens slowly
    means[sel, :, 1] = -0.2 + 0.01 * sel  # y
    means[sel, :, 2] = 12.0 + 0.1 * (t + offset)  # v
    means[sel, :, 3] = 0.1 - 0.02 * t  # a
    stds[sel, :, 0] = 2.4 + 1.7 * t + 0.1 * sel  # xStd grows along the trajectory
    stds[sel, :, 1] = 0.3 + 0.05 * t
    stds[sel, :, 2] = 0.6 + 0.2 * t
    stds[sel, :, 3] = 0.4 + 0.1 * t
  return means, stds, np.concatenate([means.ravel(), np.log(stds).ravel()])[None]


def test_inference_misreads_the_cheddar_vector():
  # the trap the explicit layout avoids: 144 = 3 x (2 x 24 + 0) infers three weightless hypotheses
  assert _infer_mhp(144, int(np.prod(SELECTIONS[1:]))) == (3, 0)


def test_cheddar_means_and_stds_land_per_selection():
  means, stds, raw = cheddar_lead()
  assert raw.shape == (1, 144)
  parsed = Parser().parse_outputs({"lead": raw.copy()})
  assert parsed["lead"].shape == (1, *SELECTIONS)
  assert parsed["lead_stds"].shape == (1, *SELECTIONS)
  np.testing.assert_array_equal(parsed["lead"][0], means)
  np.testing.assert_allclose(parsed["lead_stds"][0], stds, rtol=1e-5)
  assert not np.any(np.isclose(parsed["lead_stds"], SATURATED, rtol=1e-5))
  # no hypothesis outputs for a single-hypothesis layout
  assert "lead_hypotheses" not in parsed and "lead_weights" not in parsed


@pytest.mark.parametrize("sel", range(ModelConstants.LEAD_MHP_SELECTION))
def test_leads_v3_message_from_cheddar_vector(sel):
  """Through fill_model_msg's lead layout: leadsV3[i] is selection i with its own stds, as radard reads it."""
  from openpilot.cereal import log
  means, stds, raw = cheddar_lead()
  parsed = Parser().parse_outputs({"lead": raw.copy()})
  msg = log.ModelDataV2.new_message()
  msg.init("leadsV3", ModelConstants.LEAD_MHP_SELECTION)
  lead = msg.leadsV3[sel]
  fill_xyvat(lead, ModelConstants.LEAD_T_IDXS, *parsed["lead"][0, sel].T, *parsed["lead_stds"][0, sel].T)
  np.testing.assert_allclose(lead.x, means[sel, :, 0], rtol=1e-6)
  np.testing.assert_allclose(lead.v, means[sel, :, 2], rtol=1e-6)
  np.testing.assert_allclose(lead.xStd, stds[sel, :, 0], rtol=1e-5)
  np.testing.assert_allclose(lead.yStd, stds[sel, :, 1], rtol=1e-5)
  np.testing.assert_allclose(lead.vStd, stds[sel, :, 2], rtol=1e-5)
  assert 30.0 < lead.x[0] < 40.0 and lead.xStd[0] < 3.0  # a real distance with a usable matching width


def test_mhp_lead_vector_still_selects_by_weight():
  """The 102-float two-hypothesis layout of the other bundles keeps the weighted selection."""
  hypotheses, values = ModelConstants.LEAD_MHP_N, int(np.prod(SELECTIONS[1:]))
  raw = np.zeros((hypotheses, 2 * values + ModelConstants.LEAD_MHP_SELECTION), dtype=np.float32)
  raw[:, :values] = np.arange(hypotheses)[:, None] + 10.0
  raw[0, -ModelConstants.LEAD_MHP_SELECTION:] = 5.0  # the first hypothesis wins every selection
  assert raw.size == 102
  parsed = Parser().parse_outputs({"lead": raw.reshape(1, -1)})
  assert parsed["lead"].shape == (1, *SELECTIONS)
  np.testing.assert_array_equal(parsed["lead"], 10.0)
  assert parsed["lead_weights"].shape == (1, hypotheses, ModelConstants.LEAD_MHP_SELECTION)
