"""Guard the distinction between observed underspeed and authority exposure."""
from tools.rivpilot.replay.authority_audit import eligible_mask, exposure


def sample(t=0., v=20., target=30.):
  return {'t': str(t), 'v_ego': str(v), 'nonmodel_target': str(target), 'v_cruise': '40',
          'long_active': 'True', 'gas': 'False', 'brake': 'False', 'lead': 'False', 'lead_d': '0', 'evidence': 'unknown'}


def test_cap_target_not_set_speed_and_authority_not_vehicle_outcome():
  rows = [sample(target=21.), sample(.05)]
  eligible = eligible_mask(rows)
  observed = exposure(rows, eligible, [True, True])
  assert observed['5'] == {'seconds': .05, 'metres': 1.}
  assert exposure(rows, eligible, [False, False])['5']['seconds'] == 0.
  assert exposure(rows, eligible, [True, True]) == observed  # changing a policy mask cannot change recorded motion


def test_known_stop_and_reasonable_lead_gap_exclude_exposure():
  rows = [sample(), sample(.05, v=0.)]
  assert not any(eligible_mask(rows))  # UNKNOWN does not erase the observed stop ahead
  row = sample()
  row.update(lead='True', lead_d='99')
  assert eligible_mask([row]) == [False]  # five seconds at this speed
  row['lead_d'] = '101'
  assert eligible_mask([row]) == [True]
