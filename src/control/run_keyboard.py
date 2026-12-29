"""Interactive keyboard controller for dry-run and PX4 SITL."""

import argparse
import asyncio
import contextlib
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
import sys
from typing import TYPE_CHECKING

from flight.trajectory import FlightObservation

from .commands import (
    CircleCommand,
    Command,
    ExitCommand,
    HelpCommand,
    LandCommand,
    MIN_DESCENT_CLEARANCE_M,
    MoveCommand,
    MoveDirection,
    StatusCommand,
    TakeoffCommand,
)
from .mission_plan import MissionPlan, build_mission_plan, format_mission_plan
from .mission_request import MissionRequest
from .parser import CommandParseError, parse_operator_input

if TYPE_CHECKING:
    from .session import FlightSession


HELP_TEXT = """Supported commands:
  takeoff
  takeoff 5
  take off to 5 meters
  circle
  circle radius 5
  five-meter circle (5 m diameter, 2.5 m radius)
  circle five meters wide (5 m diameter, 2.5 m radius)
  clockwise circle radius 5
  counterclockwise circle radius 5
  centripetal radius 5
  fixed yaw circle radius 5
  circle side radius 5
  up (default 0.5 m)
  down 0.5 meters
  forward five meters (along current nose heading)
  backward 1 meter
  left (default 0.5 m, relative to current nose heading)
  right 2 meters
  land
  status
  help
  exit

Mission commands (require landed and disarmed):
  mission circle
  mission circle radius five
  mission counterclockwise circle radius five
  mission circle five meters wide
  mission takeoff to one meter then circle radius five
Each mission previews takeoff, circle, and landing before one Y confirmation.
In PX4 SITL, press L during an active maneuver or mission to land immediately."""


MISSION_CONFIRMATION = "Type Y to execute the entire mission, or N to skip: "


class FlightState(str, Enum):
    LANDED = "landed"
    AIRBORNE = "airborne"


@dataclass(frozen=True, slots=True)
class DryRunResult:
    action: str
    completion: str | None = None
    rejected: bool = False
    exit_requested: bool = False


def command_name(command: Command) -> str:
    if isinstance(command, TakeoffCommand):
        return "takeoff"
    if isinstance(command, CircleCommand):
        return "circle"
    if isinstance(command, MoveCommand):
        return command.direction.value
    if isinstance(command, LandCommand):
        return "land"
    if isinstance(command, StatusCommand):
        return "status"
    if isinstance(command, HelpCommand):
        return "help"
    return "exit"


def effective_parameters(command: Command) -> str:
    """Return all values that would affect execution of a command."""

    if isinstance(command, TakeoffCommand):
        return f"altitude={command.altitude_m:.3f} m"
    if isinstance(command, CircleCommand):
        return (
            f"behavior={command.behavior.value}, "
            f"direction={command.direction.value}, "
            f"radius={command.radius_m:.3f} m, "
            f"speed={command.speed_m_s:.3f} m/s, "
            f"angular_velocity={command.angular_velocity_rad_s:.6f} rad/s, "
            f"duration={command.duration_s:.3f} s"
        )
    if isinstance(command, MoveCommand):
        return f"distance={command.distance_m:.3f} m"
    return "none"


class DryRunController:
    """Validate command order while performing no external flight actions."""

    def __init__(self) -> None:
        self.state = FlightState.LANDED
        self.height_m = 0.0

    def execute(self, command: Command) -> DryRunResult:
        if isinstance(command, TakeoffCommand):
            if self.state is FlightState.AIRBORNE:
                return DryRunResult(
                    "takeoff is unavailable while already airborne",
                    rejected=True,
                )
            self.state = FlightState.AIRBORNE
            self.height_m = command.altitude_m
            return DryRunResult(
                f"simulate takeoff to {command.altitude_m:.3f} m",
                "simulated state is airborne; no PX4 action was sent",
            )

        if isinstance(command, CircleCommand):
            if self.state is FlightState.LANDED:
                return DryRunResult(
                    "circle is unavailable while landed",
                    rejected=True,
                )
            return DryRunResult(
                "simulate complete circle and return to its airborne start",
                "simulated state remains airborne; no PX4 action was sent",
            )

        if isinstance(command, MoveCommand):
            if self.state is FlightState.LANDED:
                return DryRunResult(
                    f"{command.direction.value} is unavailable while landed",
                    rejected=True,
                )
            if (command.direction is MoveDirection.DOWN
                    and command.distance_m > self.height_m - MIN_DESCENT_CLEARANCE_M):
                return DryRunResult(
                    f"down {command.distance_m:.3f} m exceeds the available descent "
                    f"from simulated height {self.height_m:.3f} m; use land",
                    rejected=True,
                )
            if command.direction is MoveDirection.UP:
                self.height_m += command.distance_m
            elif command.direction is MoveDirection.DOWN:
                self.height_m -= command.distance_m
            return DryRunResult(
                f"simulate {command.direction.value} {command.distance_m:.3f} m",
                "simulated state remains airborne; no PX4 action was sent",
            )

        if isinstance(command, LandCommand):
            if self.state is FlightState.LANDED:
                return DryRunResult(
                    "land is unavailable while already landed",
                    rejected=True,
                )
            self.state = FlightState.LANDED
            self.height_m = 0.0
            return DryRunResult(
                "simulate landing and disarm",
                "simulated state is landed; no PX4 action was sent",
            )

        if isinstance(command, StatusCommand):
            return DryRunResult(f"dry-run flight state is {self.state.value}")
        if isinstance(command, HelpCommand):
            return DryRunResult(HELP_TEXT)
        if isinstance(command, ExitCommand):
            return DryRunResult(
                "exit dry-run controller",
                "controller closed; no PX4 connection was opened",
                exit_requested=True,
            )
        raise TypeError(f"unsupported structured command: {type(command).__name__}")


