"""Offline replay of the logged soundd selection and episode rules."""
from dataclasses import dataclass, field
from math import floor

GUARD_PREFIXES = ("speedBelowTarget/warning/episode/", "uncertainStop/warning/episode/")
ROAD_EDGE_PREFIX = "laneChangeRoadEdge/warning/episode/"
# PCM frame counts of the 48 kHz assets in soundd's sound_list.
DURATION = {raw: frames / 48000 for raw, frames in {
  1: 48000, 2: 48000, 3: 48000, 4: 25714, 5: 25714, 6: 36000,
  7: 36000, 8: 36000, 9: 48000, 11: 25714, 31: 22169, 32: 17280,
}.items()}
LOOPING = {4, 5, 7, 8, 11}
PROMPT = 6
GUARD_RULE = "guard episodes"
ROAD_EDGE_RULE = "road-edge episodes"
UNKNOWN_RULE = "observed episode families (unknown commit)"
# Published build commits and their corresponding source commits.
GUARD_COMMITS = {
  "c3effbb95b52a7a335da659e4383f458b5ea9476", "c6b6d1153ae33ab8e11ee05cbe903822d60b66a9",  # Build 4
  "a5bd40ac95a06310b3e3e4eac4618b71ee55e861", "3062ce1e0ef2d00f9f67e00f23db76b2d9ef036e",  # Build 5
  "622e8eaf319241f07a9ac1b86e10f78fce3797f3", "9c294d727d87f9d8b76fc62c3c63ef5ca21f7426",  # Build 6
}
ROAD_EDGE_COMMITS = {
  "b86e390e396937d20e9c6850d4225b9601cf3d03", "d2a0f0df53b701988213022266611779342699a0",  # Build 7
  "ea5f8691bf27da0c95d411f09cd9b2c1b8bfdb50",  # Quiet-alert change
}


def sound_rule(commit: str | None) -> str:
  if commit in GUARD_COMMITS:
    return GUARD_RULE
  if commit in ROAD_EDGE_COMMITS:
    return ROAD_EDGE_RULE
  return UNKNOWN_RULE


@dataclass
class SoundReplay:
  rule: str = UNKNOWN_RULE
  current: int = 0
  started: float = 0.
  stop_at: float | None = None
  delivered: dict[str, str] = field(default_factory=dict)
  road_edge_playing: bool = False

  def gap(self) -> None:
    self.current = 0
    self.stop_at = None
    self.road_edge_playing = False

  def update(self, t: float, raw: int, selection: str) -> bool:
    if self.stop_at is not None and t >= self.stop_at:
      self.gap()

    road_edge = self.rule != GUARD_RULE and selection.startswith(ROAD_EDGE_PREFIX)
    guard = self.rule != ROAD_EDGE_RULE and selection.startswith(GUARD_PREFIXES)
    playing_edge = self.road_edge_playing and self.current == PROMPT
    if road_edge or guard:
      family = selection.partition("/")[0]
      if selection != self.delivered.get(family):
        self.delivered[family] = selection
        self.gap()
      elif (road_edge and not playing_edge) or (guard and self.current != raw):
        raw = 0
    elif playing_edge and raw == PROMPT:
      self.gap()

    played = t - self.started
    duration = DURATION.get(self.current, 0.)
    if not raw and self.current in LOOPING:
      if played < duration:
        self.gap()
      elif self.stop_at is None:
        self.stop_at = self.started + (floor(played / duration) + 1) * duration
      return False

    self.stop_at = None
    if raw != self.current and (raw or played >= duration):
      self.current = raw
      self.started = t
      self.road_edge_playing = road_edge and raw == PROMPT
      return bool(raw)
    return False
