# VoiceDrone architecture

## Milestone 1 boundary

Trajectory generation is pure Python. It accepts explicit trajectory time and
state and returns setpoints without importing PX4, MAVSDK, Gazebo, threading,
or wall-clock APIs. This keeps takeoff, circle geometry, completion, and frame
conversions deterministic and unit-testable.

A single PX4/MAVSDK adapter translates trajectory setpoints into offboard
commands and exposes measured vehicle state. The SITL runner owns connection,
arming, action order, logging, error handling, and safe shutdown. In particular:

- `Takeoff` climbs but does not select a later maneuver.
- `CircleSide`, `CircleCentripetal`, and `Circle` assume the vehicle is airborne
  and never take off or land.
- Landing is an explicit runner action.

The user-facing command layer maps a generic `circle` to the centered,
inward-facing `CircleCentripetal`. Explicit `fixed yaw circle` selects the
centered, fixed-heading `Circle`; `circle side` selects `CircleSide`. A generic
takeoff targets 0.5 m above the measured starting height. A generic circle
uses a 0.5 m radius and 1 m/s tangential speed. Numbered circle phrases without
the word `radius` supply a diameter; the parser divides it by two before
creating a command.

The implementation uses these small components:

- `src/flight/trajectory.py`: PX4-independent trajectory and measured-state
  data types.
- `src/flight/takeoff.py`: deterministic takeoff generation and completion.
- `src/flight/circle_side.py`: circle with the airborne start on its
  circumference.
- `src/flight/circle_centripetal.py`: radial entry followed by a center-facing
  circle centered on the airborne start.
- `src/flight/circle.py`: the same centered path while holding starting yaw.
- `src/flight/linear_move.py`: straight relative movement from fresh measured
  position and yaw.
- `src/flight/px4_offboard_adapter.py`: the only MAVSDK/PX4 import boundary.
- `src/flight/run_sitl.py`: wall-clock execution, action ordering, landing,
  and cleanup.
- `src/flight/sitl_log.py` and `src/flight/analyze_sitl.py`: CSV capture and
  analysis.
- `src/control/commands.py` and `src/control/parser.py`: validated user-facing
  commands and deterministic text parsing.
- `src/control/session.py` and `src/control/run_keyboard.py`: persistent SITL
  command execution, keyboard control, landing hotkey, and safe cleanup.
- `src/voice/continuous.py`, `src/voice/recognizer.py`, and
  `src/voice/run_voice.py`: streaming speech detection, phrase-level local
  transcription, and the confirmed voice interface.
- `src/cv` and `src/rl`: importable placeholders for later work.

## Mission boundary

1. `control.parser.parse_operator_input` uses the normalized `mission` prefix
   to select the mission grammar. `MissionRequest` in `mission_request.py`
   preserves the input text and holds validated takeoff and circle commands.
2. `mission_plan.py` constructs an immutable `MissionPlan` with ordered
   takeoff, centered inward-facing circle, and land commands. Each step names
   its required starting and expected ending state. The plan also names the
   vehicle (`sitl-x500` for the current session) and gives the circle center
   reference. Formatting uses the same effective parameters as execution.
   Parsing and planning have no simulator or microphone dependencies.
3. The keyboard and microphone interfaces use `confirm_sitl_mission` from
   `run_keyboard.py`. It shows the original request or transcript and the
   whole plan, checks the starting state, then asks for one keyboard
   confirmation. The keyboard dry run uses simulated state and the same plan.
4. `MissionExecutor` in `mission_executor.py` checks that the confirmed plan
   still matches the request and vehicle. It checks fresh observations before
   each step and runs the existing commands through one `FlightSession`. The
   takeoff step also checks ground and armed state again before arming. The
   circle requires armed, airborne, and Offboard state. Its center is the
   measured NED position after takeoff settles, and that same position is
   recorded when the circle starts.

