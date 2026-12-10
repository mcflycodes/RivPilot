RivPilot release notes
======================
* Updated boot, driving, home, and settings screens to show the RivPilot name.

## Unreleased

- Show the promoted build number (`Build N`) on the comma four home screen and in Settings >
  Software on the `rivpilot` channel, with the version string and short commit kept below it in
  smaller text. Numbers come from an append-only release record written with each promotion;
  promoted releases are titled `RivPilot Build N`. Display only: the version string and tag names
  are unchanged, and staging candidates, source checkouts and earlier releases show the previous
  display. See `docs/RELEASING.md`.

- Add experimental combined speed control (`RivPilotCombinedSpeed`), **default OFF**.
  Enable deliberately while parked after supervised on-road validation. Missing, unreadable
  or corrupt parameters leave it OFF; existing explicit choices are preserved. When enabled
  with Legacy off, cruise/SLA and lead MPC remain candidates, and the model may slow for
  stops. Map absence never vetoes a stop; confident motorways filter new ambiguous slowing.
  Mapped signs require a driver release; lights and unmapped stops require confirmed go or
  a driver release. No road validation is claimed; driver attention is required at every
  intersection. See `docs/COMBINED_SPEED.md` for the reset, holds and map limitations.

- Record isolated, nonacting C8 Assist decisions in every mode, with versioned freshness,
  hold, loss-cap, driver-intent and fault telemetry for Warning-mode drive evaluation.
  After a real or shadow C8 fault, mark the shadow invalid until healthy disengagement
  rebuilds its history, then wait for qualified map authority before marking it valid;
  log the desynchronization reason without changing control targets.

- Preserve SLA overrides during engagement and pending-limit holds, including Rivian wheel
  actions at set-speed bounds and stalk set changes while cruising; only a new post-action limit can re-arm.
- Treat engaging taps, Resume engagement and disengaged selection drift as engagement,
  not manual overrides. Rate-limit repeated fault tracebacks and publish the effective SLA loss target.
- Restrict automatic SLA following to tested Rivian PCM-long configurations, clamp targets
  to car/model ceilings, sanitize runtime inputs/settings, and contain planner/bridge failures.
- Ignore invalid or expired map envelopes during source selection, and assert override
  persistence and source validity in the independent acceptance oracle.
- Keep Speed Limit Assist at the lower of the driver selection and last applied target
  after map-data loss; preserve manual overrides, disengagement resets and forced slowdowns.

- Require successful GitHub CI on the exact main commit before building a staging candidate.
  Staging validation does not publish a device release.

## Initial public release — unreleased

- Establish RivPilot identity, licensing acknowledgments, safety documentation and reporting policies.
- Enable Rivian Speed Limit Assist with configurable offsets, fresh-limit safeguards,
  automatic limit changes in both directions and manual set-speed priority.
- Include local drive archive, offline OSM control-point lookup and detector benchmark tools.
- Add source CI and security analysis, candidate prebuilt generation, reviewed promotion and rollback.

No public release or hosted build is claimed by this entry. The drive scorecard, automatic
speed arbitration and map-aware stop policy remain planned.
