"""RivPilot profile authority; shared by the live resolver, planner and settings."""
from openpilot.cereal import log

Personality = log.LongitudinalPersonality
SPEED_OFFSET_PERCENT = {Personality.aggressive: 15, Personality.standard: 8, Personality.relaxed: 0}
RECOVERY_FAR_SCALE = {Personality.aggressive: 1.0, Personality.standard: 0.75, Personality.relaxed: 0.5}


def personality_index(personality):
  # Cap'n Proto enum readers compare with integers but do not share their hash.
  return int(getattr(personality, "raw", personality))
