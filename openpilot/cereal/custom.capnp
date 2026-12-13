using Cxx = import "/include/c++.capnp";
$Cxx.namespace("cereal");

@0xb526ba661d550a59;

# custom.capnp: a home for empty structs reserved for custom forks
# These structs are guaranteed to remain reserved and empty in mainline
# cereal, so use these if you want custom events in your fork.

# DO rename the structs
# DON'T change the identifier (e.g. @0x81c2f05a394cf4af)

struct ModularAssistiveDrivingSystem {
  state @0 :ModularAssistiveDrivingSystemState;
  enabled @1 :Bool;
  active @2 :Bool;
  available @3 :Bool;

  enum ModularAssistiveDrivingSystemState {
    disabled @0;
    paused @1;
    enabled @2;
    softDisabling @3;
    overriding @4;
  }
}

struct IntelligentCruiseButtonManagement {
  state @0 :IntelligentCruiseButtonManagementState;
  sendButton @1 :SendButtonState;
  vTarget @2 :Float32;

  enum IntelligentCruiseButtonManagementState {
    inactive @0;      # No button press or default state
    preActive @1;     # Pre-active state before transitioning to increasing or decreasing
    increasing @2;    # Increasing speed
    decreasing @3;    # Decreasing speed
    holding @4;       # Holding steady speed
  }

  enum SendButtonState {
    none @0;
    increase @1;
    decrease @2;
  }
}

# Same struct as Log.RadarState.LeadData
struct LeadData {
  dRel @0 :Float32;
  yRel @1 :Float32;
  vRel @2 :Float32;
  aRel @3 :Float32;
  vLead @4 :Float32;
  dPath @6 :Float32;
  vLat @7 :Float32;
  vLeadK @8 :Float32;
  aLeadK @9 :Float32;
  fcw @10 :Bool;
  status @11 :Bool;
  aLeadTau @12 :Float32;
  modelProb @13 :Float32;
  radar @14 :Bool;
  radarTrackId @15 :Int32 = -1;

  aLeadDEPRECATED @5 :Float32;
}

struct SelfdriveStateSP @0x81c2f05a394cf4af {
  mads @0 :ModularAssistiveDrivingSystem;
  intelligentCruiseButtonManagement @1 :IntelligentCruiseButtonManagement;
  buttonsPressed @2 :UInt16;
  buttonsReleaseToggle @3 :UInt16;
  laneChangePaused @4 :Bool;

  enum AudibleAlert {
    none @0;

    engage @1;
    disengage @2;
    refuse @3;

    warningSoft @4;
    warningImmediate @5;

    prompt @6;
    promptRepeat @7;
    promptDistracted @8;

    # unused, these are reserved for upstream events so we don't collide
    reserved9 @9;
    reserved10 @10;
    reserved11 @11;
    reserved12 @12;
    reserved13 @13;
    reserved14 @14;
    reserved15 @15;
    reserved16 @16;
    reserved17 @17;
    reserved18 @18;
    reserved19 @19;
    reserved20 @20;
    reserved21 @21;
    reserved22 @22;
    reserved23 @23;
    reserved24 @24;
    reserved25 @25;
    reserved26 @26;
    reserved27 @27;
    reserved28 @28;
    reserved29 @29;
    reserved30 @30;

    promptSingleLow @31;
    promptSingleHigh @32;
  }
}

struct ModelManagerSP @0xaedffd8f31e7b55d {
  activeBundle @0 :ModelBundle;
  selectedBundle @1 :ModelBundle;
  availableBundles @2 :List(ModelBundle);

  struct DownloadUri {
    uri @0 :Text;
    sha256 @1 :Text;
  }

  enum DownloadStatus {
    notDownloading @0;
    downloading @1;
    downloaded @2;
    cached @3;
    failed @4;
    verifying @5;
  }

  struct DownloadProgress {
    status @0 :DownloadStatus;
    progress @1 :Float32;
    eta @2 :UInt32;
    speed @3 :Float32;
    canceling @4 :Bool;
    resuming @5 :Bool;
  }

  struct Chunk {
    fileName @0 :Text;
    sha256 @1 :Text;
  }

  struct Artifact {
    fileName @0 :Text;
    downloadUri @1 :DownloadUri;
    downloadProgress @2 :DownloadProgress;
    chunks @3 :List(Chunk);
  }

