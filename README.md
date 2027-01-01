# VoiceDrone

VoiceDrone previews and runs a takeoff → inward-facing circle → land mission
in PX4/Gazebo x500 simulation. Typed requests and local speech use the same
plan preview and executor. The current mission assumes a clear simulated area.

## Try a mission preview

From the Windows project environment, run:

```powershell
voicedrone-control
```

Enter `mission takeoff to two meters then circle radius five`. Review the plan,
then type `Y` and press Enter to simulate it or use any other answer to skip.
This dry run needs neither PX4 nor a microphone. For installation, see [Setup](documentation/setup.md#set-up-windows).

| Request | Interpreted values |
| --- | --- |
| `mission circle` | 0.5 m takeoff, 0.5 m radius, clockwise |
| `mission circle radius five` | 5 m radius |
| `mission counterclockwise circle radius five` | 5 m radius, counterclockwise |
| `mission circle five meters wide` | 5 m diameter, 2.5 m radius |
| `mission takeoff to two meters then circle radius five` | 2 m takeoff, 5 m radius |

Each mission flies one inward-facing revolution at 1 m/s. A numbered circle
without `radius` specifies a diameter. The center is the measured airborne
position after takeoff settles. A bare `circle` is an individual maneuver
that requires the drone to be airborne and leaves it airborne. Type `help`
for the individual commands.

## Fly in simulation

Start visible Gazebo x500 and route PX4 telemetry to Windows using the
[setup guide](documentation/setup.md#launch-visible-gazebo-x500). Then open
an interactive Windows console and start one controller:

```powershell
voicedrone-control --sitl
voicedrone-voice --sitl --device 1
```

The voice controller starts listening after Enter. Both controllers check
that the vehicle is landed and disarmed and show the whole plan before one
keyboard confirmation. `L` without Enter requests landing during a mission.
Use `exit` at the keyboard prompt or `Q` while the voice controller is listening
to end the session.

One typed and one microphone mission completed in visible Gazebo. The current
scope is simulation with a clear flight area. Person targets, custom action
sequences, video, and obstacle avoidance are unsupported. See the
[verification record](documentation/verification.md#verified-typed-and-spoken-missions)
for measurements and the cases that still need live testing.

## Documentation

- Environment, launch, shutdown, and tests in [Setup](documentation/setup.md).
- Microphone setup, preview, and confirmation in [Voice control](documentation/voice_control.md).
- Current design and mission events in [Architecture](documentation/architecture.md).
- Current priorities and later work in [Roadmap](documentation/roadmap.md).