def _run_dry_run_mission(
    controller: DryRunController, plan: MissionPlan,
    input_fn: Callable[[str], str], output_fn: Callable[[str], None],
) -> None:
    output_fn(format_mission_plan(plan))
    if controller.state is not FlightState.LANDED:
        output_fn("Mission rejected: simulated vehicle must be landed and disarmed.")
        return
    answer = input_fn("Type Y to simulate the entire mission, or N to skip: ")
    if answer.strip().casefold() != "y":
        output_fn("Mission skipped; no flight action was taken.")
        return

    for step in plan.steps:
        result = controller.execute(step.command)
        if result.rejected:
            output_fn(f"Simulation stopped: {result.action}.")
            return
        output_fn(f"Action: {result.action}")
    output_fn("Simulated mission complete. Vehicle is landed and disarmed. No PX4 action was sent.")


def run_keyboard(
    *,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> int:
    """Run an interactive dry-run loop and return a process exit code."""

    controller = DryRunController()
    output_fn("VoiceDrone keyboard control - DRY RUN")
    output_fn("No PX4 connection will be opened and no flight action will be sent.")
    output_fn("Type 'help' for commands or 'exit' to close.")

    while True:
        try:
            text = input_fn("voicedrone> ")
            command = parse_operator_input(text)
            if isinstance(command, MissionRequest):
                _run_dry_run_mission(controller, build_mission_plan(command), input_fn, output_fn)
                continue
        except CommandParseError as error:
            output_fn(f"Rejected: {error}")
            continue
        except EOFError:
            output_fn("Controller closed: end of input; no PX4 connection was opened.")
            return 0
        except KeyboardInterrupt:
            output_fn("\nController cancelled; no PX4 connection was opened.")
            return 130

        output_fn(f"Parsed command: {command_name(command)}")
        output_fn(f"Effective parameters: {effective_parameters(command)}")
        result = controller.execute(command)
        if result.rejected:
            output_fn(f"Rejected: {result.action}; no flight action was taken.")
        else:
            output_fn(f"Action: {result.action}")
            if result.completion is not None:
                output_fn(f"Complete: {result.completion}.")
        if result.exit_requested:
            return 0


async def run_sitl_keyboard(
    *,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
    key_fn: Callable[[], str | None] | None = None,
) -> int:
    """Run typed commands on one connected SITL flight session."""

    from .session import CommandRejected, FlightSession

    read_key = _console_key if key_fn is None else key_fn
    output_fn("VoiceDrone keyboard control - PX4 SITL")
    async with FlightSession() as session:
        output_fn(f"Telemetry CSV: {session.log.path}")
        output_fn(f"Command record: {session.record_path}")
        output_fn("Type 'help' for commands or 'exit' to land and close.")
        output_fn("During a maneuver or mission, press L without Enter to land immediately.")
        while True:
            try:
                text = await _read_sitl_input(input_fn, "voicedrone> ")
                command = parse_operator_input(text)
                if isinstance(command, MissionRequest):
                    await confirm_sitl_mission(
                        session, build_mission_plan(command, vehicle_id=session.vehicle_id),
                        input_fn=input_fn, output_fn=output_fn, key_fn=read_key,
                    )
                    continue
            except CommandParseError as error:
                output_fn(f"Rejected: {error}")
                session.record_rejection(text, str(error))
                continue
            except EOFError:
                output_fn("End of input; closing session.")
                return 0
            except KeyboardInterrupt:
                output_fn("Cancelled; closing session and landing if airborne.")
                return 130

            output_fn(f"Parsed command: {command_name(command)}")
            output_fn(f"Effective parameters: {effective_parameters(command)}")
            try:
                if isinstance(command, (TakeoffCommand, CircleCommand, MoveCommand)):
                    result = await execute_with_land_hotkey(
                        session, command, output_fn=output_fn, key_fn=read_key,
                    )
                else:
                    result = await session.execute(command)
            except CommandRejected as error:
                output_fn(f"Rejected: {error}; no flight action was taken.")
                continue
            output_fn(f"Complete: {result.message}")
            if result.exit_requested:
                return 0


async def _read_sitl_input(
    input_fn: Callable[[str], str], prompt: str, *, clear_pending: bool = False
) -> str:
    """Keep console input cancellable when the MAVSDK link is lost."""

    if input_fn is not input or sys.platform != "win32" or not sys.stdin.isatty():
        return await asyncio.to_thread(input_fn, prompt)

    import msvcrt

    if clear_pending:
        while msvcrt.kbhit():
            msvcrt.getwch()

    sys.stdout.write(prompt)
    sys.stdout.flush()
    characters: list[str] = []
    while True:
        if msvcrt.kbhit():
            key = msvcrt.getwch()
            if key in ("\r", "\n"):
                sys.stdout.write("\n")
                sys.stdout.flush()
                return "".join(characters)
            if key == "\b":
                if characters:
                    characters.pop()
                    sys.stdout.write("\b \b")
                    sys.stdout.flush()
            elif key in ("\x00", "\xe0"):
                msvcrt.getwch()
            elif key.isprintable():
                characters.append(key)
                sys.stdout.write(key)
                sys.stdout.flush()
        await asyncio.sleep(0.05)


def _console_key() -> str | None:
    """Poll a Windows console without blocking the active flight coroutine."""

    if sys.platform != "win32" or not sys.stdin.isatty():
        return None
    import msvcrt

    if msvcrt.kbhit():
        return msvcrt.getwch()
    return None


def _show_observed_state(
    observed: FlightObservation, output_fn: Callable[[str], None],
) -> None:
    landed = observed.landed_state.value.replace("_", " ") if observed.landed_state else "unknown"
    armed = str(observed.armed).lower() if observed.armed is not None else "unknown"
    output_fn(f"Observed vehicle state: {landed}, armed={armed}, mode={observed.flight_mode or 'unknown'}.")


async def confirm_sitl_mission(
    session: "FlightSession", plan: MissionPlan, *,
    input_fn: Callable[[str], str], output_fn: Callable[[str], None],
    key_fn: Callable[[], str | None],
) -> None:
    """Preview one plan, ask for one confirmation, and report what PX4 observed."""
    from .mission_executor import MissionExecutor

    executor = MissionExecutor(session)
    output_fn(format_mission_plan(plan))
    if input_fn is input and (sys.platform != "win32" or not sys.stdin.isatty()):
        result = await executor.execute(plan, confirmed=False)
        output_fn("Mission skipped. Use an interactive Windows console for confirmation and the L key.")
        _show_observed_state(result.final_state, output_fn)
        return

    try:
        rejection = await executor.check_admission(plan)
        if rejection is not None:
            output_fn(f"Mission rejected: {rejection.reason}.")
            _show_observed_state(rejection.final_state, output_fn)
            return
        answer = await _read_sitl_input(input_fn, MISSION_CONFIRMATION, clear_pending=True)
    except (EOFError, KeyboardInterrupt, asyncio.CancelledError):
        await executor.execute(plan, confirmed=False)
        raise

    def mission_key() -> str | None:
        key = key_fn()
        if key is not None and key.casefold() == "l":
            output_fn("Immediate land requested. Stopping the active mission step.")
        return key

    try:
        result = await executor.execute(
            plan, confirmed=answer.strip().casefold() == "y", key_fn=mission_key,
        )
    except asyncio.CancelledError:
        _show_observed_state(session.observe_vehicle(), output_fn)
        raise

    if result.status == "completed":
        output_fn("Mission completed.")
    elif result.status == "skipped":
        output_fn("Mission skipped; no flight action was taken.")
    else:
        output_fn(f"Mission {result.status}: {result.reason}.")
    if result.landing_error is not None:
        output_fn(f"Landing and disarm could not be confirmed: {result.landing_error}.")
    _show_observed_state(result.final_state, output_fn)


async def execute_with_land_hotkey(
    session: object,
    command: TakeoffCommand | CircleCommand | MoveCommand,
    *,
    output_fn: Callable[[str], None] = print,
    key_fn: Callable[[], str | None] = _console_key,
):
    """Let L interrupt an active trajectory and invoke session landing."""

    flight = asyncio.create_task(session.execute(command))
    try:
        while not flight.done():
            key = key_fn()
            if key is not None and key.casefold() == "l":
                output_fn("Immediate land requested; stopping active maneuver.")
                if hasattr(session, "record_immediate_land"):
                    session.record_immediate_land()
                flight.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await flight
                result = await session.execute(LandCommand())
                return result
            await asyncio.sleep(0.05)
        return await flight
    except BaseException:
        if not flight.done():
            flight.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await flight
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sitl", action="store_true", help="connect to PX4 SITL at UDP 14540"
    )
    args = parser.parse_args()
    try:
        status = asyncio.run(run_sitl_keyboard()) if args.sitl else run_keyboard()
    except asyncio.CancelledError as error:
        print(f"SITL session interrupted: {error}")
        print("Check PX4 SITL status and the command record before another flight.")
        status = 1
    except Exception as error:
        print(f"{'SITL session' if args.sitl else 'Keyboard control'} failed: {error}")
        if args.sitl:
            print("Check PX4 SITL status before another flight.")
        status = 1
    except KeyboardInterrupt:
        print("Cancelled")
        status = 130
    sys.exit(status)


if __name__ == "__main__":
    main()