  struct Model {
    type @0 :Type;
    artifact @1 :Artifact;  # Main artifact
    metadata @2 :Artifact;  # Metadata artifact

    enum Type {
      supercombo @0;
      navigation @1;
      vision @2;
      policy @3;
      offPolicy @4;
      onPolicy @5;
      chunked @6;
    }
  }

  enum Runner {
    snpe @0;
    tinygrad @1;
    stock @2;
  }

  struct Override {
    key @0 :Text;
    value @1 :Text;
  }

  struct ModelBundle {
    index @0 :UInt32;
    internalName @1 :Text;
    displayName @2 :Text;
    models @3 :List(Model);
    status @4 :DownloadStatus;
    generation @5 :UInt32;
    environment @6 :Text;
    runner @7 :Runner;
    is20hz @8 :Bool;
    ref @9 :Text;
    minimumSelectorVersion @10 :UInt32;
    overrides @11 :List(Override);
  }
}

struct LongitudinalPlanSP @0xf35cc4560bbf6ec2 {
  longitudinalPlanSource @1 :LongitudinalPlanSource;
  smartCruiseControl @2 :SmartCruiseControl;
  speedLimit @3 :SpeedLimit;
  vTarget @4 :Float32;
  aTarget @5 :Float32;
  events @6 :List(OnroadEventSP.Event);
  e2eAlerts @7 :E2eAlerts;
  accelerationControlBoostRequestedDEPRECATED @8 :Float32;
  # "Use Legacy (Chill) Speed Control" on: the planner is leaving the model's request out (what it is doing, which can lag
  # the setting by up to half a second). Only set where openpilot controls the speed. Named for off so logs and
  # branches without the field read as the model on.
  modelSpeedOff @9 :Bool;
  # RivPilot combined speed control: who has the speed this frame and why (docs/COMBINED_SPEED.md)
  combinedSpeed @10 :CombinedSpeed;
  # RivPilot: why the final acceleration is what it is this frame, every frame (docs/COMBINED_SPEED.md "Final limiter")
  finalLimiter @11 :FinalLimiter;
  # RivPilot no-silent-slowdown guard: a sustained speed deficit below the effective base target must have a reason
  speedGuard @12 :SpeedGuard;

  deprecated :group {
    dec @0 :DynamicExperimentalControlDEPRECATED;
  }

  struct CombinedSpeed {
    enabled @0 :Bool;          # the setting is on and the arbiter is deciding
    modelControls @1 :Bool;    # the model's request is in the planner's minimum this frame
    reason @2 :Reason;         # why the model is in
    mapEvidence @3 :MapEvidence;
    mapAvailable @4 :Bool;     # an OSM controls database is open and healthy
    mapControlDistance @5 :Float32;  # m along the road to the mapped control behind the evidence, if any
    mapControlKind @6 :Text;   # signal, stop, all_way_stop, ... from the lookup
    asking @7 :Bool;           # the model asked to slow or stop
    suppressed @8 :Bool;       # it asked and the map gate refused (a phantom, or an unmapped real stop)
    go @9 :Bool;               # the model says go from a stop
    mapStatus @10 :Text;       # the lookup status behind mapEvidence (clear_mapped_road, no_road_match, ...)
    hold @11 :Hold;            # what kind of stop is being held while standing
    holdStop @12 :Bool;        # the stop candidate stays in the planner whoever has the speed (sign hold, stopped lead)
    mapLookaheadDistance @13 :Float32;  # m: the stopping horizon the lookup was asked to cover
    modelValid @14 :Bool;      # modelV2 alive and valid this frame; otherwise it asks for nothing and cannot accelerate

    enum Reason {
      none @0;
      hardBrake @1;
      fcw @2;
      standstill @3;
      stopAhead @4;
      slowing @5;
      braking @6;
      modelStop @7;
      unmappedStop @8;
    }

    enum MapEvidence {
      unknown @0;
      controlAhead @1;
      clear @2;
      excluded @3;
    }

    enum Hold {
      none @0;
      sign @1;
      light @2;
    }
  }

