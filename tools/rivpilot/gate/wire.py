"""Build gate: where the actuator requests sit on the bus, per car brand.

The worker decodes these from the frames a build asks to send, with the DBC of the build under test. Every
entry has an on/off field ("enable") and the request itself ("cmd"). "enable_on" and "enable_off" list the
values of the on/off field that mean on and off; any other value is reserved, and a frame carrying one makes
the scenario invalid, because the car would not read it as either. Without them, 1 is on and 0 is off.

A brand without a profile cannot be gated: what a build of it puts on the bus cannot be read, and every
scenario of it is reported as invalid.
"""

WIRE_PROFILES = {
  "rivian": {
    "signals": {
      # angle channel of the angle harness
      "angle": {"message": "ACM_SteeringControl", "bus": 0, "fields": {"enable": "ACM_EacEnabled", "cmd": "ACM_SteeringAngleRequest"},
                "enable_on": [1], "enable_off": [0]},
      # torque overlay, the only steering channel on a stock truck
      "torque": {"message": "ACM_lkaHbaCmd", "bus": 0, "fields": {"enable": "ACM_lkaActToi", "cmd": "ACM_lkaStrToqReq"},
                 "enable_on": [1], "enable_off": [0]},
      "accel": {"message": "ACM_longitudinalRequest", "bus": 0, "fields": {"enable": "ACM_longInterfaceEnable", "cmd": "ACM_AccelerationRequest"},
                "enable_on": [1], "enable_off": [0]},
    },
  },
}
