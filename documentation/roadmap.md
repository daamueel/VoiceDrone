# VoiceDrone roadmap

## Destination

VoiceDrone should grow from confirmed voice commands into an inspectable drone
mission system. A user states an objective; the system shows the proposed
route, camera actions, assumptions, and limits; the user confirms it; and the
drone executes while checking its actual state. If the target is lost or the
route becomes unsafe, it should explain the change, hold, replan, or land.

The longer-term destination is a cooperative drone network: aircraft share
observations and divide a specific job, while each aircraft retains its own
collision and lost-link safeguards. A useful first multi-drone demonstration
would be two drones inspecting complementary views or handing off a tracked
subject. A large, tightly synchronized swarm is not the starting product.

Voice planning and basic fleet management already exist commercially. The
contribution to pursue is a measurable improvement in safety, continuity, or
the quality of a specific customer's result, rather than voice control or a
second aircraft by themselves. For context, see [DJI FlightHub 2 Copilot](https://fh.dji.com/user-manual/en/copilot-assistant/copilot-remote-control.html)
and its [multi-drone relay feature](https://fh.dji.com/user-manual/en/real-time-project-information/relay-task.html).

## Completed foundation

- [x] Verify Windows/WSL2, PX4, Gazebo, MAVSDK, telemetry, and the x500 SITL.
- [x] Implement deterministic takeoff, inward-facing and fixed-yaw circles,
      relative movements, and landing with one PX4 adapter.
- [x] Share a validated parser and persistent flight session across keyboard
      and local speech input.
- [x] Add continuous Silero VAD listening, phrase-level transcription, Y/N
      confirmation, logs, immediate landing, and link-loss handling.
- [x] Fly the spoken takeoff, circle, and land sequence in visible Gazebo.

The later relative movements have automated and dry-run checks, but have not
yet been flight-tested in live Gazebo. The current `circle` centers on the
vehicle's airborne starting position; it cannot yet locate or circle a person.
The current x500 setup has no camera workflow or obstacle-aware planner.

## Milestone 2 — single-drone mission planning in SITL (next)

Build a deterministic `MissionRequest` → `MissionPlan` → `MissionExecutor`
pipeline on top of the existing commands and flight session. One confirmed
request should be able to produce a complete takeoff → maneuver → land plan
from either keyboard text or a completed speech transcript. Start with the
existing circle behavior, whose known center is the measured airborne start
in the flat Gazebo world. Preview the entire step order and effective values
before execution, including where the
circle is centered and whether the drone remains airborne between steps.

The executor should check measured state before every step, record planned and
actual outcomes, and use the existing immediate-land and connection-loss
safeguards. Rejection or interruption must have an explicit final vehicle
state. Keep individual commands usable. Do not claim to understand `me`,
follow a car, record video, or avoid obstacles until those capabilities exist.

The first proof is a complete, user-confirmed mission in Gazebo plus tests for
invalid requests, wrong starting state, cancellation, and a failed step. This
milestone establishes the plan format and event stream that the UI and later
perception components will use.

## Milestone 3 — small operator UI in this repository

After the mission format is stable, add a focused UI for testing and oversight:
transcript, parsed request, full plan, confirmation, measured vehicle state,
current step, route/progress, event log, and a prominent direct stop/land
control. Keep the CLI as an alternative. Build on the same controller and
events; do not fork a separate autonomous-voice repository or start with a
polished fleet dashboard.

## Milestone 4 — single-drone perception and adaptive planning

Introduce a simulated camera and a known or simulated subject. Estimate the
subject's position and tracking uncertainty, then test moving-target and
occlusion cases. Add obstacle data, route constraints, and a planner that can
change viewpoints, hold, replan, or land when evidence is inadequate. Compare
each addition with deterministic baseline missions. Computer vision and
conventional planning come before any optional reinforcement learning.

This milestone is complete when one drone can finish a measurable mission,
report why it changed course, and handle at least one target-loss or blocked-
route case safely. It need not solve every real-world scenario before
multi-drone work begins.

## Milestone 5 — two-drone cooperative mission

Use one shared task with explicit vehicle IDs, separate flight sessions, a
shared mission state, assignment of work, and local safeguards on each drone.
Start with complementary inspection views or a tracked-subject handoff. Test
one drone's link loss, delayed state sharing, low battery, and conflicting
target observations. Compare two drones with one on coverage, missed footage,
interruptions, mission time, and cost per useful result. Scale further only
when the extra aircraft improves a real workflow.

## Research and commercial opportunities

These are candidate directions, not claims about any manufacturer's private
roadmap. Choose a specific user and compare against existing products before
calling one a commercial opportunity.

1. **Safety under uncertainty:** a mission monitor knows when speech,
   position, target identity, obstacle coverage, or link state is too uncertain
   to continue. Example: two similar people are visible, so `circle me` waits
   for a clear identity instead of picking one. Measure unsafe continuations,
   unnecessary stops, and recovery time.
2. **Tracking through occlusion:** preserve a person's or vehicle's identity
   through brief visual loss without following the wrong target. Example: a
   car passes behind trees; reacquire it only when the evidence is strong
   enough. Measure identity switches, time without a view, and safe holds.
3. **Inspection that proves data quality:** detect missing, blurry, or hidden
   views during the mission and revisit them. Example: a bridge support was
   obscured, so the drone takes another view before reporting completion.
   Measure usable coverage, repeat visits, and cost per accepted inspection.
4. **Thin-obstacle detection:** improve sensing and avoidance of wires and
   other hard-to-see hazards. Example: detect a cable in an inspection route.
   Measure detection range, false alarms, and avoided collisions across
   lighting and backgrounds. This likely needs additional sensors and hardware.
5. **Coordinated handoffs:** transfer observation or inspection between drones
   without losing the target or creating a coverage gap. Example: a fresh
   drone identifies the same vehicle before the low-battery drone returns.
   Basic relay already exists; demonstrate a specific improvement.

The hive-mind destination combines several of these: shared observations,
task assignment, continuity, and local safety. Its commercial value depends
on showing that several drones outperform one for a particular job. Possible
first customers are inspection or other repeatable data-collection operators;
validate that assumption with users rather than treating it as established.

## Boundaries and evaluation

- Keep real-hardware support out of scope until simulation safety criteria and
  the relevant operating requirements are defined and tested.
- Keep mission planning, PX4 execution, perception, and UI behind separate
  interfaces so the same plan can be simulated and inspected.
- Evaluate mission success and safety separately. Log the request, plan,
  confirmation, telemetry, interventions, and final vehicle state; do not
  treat a visually appealing demo as proof of reliability.
- Consider ROS 2 integration when perception or multi-vehicle coordination
  needs it. Do not build on PX4's withdrawn Path Planning Interface; PX4 now
  documents its [ROS 2 Control Interface](https://docs.px4.io/main/en/ros2/px4_ros2_control_interface)
  for external modes and executors.