  struct FinalLimiter {
    baseTarget @0 :Float32;           # m/s: the effective base target: the driver's selection capped by SLA, curve and map caps
    baseSource @1 :LongitudinalPlanSource;  # which cap set the base target
    candidates @2 :List(Candidate);   # every acceleration candidate offered to the planner's minimum this frame, in order
    winner @3 :Candidate.Kind;        # the candidate with the lowest acceleration
    limiter @4 :Limiter;              # what bounded the winning acceleration after the minimum, if anything
    stopOwner @5 :Candidate.Kind;     # the first candidate asserting shouldStop; none when nobody does
    modelValid @6 :Bool;              # modelV2 alive and valid
    radarValid @7 :Bool;              # radarState alive, valid, without faults and finite
    mpcValid @8 :Bool;                # the lead MPC solved with finite output
    planValid @9 :Bool;               # the model plan has its full 33 finite points
    inputsHealthy @10 :Bool;          # all of the above: acceleration may be commanded
    modelAuthority @11 :Authority;    # why the model has the speed this frame (cruise when it does not)
    modelRetained @12 :Bool;          # the model keeps the speed without an evidence-backed reason this frame
    leadGuardRemaining @13 :Float32;  # s: the closing-lead guard's remaining hold
    leadBrakeRemaining @14 :Float32;  # s: the corroborated lead brake's remaining hold
    recovering @15 :Bool;             # acceleration is being restored on the 1 m/s^3 ramp
    blending @16 :Bool;               # a change of who has the speed is being eased
    guardRecovery @17 :Bool;          # the speed guard has requested a cleared, nonbraking handback
    aFinal @18 :Float32;              # m/s^2: the acceleration sent, after every limiter
    modelRefused @19 :Bool;           # map/junction evidence already caused the arbiter to decline model drag

    struct Candidate {
      kind @0 :Kind;
      accel @1 :Float32;
      shouldStop @2 :Bool;

      enum Kind {
        none @0;
        mpc @1;        # the lead MPC (lead0/lead1, or its free-flow solution)
        cruise @2;     # the cruise acceleration law towards the base target
        model @3;      # the driving model's request (always in with Autospeed, by the arbiter's decision with combined on)
        leadGuard @4;  # the closing-lead acceleration guard
        leadBrake @5;  # the corroborated lead brake outside the urgent envelope
        curve @7;      # curve braking preserved independently of model speed authority
        holdStop @6;   # a held stop (mapped sign until the driver goes, stopped lead close ahead)
      }
    }

    enum Limiter {
      none @0;
      handbackEasing @1;  # the model just left: acceleration rises at the switch jerk
      invalidInputs @2;   # degraded inputs: acceleration capped at zero
      recoveryRamp @3;    # acceleration restored at the switch jerk after a hold, guard or inhibition
    }

    enum Authority {
      cruise @0;        # the model is not in
      autospeed @1;     # combined off, Legacy off: the model is always in
      hard @2;          # forward-collision warning or hard braking request
      standstill @3;
      strictStop @4;    # shouldStop, a plan reaching a standstill, or a kinematic stop within the plan
      mappedControl @5; # a mapped signal/stop/crossing ahead and a request
      lead @6;          # a lead explains the request
      developingStop @7;  # the plan drops substantially and its tail is still falling (bounded)
      request @8;       # an ask (braking, slowing) or ambiguous braking without any of the above
      retained @9;      # kept the speed with no current request
    }
  }

  struct SpeedGuard {
    state @0 :State;
    deficit @1 :Float32;          # m/s below the base target (positive when slower than the target)
    deficitSeconds @2 :Float32;   # s the deficit has exceeded the threshold without an evidence-backed reason
    reasons @3 :List(Reason);     # evidence-backed reasons for the deficit this frame; empty means unexplained
    alert @4 :Bool;               # the persistent "Speed below target" alert is shown
    chime @5 :Bool;               # the alert's chime plays: the first second of an alert episode
    uncertainStop @6 :Bool;       # the model is stopping on its own evidence, uncorroborated by the map or a lead
    recovery @7 :Bool;            # the guard has restored cruise authority in this episode
    episodes @8 :UInt32;          # alert episodes since the planner started
    allowanceRemaining @9 :Float32;  # s of the bounded progress allowance after engage or a target increase
    noMotionSeconds @10 :Float32;    # s since a confirmed go without the truck moving
    sessionNonce @11 :UInt64;        # process identity; disambiguates episodes after plannerd restarts

    uncertainEpisodes @12 :UInt32;  # independent uncertain-stop sound episodes

