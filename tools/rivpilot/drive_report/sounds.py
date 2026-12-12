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


@dataclass
class SoundReplay:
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

    # Build 5 used the two guard families. The quiet-alert build instead emits
    # road-edge episode IDs. The recorded alert type selects the applicable rule.
    road_edge = selection.startswith(ROAD_EDGE_PREFIX)
    guard = selection.startswith(GUARD_PREFIXES)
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
