"""The replay tool's event extraction and verdict rules on synthetic frames (no rlogs, no map)."""
from tools.rivpilot.replay import combined_speed as cs


def frame(t, v, set_mph=45.0, lead=False, source="e2e", evidence="clear", model=False, reason="none", asking=False, suppressed=False,
          go=False, active=True, gas=False, brake=False):
  return cs.Frame(route="r", segment=int(t // 60), t=t, seg_s=t % 60, v_ego=v, v_cruise=set_mph / cs.MPH, long_active=active, gas=gas,
                  brake=brake, lead=lead, lead_d=30.0 if lead else 0.0, lead_v=0.0, model_accel=0.0, should_stop=False, plan_v_min=v,
                  plan_x_end=10 * v, rec_source=source, rec_a_target=0.0, rec_should_stop=False, rec_fcw=False, evidence=evidence,
                  map_status="", ctrl_kind="", ctrl_dist=0.0, ctrl_applies="", arb_model=model, arb_reason=reason, asking=asking,
                  suppressed=suppressed, go=go, hard=False)


def test_underspeed_episode_is_cruise_in_the_arbiter():
  frames = [frame(i / 20, 20.0, set_mph=70.0) for i in range(200)]  # 44.7 mph with 70 set for 10 s, model never in
  (e,) = cs.underspeed_events(frames)
  assert e.kind == "underspeed" and e.arbiter == "cruise 100% of frames" and e.target == "set speed 70 mph"
  assert cs.verdict(e) == ("yes", "cruise climbs to the set speed (open-loop)")


def test_short_or_led_underspeed_is_not_an_episode():
  assert cs.underspeed_events([frame(i / 20, 20.0, set_mph=70.0) for i in range(80)]) == []
  assert cs.underspeed_events([frame(i / 20, 20.0, set_mph=70.0, lead=True) for i in range(200)]) == []


def approach(refused: bool, model_from_crawl: bool = False, evidence="clear"):
  frames = []
  for i in range(300):  # 15 s from 15 m/s to 0
    t, v = i / 20, max(0.0, 15.0 - i / 20)
    model = (not refused) and v < 14.0 or (model_from_crawl and v <= 1.5)
    frames.append(frame(t, v, set_mph=35.0, evidence=evidence, model=model, reason="stop_ahead" if model else "none", asking=v < 14.0,
                        suppressed=refused and v < 14.0 and not model))
  frames += [frame(15 + i / 20, 0.0, set_mph=35.0, evidence=evidence, model=True, reason="standstill") for i in range(60)]
  return frames


def test_model_stop_at_a_mapped_control():
  (e,) = cs.stop_events(approach(refused=False, evidence="control_ahead"))
  assert e.target == "model stop" and e.arbiter.startswith("model from 31 mph (stop_ahead")
  assert cs.verdict(e) == ("yes", "model stop at a mapped control")


def test_refused_approach_is_a_review_item():
  (e,) = cs.stop_events(approach(refused=True, model_from_crawl=True))
  assert e.target == "set speed / lead" and "refused by map (clear) from 31 mph" in e.arbiter and "model in at 3 mph" in e.arbiter
  verdict, note = cs.verdict(e)
  assert verdict == "review" and note.startswith("approach refused")


def test_driver_stop_is_not_the_arbiters():
  frames = approach(refused=False)
  for f in frames:
    f.long_active = False
    f.rec_source = "cruise"
  (e,) = cs.stop_events(frames)
  assert e.recorded == "driver" and cs.verdict(e)[0] == "n/a"


def test_pull_away_hand_back_on_go():
  hold = [frame(i / 20, 0.0, model=True, reason="standstill", lead=True) for i in range(100)]
  for f in hold[80:]:
    f.go, f.arb_model = True, False
  frames = hold + [frame(5 + i / 20, 1.0 + i / 20) for i in range(40)]
  (e,) = cs.pullaway_events(frames)
  assert "model go at +4.0 s" in e.arbiter and "hand-back at +4.0 s" in e.arbiter and e.target == "lead/cruise after go"
  assert cs.verdict(e)[0] == "yes"


def test_slowdown_refused_with_no_lead_holds_the_set_speed():
  frames = [frame(i / 20, 15.0, asking=True, suppressed=True) for i in range(40)]
  frames += [frame(2 + i / 20, 15.0) for i in range(400)]
  (e,) = cs.slowdown_events(frames, [])
  assert e.arbiter == "model 0% of frames (refused by map)" and cs.verdict(e)[0] == "yes"


def test_lead_stop_with_the_model_in_only_at_the_crawl():
  frames = approach(refused=False, model_from_crawl=True)
  for f in frames:
    f.rec_source, f.asking = "lead0", False
    f.arb_model = f.v_ego <= 1.5
    f.arb_reason = "braking" if f.arb_model else "none"  # the model's own braking request at the crawl, map unknown
    f.evidence = "unknown"
  (e,) = cs.stop_events(frames)
  assert e.recorded == "system (lead)" and e.arbiter == "cruise (model did not ask); model in at 3 mph"
  assert cs.verdict(e) == ("yes", "lead or cruise stop, as recorded")