The adapter tracks armed, landed, flight mode, position, and heading telemetry
separately. Mission checks wait briefly for new observations and treat missing
or stale fields as unknown. `FlightSession` coordinates one landing attempt
per flight across normal landing, an `L` intervention, mission failure,
cancellation, and shutdown. Landing completes when PX4 reports on ground and
disarmed. Link loss keeps the onboard PX4 failsafe in effect and leaves the
final observed state unknown where telemetry is unavailable. An admission
rejection leaves the existing flight state alone.

The single vehicle ID and mission event format give the future operator UI a
way to display the plan and observed progress. See the [roadmap](roadmap.md)
for perception and adaptive planning.

## Local frame conventions

Flight trajectories use PX4 local NED coordinates:

- `N` is north in metres.
- `E` is east in metres.
- `D` is down in metres, so climbing produces a more negative `D` value.
- The local position origin is PX4's estimator origin. Behaviors store the
  measured starting position as their operational reference rather than
  assuming it is exactly `(0, 0, 0)`.
- `Takeoff(target_altitude=5.0)` targets approximately 5 m above its measured
  starting reference altitude: `target_down = start_down - 5.0`.
- Yaw is in radians about the down axis, increasing clockwise when viewed from
  above: north is `0`, east is `+pi/2`.
- Yaw rate uses radians per second with the same positive-clockwise convention.

`Takeoff.is_complete` remains a pure geometric tolerance check. The runner's
handoff is stricter: nominal trajectory time must have elapsed, PX4 must have
reported valid local position before flight, measured altitude must remain
within 0.25 m, and absolute vertical speed must remain at or below 0.2 m/s for
one continuous second. Circle setup takeoff uses the same settling criteria.

Any NED velocity converted to body FRD uses forward, right, down axes and the
vehicle's measured yaw. The conversion will be unit-tested at headings
`0`, `+pi/2`, `-pi/2`, and `pi`.

## Circle definition and safe entry

For circle centre `(Nc, Ec)`, radius `R`, phase `phase`, and trajectory time
`t`:

```text
theta = phase + angular_velocity * t
N = Nc + R * cos(theta)
E = Ec + R * sin(theta)
```

Positive angular velocity is clockwise when viewed from above; negative is
counter-clockwise. Tangential speed magnitude is
`abs(angular_velocity) * radius`.

`CircleSide(radius=5.0)`, `CircleCentripetal(radius=5.0)`, and
`Circle(radius=5.0)` default to 1 m/s tangential speed, derive angular
velocity as `speed / radius`, and default to one revolution with duration
`2*pi/abs(angular_velocity)`. Explicit angular velocity and duration are
allowed subject to validation of invalid or conflicting inputs.

`CircleSide` initializes with the measured airborne position on its
circumference. For a selected phase, its centre is:

```text
Nc = start_N - R * cos(phase)
Ec = start_E - R * sin(phase)
```

Therefore, its first circular setpoint equals the measured start exactly. The
default phase is zero, so the centre is `radius` metres south of the start and
positive angular velocity initially moves east. The runner aligns yaw while
holding that first position before starting circular-motion time.

Both centered behaviors store the measured airborne start as their centre. The
entry point is behind the initial heading, using `phase = initial_yaw - pi`.
The vehicle moves radially backward to the circumference while holding initial
yaw, so its nose faces the centre. Entry time and settling are separate from
circular-motion duration. The entry endpoint and first circle setpoint have
identical position and yaw.

All circular segments hold starting altitude. `CircleSide` and
`CircleCentripetal` command inward yaw:

```text
yaw = atan2(Ec - E, Nc - N)
yaw_rate = angular_velocity
```

`Circle` instead holds the measured starting yaw throughout entry and circular
motion, with commanded yaw rate zero. For the centered behaviors, radial entry
is aligned behind that yaw, so both start their circular segment at the same
position without a setpoint jump. The physical vehicle follows with finite
controller tracking error. PX4 receives position/yaw setpoints; logged analytic
velocity and yaw rate are not sent as feed-forward.