    enum State {
      idle @0;        # no deficit, or openpilot is not controlling the speed
      explained @1;   # a deficit with an evidence-backed reason
      watching @2;    # an unexplained deficit, inside the time threshold
      recovering @3;  # cruise authority restored; waiting for the speed to recover
      alerting @4;    # an unexplained deficit past the threshold that cannot be recovered
      noMotion @5;    # a confirmed go without motion past its timeout
    }

    enum Reason {
      leadConstraint @0;
      curveCap @1;
      limitTransition @2;
      identifiedControl @3;
      driverAction @4;
      forcedSlowdown @5;
      degradedInputs @6;
      actuatorSaturation @7;
      boundedRecovery @8;
      credibleStop @9;      # the model's own stop evidence: strict, or a bounded developing stop
      standstill @10;
      hold @11;
      progressAllowance @12;
    }
  }

  struct DynamicExperimentalControlDEPRECATED {
    state @0 :DynamicExperimentalControlState;
    enabled @1 :Bool;
    active @2 :Bool;

    enum DynamicExperimentalControlState {
      acc @0;
      blended @1;
    }
  }

  struct SmartCruiseControl {
    vision @0 :Vision;
    map @1 :Map;
    curve @2 :Curve;

    struct Vision {
      state @0 :VisionState;
      vTarget @1 :Float32;
      aTarget @2 :Float32;
      currentLateralAccel @3 :Float32;
      maxPredictedLateralAccel @4 :Float32;
      enabled @5 :Bool;
      active @6 :Bool;
    }

    struct Map {
      state @0 :MapState;
      vTarget @1 :Float32;
      aTarget @2 :Float32;
      enabled @3 :Bool;
      active @4 :Bool;
    }

    # Curve-aware longitudinal: profile + backward-pass feedforward + reactive lateral-load governor.
    struct Curve {
      state @0 :CurveState;
      vTarget @1 :Float32;
      aTarget @2 :Float32;
      latAccelTarget @3 :Float32;    # a_lat_max the feedforward planned to (the "feel"/EPS budget)
      latAccelMeasured @4 :Float32;  # measured lateral load the governor is regulating
      governorActive @5 :Bool;       # reactive governor is trimming speed / fading throttle
      enabled @6 :Bool;
      active @7 :Bool;
    }

    enum CurveState {
      disabled @0; # System disabled or inactive.
      cruise @1;   # No constraining curve ahead.
      slowing @2;  # Decelerating ahead of a curve (feedforward backward pass).
      curve @3;    # Holding the curve speed through the turn.
      governing @4; # Reactive governor trimming to keep lateral load within the steering limit.
    }

    enum VisionState {
      disabled @0; # System disabled or inactive.
      enabled @1; # No predicted substantial turn on vision range.
      entering @2; # A substantial turn is predicted ahead, adapting speed to turn comfort levels.
      turning @3; # Actively turning. Managing acceleration to provide a roll on turn feeling.
      leaving @4; # Road ahead straightens. Start to allow positive acceleration.
      overriding @5; # System overriding with manual control.
    }

    enum MapState {
      disabled @0; # System disabled or inactive.
      enabled @1; # No predicted substantial turn on map range.
      turning @2; # Actively turning. Managing acceleration to provide a roll on turn feeling.
      overriding @3; # System overriding with manual control.
    }
  }

  struct SpeedLimit {
    resolver @0 :Resolver;
    assist @1 :Assist;

    struct Resolver {
      speedLimit @0 :Float32;
      distToSpeedLimit @1 :Float32;
      source @2 :Source;
      speedLimitOffset @3 :Float32;
      speedLimitLast @4 :Float32;
      speedLimitFinal @5 :Float32;
      speedLimitFinalLast @6 :Float32;
      speedLimitValid @7 :Bool;
      speedLimitLastValid @8 :Bool;
    }

    struct Assist {
      state @0 :AssistState;
      enabled @1 :Bool;
      active @2 :Bool;
      vTarget @3 :Float32;
      aTarget @4 :Float32;
      shadow @5 :ShadowDecision; # device-patch sla-shadow: append-only telemetry, never a control input
      heldTarget @6 :Float32; # m/s, last applied target during data loss; independent of forced zero/other caps

