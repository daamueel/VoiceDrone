"""One persistent PX4 SITL connection for sequential structured commands."""

import asyncio
import contextlib
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import time

from flight.circle import Circle
from flight.circle_centripetal import CircleCentripetal
from flight.circle_side import CircleSide
from flight.linear_move import LinearMove
from flight.px4_offboard_adapter import PX4OffboardAdapter
from flight.run_sitl import (
    align_circle_side_yaw,
    execute_centered_circle_behavior,
    execute_circle,
    execute_takeoff,
)
from flight.sitl_log import SitlLogger
from flight.takeoff import Takeoff
from flight.trajectory import FlightObservation, LandedState, TrajectoryPoint, VehicleState

from .commands import (
    CircleBehavior,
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
from .mission_plan import DEFAULT_VEHICLE_ID


SITL_CONNECTION = "udpin://0.0.0.0:14540"
LANDING_TIMEOUT_S = 30.0


class CommandRejected(ValueError):
    """A valid command is incompatible with the observed flight state."""


@dataclass(frozen=True)
class FlightResult:
    message: str
    exit_requested: bool = False


class FlightSession:
    """Own the connection, telemetry log, action order, and emergency cleanup."""

    vehicle_id = DEFAULT_VEHICLE_ID

    def __init__(
        self,
        *,
        adapter: PX4OffboardAdapter | None = None,
        directory: Path = Path("logs"),
        input_type: str = "keyboard",
    ) -> None:
        if input_type not in {"keyboard", "voice"}:
            raise ValueError("unsupported input type")
        self.adapter = adapter or PX4OffboardAdapter(SITL_CONNECTION)
        self.directory = directory
        self.input_type = input_type
        self.log: SitlLogger | None = None
        self.record = None
        self.record_path: Path | None = None
        self.connected = False
        self.connection_lost = False
        self._sitl_verified = False
        self._arm_requested = False
        self.command: TrajectoryPoint | None = None
        self.ground_down_m: float | None = None
        self._connection_task: asyncio.Task[None] | None = None
        self._landing_task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> "FlightSession":
        self.directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        self.record_path = self.directory / f"control_{stamp}_{self.input_type}.jsonl"
        self.record = self.record_path.open("w", encoding="utf-8")
        self.log = SitlLogger(f"control_{stamp}", directory=self.directory)
        try:
            await self.adapter.connect()
            self.connected = True
            await self.adapter.wait_until_ready()
            ground = self.adapter.state()
            if ground.armed:
                raise RuntimeError("SITL vehicle is already armed at session start")
            self.ground_down_m = ground.down_m
            await self.adapter.verify_sitl()
            self._record("sitl_verified", airframe=4001, gazebo_bridge=True)
            await self.adapter.configure_link_loss_failsafe()
            self._record("failsafe_configured", offboard_loss="land", data_link_loss="land")
            self._sitl_verified = True
            self._record("connected")
            if hasattr(self.adapter, "wait_until_disconnected"):
                owner = asyncio.current_task()

                async def watch_connection() -> None:
                    try:
                        await self.adapter.wait_until_disconnected()
                    except Exception as error:
                        self._record("connection_watch_failed", error=repr(error))
                    self.connection_lost = True
                    self._record("disconnected")
                    if owner is not None:
                        owner.cancel("PX4 SITL connection lost")

                self._connection_task = asyncio.create_task(watch_connection())
            return self
        except BaseException:
            await self.close()
            raise

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    def _record(self, event: str, **details: object) -> None:
        if self.record is not None:
            self.record.write(json.dumps({
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "event": event,
                **details,
            }, allow_nan=False) + "\n")
            self.record.flush()

    def record_rejection(self, text: str, reason: str) -> None:
        self._record("rejected", text=text, reason=reason)

    def record_immediate_land(self) -> None:
        self._record("immediate_land_requested")

    def record_voice_transcript(self, text: str) -> None:
        self._record("voice_transcript", text=text)

    def record_voice_confirmation(self, accepted: bool) -> None:
        self._record("voice_confirmation", accepted=accepted)

    def record_mission_event(self, event: str, **details: object) -> None:
        self._record(event, input_type=self.input_type, **details)

    @property
    def arm_requested(self) -> bool:
        """An arm request may have reached PX4 even if its caller was cancelled."""
        return self._arm_requested

    def observe_vehicle(self, *, since: float = 0.0) -> FlightObservation:
        if not self.connected or self.connection_lost:
            return FlightObservation()
        return self.adapter.observation(since=since)

    async def refresh_observation(self, *, require_reference: bool) -> FlightObservation:
        if not self.connected or self.connection_lost:
            return FlightObservation()
        observed = await self.adapter.next_observation(require_reference=require_reference)
        return FlightObservation() if self.connection_lost else observed

    def _is_airborne(self) -> bool:
        return (
            self._arm_requested
            or self.adapter.state().armed
            or self.observe_vehicle().landed_state in (
                LandedState.IN_AIR, LandedState.TAKING_OFF, LandedState.LANDING,
            )
        )

    async def execute(
        self, command: Command, *, reference: VehicleState | None = None,
    ) -> FlightResult:
        self._record("requested", command=type(command).__name__, parameters=asdict(command))
        try:
            if isinstance(command, TakeoffCommand):
                if self._is_airborne():
                    raise CommandRejected("takeoff is unavailable while already airborne")
                result = await self._takeoff(command, reference)
            elif isinstance(command, CircleCommand):
                if not self._is_airborne():
                    raise CommandRejected("circle is unavailable while landed")
                result = await self._circle(command, reference)
            elif isinstance(command, MoveCommand):
                if not self._is_airborne():
                    raise CommandRejected(f"{command.direction.value} is unavailable while landed")
                result = await self._move(command)
            elif isinstance(command, LandCommand):
                if not self._is_airborne():
                    raise CommandRejected("land is unavailable while already landed")
                await self.land_if_needed()
                if not self.observe_vehicle().landed_and_disarmed:
                    raise RuntimeError("landing and disarm could not be confirmed")
                result = FlightResult("landing complete: vehicle disarmed")
            elif isinstance(command, StatusCommand):
                state = self.adapter.state()
                result = FlightResult(
                    f"state={'airborne' if self._is_airborne() else 'landed'}, "
                    f"armed={state.armed}, mode={state.flight_mode}, "
                    f"N/E/D=({state.north_m:.3f}, {state.east_m:.3f}, "
                    f"{state.down_m:.3f}) m"
                )
            elif isinstance(command, HelpCommand):
                from .run_keyboard import HELP_TEXT
                result = FlightResult(HELP_TEXT)
            elif isinstance(command, ExitCommand):
                result = FlightResult("exit requested", exit_requested=True)
            else:
                raise TypeError(f"unsupported command: {type(command).__name__}")
        except CommandRejected as error:
            self._record("rejected", reason=str(error))
            raise
        except asyncio.CancelledError:
            self._record("interrupted", command=type(command).__name__)
            raise
        except BaseException as error:
            self._record("failed", error=repr(error))
            raise
        self._record("completed", message=result.message)
        return result

    async def _takeoff(
        self, command: TakeoffCommand, observed_reference: VehicleState | None,
    ) -> FlightResult:
        assert self.log is not None
        behavior = Takeoff(target_altitude=command.altitude_m)
        reference = observed_reference if observed_reference is not None else self.adapter.state()
        self.ground_down_m = reference.down_m
        self.command = behavior.point_at(0.0, reference)
        await self.adapter.send(self.command)
        if observed_reference is not None:
            current = self.observe_vehicle()
            if not current.landed_and_disarmed or current.reference is None:
                raise CommandRejected("vehicle state changed before mission arming")
        self._landing_task = None
        self._arm_requested = True
        await self.adapter.arm()
        await self.adapter.start_offboard()
        self.command = await execute_takeoff(
            self.adapter, self.log, behavior, reference, 1.0, 15.0
        )
        return FlightResult(f"takeoff settled at {command.altitude_m:.3f} m")

    async def _circle(
        self, command: CircleCommand, observed_reference: VehicleState | None,
    ) -> FlightResult:
        assert self.log is not None
        options = dict(
            radius=command.radius_m,
            speed=command.speed_m_s,
            angular_velocity=command.angular_velocity_rad_s,
        )
        reference = observed_reference if observed_reference is not None else self.adapter.state()
        if command.behavior is CircleBehavior.SIDE:
            behavior = CircleSide(**options)
            self.command = behavior.point_at(0.0, reference)
            await self.adapter.send(self.command)
            await align_circle_side_yaw(self.adapter, self.log, self.command)
            self.command = await execute_circle(
                self.adapter, self.log, behavior, reference, "Side circle", 15.0
            )
        else:
            cls = (
                CircleCentripetal
                if command.behavior is CircleBehavior.CENTRIPETAL
                else Circle
            )
            behavior = cls(**options)
            self.command = behavior.entry_point_at(0.0, reference)
            await self.adapter.send(self.command)
            self.command = await execute_centered_circle_behavior(
                self.adapter, self.log, behavior, reference,
                command.behavior.value, 15.0, 15.0, 15.0,
            )
        return FlightResult(f"{command.behavior.value} complete; vehicle remains airborne")

    async def _move(self, command: MoveCommand) -> FlightResult:
        assert self.log is not None
        reference = self.adapter.state()
        if not reference.armed:
            raise CommandRejected("move is unavailable while vehicle is disarmed")
        if not all(math.isfinite(value) for value in (
            reference.north_m, reference.east_m, reference.down_m, reference.yaw_rad
        )):
            raise CommandRejected("move requires valid position and heading telemetry")

        distance = command.distance_m
        north = east = down = 0.0
        if command.direction is MoveDirection.UP:
            down = -distance
        elif command.direction is MoveDirection.DOWN:
            if self.ground_down_m is None or not math.isfinite(self.ground_down_m):
                raise CommandRejected("ground height is unavailable")
            height = self.ground_down_m - reference.down_m
            # Offboard descent must stop above the takeoff plane; use land
            # for the final descent and disarm.
            if not math.isfinite(height) or distance > height - MIN_DESCENT_CLEARANCE_M:
                raise CommandRejected(
                    f"down {distance:.3f} m exceeds the available descent "
                    f"from measured height {height:.3f} m; use land"
                )
            down = distance
        elif command.direction in (MoveDirection.FORWARD, MoveDirection.BACKWARD):
            sign = 1.0 if command.direction is MoveDirection.FORWARD else -1.0
            north = sign * distance * math.cos(reference.yaw_rad)
            east = sign * distance * math.sin(reference.yaw_rad)
        elif command.direction in (MoveDirection.LEFT, MoveDirection.RIGHT):
            sign = 1.0 if command.direction is MoveDirection.RIGHT else -1.0
            north = -sign * distance * math.sin(reference.yaw_rad)
            east = sign * distance * math.cos(reference.yaw_rad)
        else:
            raise TypeError(f"unsupported move direction: {command.direction}")

        behavior = LinearMove(north, east, down)
        started = time.monotonic()
        settled_since: float | None = None
        while True:
            elapsed = time.monotonic() - started
            self.command = behavior.point_at(elapsed, reference)
            await self.adapter.send(self.command)
            measured = self.adapter.state()
            self.log.write(elapsed, command.direction.value, self.command, measured)
            if elapsed >= behavior.duration and behavior.is_settled(reference, measured):
                settled_since = time.monotonic() if settled_since is None else settled_since
                if time.monotonic() - settled_since >= 0.5:
                    return FlightResult(
                        f"{command.direction.value} {distance:.3f} m complete; "
                        "vehicle remains airborne"
                    )
            else:
                settled_since = None
            if elapsed > behavior.duration + 15.0:
                raise TimeoutError(f"{command.direction.value} did not settle")
            await asyncio.sleep(0.05)

    async def land_if_needed(self, *, wait_through_cancellation: bool = False) -> None:
        """Share one landing attempt per flight across normal landing and cleanup."""
        if self._landing_task is None and self._sitl_verified and self._is_airborne():
            self._landing_task = asyncio.create_task(self._land())
        landing = self._landing_task
        if landing is None:
            return
        while not landing.done():
            try:
                await asyncio.shield(landing)
            except asyncio.CancelledError:
                if not wait_through_cancellation:
                    raise
        landing.result()

    async def _land(self) -> None:
        assert self.log is not None
        try:
            current = self.observe_vehicle()
            already_landing = (
                current.landed_state is LandedState.LANDING or current.flight_mode == "LAND"
            )
            stop_error = None
            if not already_landing:
                try:
                    await asyncio.wait_for(self.adapter.stop_offboard(), timeout=3.0)
                except Exception as error:
                    stop_error = error
            started = time.monotonic()
            if not already_landing:
                try:
                    await asyncio.wait_for(self.adapter.land(), timeout=5.0)
                finally:
                    if stop_error is not None:
                        self._record("stop_offboard_failed", error=repr(stop_error))
            while True:
                elapsed = time.monotonic() - started
                if self.command is not None:
                    self.log.write(elapsed, "landing", self.command, self.adapter.state())
                if self.connection_lost:
                    raise ConnectionError("PX4 SITL connection lost during landing")
                if self.observe_vehicle(since=started).landed_and_disarmed:
                    self._arm_requested = False
                    return
                if elapsed > LANDING_TIMEOUT_S:
                    raise TimeoutError(
                        f"landing and disarm were not observed within {LANDING_TIMEOUT_S:g} seconds"
                    )
                await asyncio.sleep(0.1)
        except Exception as error:
            self._record("landing_unconfirmed", reason=str(error))
            raise

    async def close(self) -> None:
        try:
            if self.connected and self._sitl_verified:
                cleanup_started_landing = self._landing_task is None and self._is_airborne()
                try:
                    try:
                        if cleanup_started_landing:
                            self._record("cleanup_landing")
                    finally:
                        await self.land_if_needed(wait_through_cancellation=True)
                except Exception as error:
                    self._record("cleanup_failed", error=repr(error))
                    if cleanup_started_landing and not self.connection_lost:
                        raise
        finally:
            if self._connection_task is not None:
                self._connection_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await self._connection_task
                self._connection_task = None
            try:
                await self.adapter.close()
            finally:
                self.connected = False
                if self.log is not None:
                    self.log.close()
                    self.log = None
                if self.record is not None:
                    self.record.close()
                    self.record = None