After a centered circle closes and settles on its circumference, the runner
uses a deterministic radial return that retraces the entry to the original
airborne center. It waits until horizontal position error is at most 0.15 m and
horizontal speed is at most 0.2 m/s for 0.5 s, then invokes the separate PX4
landing action. Return time is separate from circle duration. `CircleSide`
does not have this return because its airborne start is already on the
circumference.

The verified side circle uses radius 10 m and angular velocity 0.1 rad/s. The
verified centered circles use radius 5 m and angular velocity 0.2 rad/s. All
use 1 m/s tangential speed and one commanded revolution. After the revolution,
the runner holds its final setpoint until measured endpoint error is at most
0.15 m and horizontal speed at most 0.2 m/s for 0.5 s. This closure time is
separate from circular-motion duration. The earlier centered-circle run had a
1.06 m measured start/end gap because it landed immediately at commanded
completion; its commanded path was a full circle.

## Shared command interfaces

`flight.run_sitl` is the typed, validated behavior interface. Its command
registry currently dispatches `takeoff`, `circle_side`, `circle_centripetal`,
`circle`, and `takeoff_circle_land`. The combined runner executes the same
independent `Takeoff` and centered-circle behavior objects in one offboard
session. It takes a fresh measured state after takeoff has settled and uses it
as the circle's airborne center, so the first entry setpoint equals the
vehicle's current position. The circle still neither takes off nor lands. Once
circle closure and radial return have settled, the runner invokes landing as a
separate action.

For individual keyboard commands and voice transcripts,
`control.parser.parse_operator_input` uses the same parsing rules as
`parse_command`. It produces `TakeoffCommand`, `CircleCommand`, `MoveCommand`,
`LandCommand`, and non-flight commands with validated values.
`FlightSession` owns one MAVSDK connection, enforces landed/airborne command
order, records command events, and attempts landing on cancellation, failure,
disconnect, or exit. Spoken commands require a keyboard `Y` confirmation
after the transcript and complete interpreted action are displayed. Unknown
or unconfirmed speech never reaches `FlightSession.execute`.

The voice controller keeps one microphone stream open after Enter. Silero VAD
scores 32 ms audio chunks, retains 0.32 s of pre-roll, and closes an utterance
after 0.72 s of silence. Only then does the local CPU `small.en` Whisper model
transcribe the whole phrase. The parser sees only complete transcripts; the
microphone discards audio during transcription, confirmation, and execution.
No application-level ASR confidence cutoff is used. `Q` stops listening, and
`L` remains the immediate land key during a maneuver or mission. Audio stays
in memory and is discarded after transcription. The microphone starts the
next listening window with an empty buffer.

A separate SITL session manager can later launch PX4/Gazebo in WSL, wait for a
ready state, configure the Windows MAVLink route, execute one or more registry
commands, require landing and disarm, and shut the simulator down. Process
orchestration remains separate from trajectory generation and flight safety.

## Telemetry artifacts

SITL runs write generated artifacts under `logs/`. The trajectory CSV and
path plot share a filename stem. Interactive sessions also write a command
record with the input type in its name.

```text
sitl_<UTC-timestamp>_<test>.csv
sitl_<UTC-timestamp>_<test>_ne.png
control_<UTC-timestamp>_<keyboard-or-voice>.jsonl
```

The CSV contains commanded and measured NED position and velocity, yaw, yaw
rate, timestamps, flight mode, and armed state. The plot separates radial
entry, orbit, endpoint hold, return, and landing. Mission JSONL events carry a
mission ID and vehicle ID. They record the source text and artifact paths,
plan and effective parameters, confirmation, observed step boundaries,
measured circle center, errors and interventions, and final observed state.
Missing final values appear as `null`. Generated logs and plots are ignored by Git.
