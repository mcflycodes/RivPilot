RivPilot release notes
======================
* Updated boot, driving, home, and settings screens to show the RivPilot name.

## Unreleased

- Add combined speed control (`RivPilotCombinedSpeed`, on by default): cruise holds the set
  speed and follows a lead; the driving model gets the speed only for a forward-collision
  warning or hard braking, a standstill, or a stop or slowdown in its plan that the offline
  OSM control lookup does not contradict. The set-speed box turns amber while the model has
  the speed and red `NO MAP` while a refused stop is the driver's. A mapped stop sign is
  released only by the driver (gas or resume); a mapped light by the model's go; no departure
  into a stopped lead. The map lookup covers the stopping distance at 1.2 m/s² plus the whole
  delay budget, runs entirely on its worker thread, keeps a bearing only 25 m and 60 s, and
  reads "no coverage" as clear only inside the extract's compiled coverage (OSM control
  database schema 6: rebuild). Replayed over four archived routes; unmapped real stops become
  driver stops.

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
