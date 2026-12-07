# RivPilot

RivPilot is an experimental openpilot fork for predictable driving on a Gen 1
Rivian R1T with a comma four. It is based on
[AdventurePilot](https://github.com/AdventurePilotDev/AdventurePilot), which is based on
[sunnypilot](https://github.com/sunnypilot/sunnypilot), which is based on
[comma.ai openpilot](https://github.com/commaai/openpilot).

**Safety: this is driver assistance. You are responsible for the vehicle at all
times. Keep your hands ready to take control and your eyes on the road. Do not
rely on this software to detect hazards, obey traffic controls or drive safely.**

This is a personal project for one vehicle, experimental and not for general use.
No support is offered.

## Goals and progress

- Predictable driving without manual switching between speed modes.
- Speed Limit Assist enabled on Rivian, following limits up and down at +15%,
  with fresh-limit safeguards: steady fresh data before changes, map-only raises,
  and a bounded hold before falling back to the driver's set speed when data expires.
  These changes are implemented; road validation remains necessary.
- A drive scorecard to measure speed tracking, slowdowns, stops and takeovers
  (planned; drive-archive tooling is available).
- Map-aware stop handling with separate stop-sign and signal policies (planned).
  Offline OSM lookup and detector benchmark tools are available; they do not
  implement automatic stop handling.

See [fork changes and validation](tools/rivpilot/README.md). Internal branch and
tool names remain `rivpilot` and `tools/rivpilot/`.

RivPilot is not affiliated with, endorsed by or sponsored by Rivian Automotive,
comma.ai, sunnypilot or AdventurePilot. All trademarks belong to their owners.

## License

Existing licenses remain applicable: see [openpilot's MIT license](LICENSE),
[sunnypilot's custom license](LICENSE.md), and component license files. The custom
license requires written permission for commercial, for-profit or closed-source use.

This software is licensed under a custom license requiring permission for use.

This project uses software from Haibin Wen and SUNNYPILOT LLC and is licensed under a custom license requiring permission for use.