      effectiveTargetValid @7 :Bool; # build-4 Assist target (including no-limit selection and retained cap)
      appliedLimit @8 :Float32; # qualified sign, m/s; retained during loss
      stale @9 :Bool; # qualification grace, data loss, or contained subsystem fault
      signConfirmed @10 :Bool; # build-6 opt-in: an exact camera and map agreement holds, the limit plus offset is the effective set speed
      signConfirmedRaise @11 :Bool; # build-6 opt-in: that effective set speed is above the driver's selection

      struct ShadowDecision {
        version @0 :UInt8; # 0: absent; 1: follow-above-set; 2: build-4 selection ceiling
        valid @1 :Bool;
        supported @2 :Bool;
        vTarget @3 :Float32; # m/s, hypothetical planner target with Assist selected
        fresh @4 :Bool; # resolver's current candidate has a usable envelope now
        solutionExpiryMonoTime @5 :UInt64; # last received map producer expiry, ns; 0 if unavailable
        graceDeadlineMonoTime @6 :UInt64; # fixed loss-grace deadline, ns; 0 outside grace
        mayRaise @7 :Bool;
        appliedLimit @8 :Float32; # m/s; 0 when none
        appliedSource @9 :Source;
        lossGrace @10 :Bool;
        lossCap @11 :Bool; # legacy field name: target hold after grace, not a stored-selection cap
        cappedValue @12 :Float32; # legacy name: m/s held target, not a slew/cap; 0 without retention
        manualLock @13 :Bool;
        intent @14 :Intent;
        candidateLimit @15 :Float32; # m/s
        candidateSource @16 :Source;
        holdProgress @17 :Float32; # seconds, clamped to [0, 2]
        fault @18 :Bool;
        state @19 :AssistState;
        slaTarget @20 :Float32; # m/s, C8 cruise source before independent lowering controllers
        faultReason @21 :FaultReason;
        enum FaultReason {
          none @0;
          realC8 @1;
          shadowC8 @2;
          computation @3;
          resyncing @4;
        }

        enum Intent {
          none @0;
          engagementIgnored @1;
          resumeIgnored @2;
          buttonOverride @3;
          selectionOverride @4;
          engagementCeiling @5;
          resumeCeiling @6;
          selectionCeiling @7;
        }
      }
    }

    enum Source {
      none @0;
      car @1;
      map @2;
    }

    enum AssistState {
      disabled @0;
      inactive @1; # No speed limit set or not enabled by parameter.
      preActive @2;
      pending @3; # Awaiting new speed limit.
      adapting @4; # Reducing speed to match new speed limit.
      active @5; # Cruising at speed limit.
    }
  }

  enum LongitudinalPlanSource {
    cruise @0;
    sccVision @1;
    sccMap @2;
    speedLimitAssist @3;
    curveSpeed @4;
  }

  struct E2eAlerts {
    greenLightAlert @0 :Bool;
    leadDepartAlert @1 :Bool;
  }
}

struct OnroadEventSP @0xda96579883444c35 {
  events @0 :List(Event);

  struct Event {
    name @0 :EventName;

    # event types
    enable @1 :Bool;
    noEntry @2 :Bool;
    warning @3 :Bool;   # alerts presented only when  enabled or soft disabling
    userDisable @4 :Bool;
    softDisable @5 :Bool;
    immediateDisable @6 :Bool;
    preEnable @7 :Bool;
    permanent @8 :Bool; # alerts presented regardless of openpilot state
    overrideLateral @10 :Bool;
    overrideLongitudinal @9 :Bool;
  }

