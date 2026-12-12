"""RivPilot combined speed control: cruise holds the set speed; the driving model gets the speed only for a reason.

The idea follows sunnypilot's retired Dynamic Experimental Control (sunnypilot/selfdrive/controls/lib/dec/dec.py
on sunnypilot release-tizi, Copyright (c) 2021-, rav4kumar, Haibin Wen, sunnypilot, MIT with the root LICENSE.md
terms): choose between cruise and the model from the model's own trajectory, a lead, standstill and a forward
collision. The code here is RivPilot's own, written against the current AdventurePilot planner, and adds the map
corroboration gate against phantom stops. See docs/COMBINED_SPEED.md.
"""
