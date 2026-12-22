"""Build gate: where the actuator requests sit on the bus, per car brand.

The worker decodes these from the frames a build asks to send, with the DBC of the build under test. Every
entry has an on/off field ("enable") and the request itself ("cmd"). A brand without a profile is still
replayed and compared, on carControl and carOutput only.
"""

WIRE_PROFILES = {
  "rivian": {
    "signals": {
      # angle channel of the angle harness
      "angle": {"message": "ACM_SteeringControl", "bus": 0, "fields": {"enable": "ACM_EacEnabled", "cmd": "ACM_SteeringAngleRequest"}},
      # torque overlay, the only steering channel on a stock truck
      "torque": {"message": "ACM_lkaHbaCmd", "bus": 0, "fields": {"enable": "ACM_lkaActToi", "cmd": "ACM_lkaStrToqReq"}},
      "accel": {"message": "ACM_longitudinalRequest", "bus": 0, "fields": {"enable": "ACM_longInterfaceEnable", "cmd": "ACM_AccelerationRequest"}},
    },
  },
}