  enum EventName {
    lkasEnable @0;
    lkasDisable @1;
    manualSteeringRequired @2;
    manualLongitudinalRequired @3;
    silentLkasEnable @4;
    silentLkasDisable @5;
    silentBrakeHold @6;
    silentWrongGear @7;
    silentReverseGear @8;
    silentDoorOpen @9;
    silentSeatbeltNotLatched @10;
    silentParkBrake @11;
    controlsMismatchLateral @12;
    hyundaiRadarTracksConfirmed @13;
    experimentalModeSwitchedDEPRECATED @14;
    wrongCarModeAlertOnly @15;
    pedalPressedAlertOnly @16;
    laneTurnLeft @17;
    laneTurnRight @18;
    speedLimitPreActive @19;
    speedLimitActive @20;
    speedLimitChanged @21;
    speedLimitPending @22;
    e2eChime @23;
    laneChangeRoadEdge @24;
    bigModelReady @25;
    belowMadsMinEngageSpeed @26;
    rivianAngleDeactivated @27;
    rivianAngleReactivated @28;
    rivianHoldToDeactivate @29;
    rivianHoldToReactivate @30;
    rivianDeactivateTimeout @31;
    rivianActivateTimeout @32;
    rivianDeactivateCanceled @33;
    rivianActivateCanceled @34;
    jetlinkReady @35;
    jetlinkLinkLost @36;
    jetlinkChime @37;
    speedLimitDataLost @38;
    laneChangePaused @39;
    laneChangePausedTakeControl @40;
    laneChangeDataUnavailable @41;
    rivianLateralUnavailable @42;
    speedBelowTarget @43;  # RivPilot speed guard: persistent visual warning (longitudinalPlanSP.speedGuard)
    uncertainStop @44;     # RivPilot: the model is stopping on its own evidence, uncorroborated by the map or a lead
    laneChangePausedQuiet @45;  # RivPilot: the lane-change pause after its initial prompt, as a small persistent indication
  }
}

struct CarParamsSP @0x80ae746ee2596b11 {
  flags @0 :UInt32;        # flags for car specific quirks in sunnypilot
  safetyParam @1 : Int16;  # flags for sunnypilot's custom safety flags
  pcmCruiseSpeed @3 :Bool;
  intelligentCruiseButtonManagementAvailable @4 :Bool;
  enableGasInterceptor @5 :Bool;

  neuralNetworkLateralControl @2 :NeuralNetworkLateralControl;

  struct NeuralNetworkLateralControl {
    model @0 :Model;
    fuzzyFingerprint @1 :Bool;

    struct Model {
      path @0 :Text;
      name @1 :Text;
    }
  }
}

struct CarControlSP @0xa5cd762cd951a455 {
  mads @0 :ModularAssistiveDrivingSystem;
  params @1 :List(Param);
  leadOne @2 :LeadData;
  leadTwo @3 :LeadData;
  intelligentCruiseButtonManagement @4 :IntelligentCruiseButtonManagement;
  laneCentering @5 :LaneCentering;
  laneShaping @6 :LaneShaping;

  struct LaneShaping {
    # RivPilot: the lane-centering and off-track settings in force for controlsd's next control update (it reads
    # Params after each update and publishes after that). The lane-change guard in selfdrived evaluates the target
    # controlsd would steer to on the first resumed frame from these, never from its own read of Params, so the two
    # processes cannot disagree across a settings change. Absent from an older publisher: check presence first.
    centeringEnabled @0 :Bool;
    offset @1 :Float32;           # m, signed, LaneCenteringOffset after its clip
    e2eAuthority @2 :Float32;     # 0-1
    gain @3 :Float32;             # 0-1
    deadband @4 :Float32;         # m
    singleLine @5 :Bool;
    edgeLineDistance @6 :Float32; # m
    laneLineDistance @7 :Float32; # m
    offtrackGain @8 :Float32;     # 0-1, zero when off-track compensation is off or the car is not a Rivian
  }

  struct LaneCentering {
    active @0 :Bool;         # the lane lines passed every gate this frame
    holding @1 :Bool;        # inside the deadband, so deliberately doing nothing
    correction @2 :Float32;  # 1/m, signed, the curvature actually added. positive is to the right
    offset @3 :Float32;      # m, signed, distance off the aim point before the deadband is taken out
    clipped @4 :Bool;        # the raw demand hit MAX_RAW_CORRECTION and was cut back
    singleLine @5 :Bool;     # One-Line Mode is in charge: only one line is trusted and the car is kept clear of it
    lineSide @6 :Int8;       # which side of the car that line is on, signed like correction: +1 right, -1 left, 0 when not in One-Line Mode
  }

  struct Param {
    key @0 :Text;
    type @2 :ParamType;
    value @3 :Data;

    valueDEPRECATED @1 :Text; # The data type change may cause issues with backwards compatibility.
  }

  enum ParamType {
    string @0;
    bool @1;
    int @2;
    float @3;
    time @4;
    json @5;
    bytes @6;
  }
}

struct BackupManagerSP @0xf98d843bfd7004a3 {
  backupStatus @0 :Status;
  restoreStatus @1 :Status;
  backupProgress @2 :Float32;
  restoreProgress @3 :Float32;
  lastError @4 :Text;
  currentBackup @5 :BackupInfo;
  backupHistory @6 :List(BackupInfo);

