# VoiceDrone

VoiceDrone runs a confirmed takeoff → inward-facing circle → land mission in
PX4/Gazebo x500 SITL. Typed requests and local speech use the same parser,
plan preview, and persistent MAVSDK flight session. Individual takeoff, circle,
relative move, and land commands are also available.

## Project status

- [x] WSL2 with Ubuntu 24.04 verified
- [x] WSL network, DNS, HTTPS, Git, and GitHub access verified
- [x] PX4 v1.17.0 and recursive submodules verified
- [x] Gazebo Harmonic and PX4 simulation assets verified
- [x] Windows Python 3.11 and MAVSDK environment verified
- [x] PX4 SITL and the Gazebo x500 verified together
- [x] Windows-to-WSL telemetry verified
- [x] Independent takeoff behavior implemented and flight-tested
- [x] Independent side, centered center-facing (`circle_centripetal`), and
      centered fixed-yaw (`circle`) behaviors implemented and flight-tested
- [x] Takeoff, circle, and runner-controlled landing flight-tested together
- [x] Persistent keyboard control, safe landing, and connection-loss behavior
      tested in PX4 SITL
- [x] Local microphone transcription and confirmed spoken takeoff, circle,
      and land tested in PX4 SITL
- [x] Continuous Silero VAD listening verified with spoken takeoff, circle,
      and land in visible Gazebo SITL
- [x] One confirmed typed circle mission and one confirmed microphone circle
      mission completed in visible Gazebo x500 SITL

See [documentation/setup.md](documentation/setup.md) for the verified toolchain
and [documentation/architecture.md](documentation/architecture.md) for the
coordinate and component design.

The next [roadmap](documentation/roadmap.md) milestone is a small operator UI
built on the existing plan and event records. Simulated perception and adaptive
planning follow in a later milestone.

Python source lives under `src/flight`, `src/control`, and `src/voice`. The
`src/cv` and `src/rl` packages remain placeholders. Tests are under `tests/`.

## Run a circle mission

From the Windows `voicedrone` environment at the repository root, start the dry
run:

```powershell
voicedrone-control
```

Type a request at the prompt. The following phrases work for typed input and
completed microphone transcripts.

| Request | Interpreted values |
| --- | --- |
| `mission circle` | 0.5 m takeoff, 0.5 m radius, clockwise |
| `mission circle radius five` | 5 m radius |
| `mission counterclockwise circle radius five` | 5 m radius, counterclockwise |
| `mission circle five meters wide` | 5 m diameter, 2.5 m radius |
| `mission takeoff to two meters then circle radius five` | 2 m takeoff, 5 m radius |

The defaults are a 0.5 m takeoff, 0.5 m radius, clockwise direction, and one
inward-facing revolution at 1 m/s. A circle number without `radius` is its
diameter. The circle center is measured after takeoff settles and is described
that way in the preview. The plan includes radial entry, orbit closure,
return to center, and landing. A bare `circle` is an individual maneuver that
requires an airborne vehicle and leaves it airborne.
Requests with person targets, extra actions, video, or obstacle avoidance are rejected.

To fly in SITL, first launch the visible x500 and route PX4 telemetry to
Windows. Use an interactive Windows console for confirmation and the landing
key. The launch and routing steps are in [Setup](documentation/setup.md#verified-px4gazebo-launch).

```powershell
voicedrone-control --sitl
voicedrone-voice --sitl --device 1
```

Press Enter once to start the voice listener. Review the original text or
transcript, the ordered steps, and the effective values. Type `Y` or `y` and
press Enter once to authorize the whole plan. Any other answer skips it. A
mission requires fresh telemetry showing landed and disarmed before the prompt
and again after confirmation. In dry run, `Y` only simulates the plan.

Press `L` without Enter to stop an active mission and request landing. Press
`Q` while listening to close the voice session, or type `exit` at the keyboard
controller prompt. The mission record reports the last observed landing and
armed state, with unknown fields if telemetry cannot confirm them.

The two live checks used a 2 m takeoff and 5 m radius in a clear Gazebo world.
Both recorded all three mission steps, touchdown, and disarm. The planner
assumes a clear flight area and has no perception, obstacle avoidance, camera
control, or real hardware support. Live `L` intervention and link loss were
outside these two mission runs. Measured paths, log names, and test instructions
are in [Setup](documentation/setup.md#verified-typed-and-spoken-missions).

Run the full automated suite from the project environment:

```powershell
python -m pytest -q
```

## Individual commands

`circle` and `circle radius 5` point the drone toward the center throughout
the circle; `fixed yaw circle radius 5` holds its starting heading. `up`,
`down`, `forward`, `backward`, `left`, and `right` default to 0.5 m. For example,
`up five meters` and `right 2 meters` select explicit distances. Horizontal
moves use the nose heading measured at the start of each move and hold that
heading. Left and right move sideways relative to the nose.
Down is rejected if its requested distance would leave less than 0.25 m above
the takeoff plane, based on current position telemetry; use `land` for the
final descent. These movements have no obstacle avoidance and are currently
limited to verified Gazebo x500 SITL.

## SITL failsafe

The shared SITL flight session configures and reads back PX4's offboard-loss
(`COM_OBL_RC_ACT=4`) and data-link-loss (`NAV_DLL_ACT=3`) Land actions before
arming. If the link drops during flight, the controller attempts landing,
records when landing cannot be confirmed, and exits. PX4's onboard failsafe
can land independently of the controller.

The live connection-loss check on PX4 v1.17.0/Gazebo x500 succeeded when the
controller's MAVSDK server was stopped while PX4's MAVLink module kept running:
PX4 entered Land mode, descended, and disarmed. This was a separate command
session before the mission milestone. Stopping PX4's MAVLink module
itself is a different test; in this environment that left the vehicle hovering
in Land mode until PX4's flight mode manager was restarted. Keep the PX4
MAVLink module running when testing loss of the controller connection.