  enum Status {
    idle @0;
    inProgress @1;
    completed @2;
    failed @3;
  }

  struct Version {
    major @0 :UInt16;
    minor @1 :UInt16;
    patch @2 :UInt16;
    build @3 :UInt16;
    branch @4 :Text;
  }

  struct MetadataEntry {
    key @0 :Text;
    value @1 :Text;
    tags @2 :List(Text);
  }

  struct BackupInfo {
    deviceId @0 :Text;
    version @1 :UInt32;
    config @2 :Text;
    isEncrypted @3 :Bool;
    createdAt @4 :Text;  # ISO timestamp
    updatedAt @5 :Text;  # ISO timestamp
    sunnypilotVersion @6 :Version;
    backupMetadata @7 :List(MetadataEntry);
  }
}

struct CarStateSP @0xb86e6369214c01c8 {
  speedLimit @0 :Float32;
  bsmValid @1 :Bool;
  wheelTouchValid @2 :Bool;
  wheelTouched @3 :Bool;
  # Rivian camera display / instantaneous shadow only. Not an SLA control source.
  rivianCameraLimitValid @4 :Bool;
  rivianCameraLimit @5 :Float32;  # m/s
  rivianCameraShadowCap @6 :Float32;  # hypothetical ceiling, m/s
  rivianCameraMapDisagreement @7 :Float32;  # camera minus map, m/s
  rivianCameraMapValid @8 :Bool;
  rivianCameraFault @9 :Bool;  # build 6: the camera observer is faulted (bad checksum/counter/status, 253-255, timeout); a lapse to "none" is not a fault
  rivianCameraFaultCount @10 :UInt32;  # build 6: fault generation, incremented on every fault event (a 20 Hz reader sees faults over before its sample)
  rivianCameraSession @11 :UInt32;  # build 6: the observer's producer session (random, non-zero, per observer object); 0 = no producer identity
}

struct LiveMapDataSP @0xf416ec09499d9d19 {
  speedLimitValid @0 :Bool;
  speedLimit @1 :Float32;
  speedLimitAheadValid @2 :Bool;
  speedLimitAhead @3 :Float32;
  speedLimitAheadDistance @4 :Float32;
  roadName @5 :Text;
  solutionExpiryMonoTime @6 :UInt64;  # device-patch sla-fresh: CLOCK_MONOTONIC ns until which the solution behind speedLimit is fresh; 0: not fresh
}

struct ModelDataV2SP @0xa1680744031fdb2d {
  laneTurnDirection @0 :TurnDirection;
  leftLaneChangeEdgeBlock @1 :Bool;
  rightLaneChangeEdgeBlock @2 :Bool;
  blendfulCurvature @3 :Float32;
  blendfulTrust @4 :Float32;
  modelCurvature @5 :Float32;
  blendfulGoingAround @6 :Bool;
  blendfulLeftProb @7 :Float32;
  blendfulRightProb @8 :Float32;
  blendfulLaneWidth @9 :Float32;

  enum TurnDirection {
    none @0;
    turnLeft @1;
    turnRight @2;
  }
}

struct GpsLocationSP @0xcb9fd56c7057593a {
  latitude @0 :Float64;
  longitude @1 :Float64;
  speed @2 :Float32;
  bearingDeg @3 :Float32;
  horizontalAccuracy @4 :Float32;  # m
  bearingAccuracyDeg @5 :Float32;
  hasFix @6 :Bool;
  gpsOK @7 :Bool;  # a raw fix arrived in the last 2 s
  fused @8 :Bool;  # false while passing the raw fix through
}

struct CustomReserved11 @0xc2243c65e0340384 {
}

struct CustomReserved12 @0x9ccdc8676701b412 {
}

struct CustomReserved13 @0xcd96dafb67a082d0 {
}

struct CustomReserved14 @0xb057204d7deadf3f {
}

struct CustomReserved15 @0xbd443b539493bc68 {
}

struct CustomReserved16 @0xfc6241ed8877b611 {
}

struct CustomReserved17 @0xa30662f84033036c {
}

struct CustomReserved18 @0xc86a3d38d13eb3ef {
}

struct CustomReserved19 @0xa4f1eb3323f5f582 {
}
