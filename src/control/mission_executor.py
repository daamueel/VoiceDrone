"""Execute a confirmed mission through one persistent SITL flight session."""

import asyncio
from collections.abc import Callable, Coroutine
import contextlib
from dataclasses import asdict, dataclass
from uuid import uuid4

from flight.trajectory import FlightObservation, LandedState

from .commands import CircleCommand, LandCommand
from .mission_plan import MissionPlan, MissionState, build_mission_plan
from .parser import parse_mission_request
from .session import CommandRejected, FlightSession


@dataclass(frozen=True, slots=True)
class MissionResult:
    status: str
    final_state: FlightObservation
    reason: str | None = None
    landing_error: str | None = None


class _ImmediateLand(Exception):
    pass


def _record_state(observed: FlightObservation) -> dict[str, object]:
    return {
        "armed": observed.armed,
        "landed_state": observed.landed_state,
        "flight_mode": observed.flight_mode,
    }


def _matches(expected: MissionState, observed: FlightObservation) -> bool:
    if expected is MissionState.LANDED_DISARMED:
        return observed.landed_and_disarmed
    return observed.landed_state is LandedState.IN_AIR and observed.armed is True


def _record_plan(plan: MissionPlan) -> dict[str, object]:
    recorded = asdict(plan)
    for step, entry in zip(plan.steps, recorded["steps"], strict=True):
        entry["action"] = type(step.command).__name__
        if isinstance(step.command, CircleCommand):
            entry["command"].update(
                speed_m_s=step.command.speed_m_s,
                angular_velocity_rad_s=step.command.angular_velocity_rad_s,
                duration_s=step.command.duration_s,
                revolutions=1,
            )
    return recorded


async def _watch_land_key(
    flight: Coroutine[object, object, None], key_fn: Callable[[], str | None],
) -> None:
    active = asyncio.create_task(flight)
    try:
        while not active.done():
            key = key_fn()
            if key is not None and key.casefold() == "l":
                raise _ImmediateLand("operator pressed L")
            await asyncio.wait({active}, timeout=0.05)
        await active
    finally:
        if not active.done():
            active.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await active


class MissionExecutor:
    def __init__(self, session: FlightSession) -> None:
        self.session = session

    def _artifact_paths(self) -> dict[str, str | None]:
        session = self.session
        return {
            "telemetry_csv": str(session.log.path) if session.log is not None else None,
            "command_record": str(session.record_path) if session.record_path is not None else None,
        }

    async def check_admission(self, plan: MissionPlan) -> MissionResult | None:
        """Check the starting state before offering keyboard confirmation."""
        observed = await self.session.refresh_observation(require_reference=True)
        if not observed.landed_and_disarmed:
            reason = "mission requires fresh telemetry showing landed and disarmed"
        elif observed.reference is None:
            reason = "mission requires fresh position and heading"
        else:
            return None
        self.session.record_mission_event(
            "mission_preview_rejected", mission_id=uuid4().hex, vehicle_id=plan.vehicle_id,
            source_text=plan.source_text, plan=_record_plan(plan), confirmation=None,
            reason=reason, final_state=_record_state(observed), **self._artifact_paths(),
        )
        return MissionResult("rejected", observed, reason)

    async def execute(
        self, plan: MissionPlan, *, confirmed: bool,
        key_fn: Callable[[], str | None] | None = None,
    ) -> MissionResult:
        """Run a displayed plan after confirmation, then report the observed state."""
        session = self.session
        mission_id = uuid4().hex
        step_number = 0
        prior_arm_request = session.arm_requested
        intervened = False

        def record(event: str, **details: object) -> None:
            session.record_mission_event(
                event, mission_id=mission_id, vehicle_id=plan.vehicle_id, **details,
            )

        def finish(
            status: str, reason: str | None = None, landing_error: str | None = None,
        ) -> MissionResult:
            observed = session.observe_vehicle()
            record(
                "mission_finished", status=status, reason=reason, landing_error=landing_error,
                final_state=_record_state(observed), connection_lost=session.connection_lost,
            )
            return MissionResult(status, observed, reason, landing_error)

        async def recover(reason: str, *, cancelling: bool = False) -> str | None:
            nonlocal intervened
            if prior_arm_request or not session.arm_requested:
                return None
            if not intervened:
                record("mission_landing_intervention", step=step_number, reason=reason)
                intervened = True
            try:
                await session.land_if_needed(wait_through_cancellation=cancelling)
            except Exception as error:
                record("mission_landing_unconfirmed", error=repr(error))
                return str(error)
            return None

        record(
            "mission_requested", source_text=plan.source_text, **self._artifact_paths(),
        )
        try:
            expected = build_mission_plan(
                parse_mission_request(plan.source_text), vehicle_id=session.vehicle_id,
            )
        except ValueError as error:
            record("mission_confirmation", accepted=confirmed is True)
            return finish("rejected", str(error))
        if plan != expected:
            record("mission_confirmation", accepted=confirmed is True)
            return finish("rejected", "plan does not match the request and this SITL vehicle")

        # Use the validated values for both event records and flight commands.
        plan = expected
        record("mission_plan", plan=_record_plan(plan))
        record("mission_confirmation", accepted=confirmed is True)
        if confirmed is not True:
            return finish("skipped", "keyboard confirmation was not given")

        async def fly_steps() -> None:
            nonlocal step_number
            for step_number, step in enumerate(plan.steps, start=1):
                command = step.command
                needs_reference = not isinstance(command, LandCommand)
                before = await session.refresh_observation(require_reference=needs_reference)
                if not _matches(step.expected_start, before):
                    raise CommandRejected(f"step {step_number} requires {step.expected_start.value}")
                if needs_reference and before.reference is None:
                    raise CommandRejected(f"step {step_number} requires fresh position and heading")
                if isinstance(command, CircleCommand) and before.flight_mode != "OFFBOARD":
                    raise CommandRejected("circle requires PX4 to be in Offboard mode")

                record(
                    "mission_step_started", step=step_number, action=type(command).__name__,
                    observed=_record_state(before),
                )
                if isinstance(command, CircleCommand):
                    assert before.reference is not None
                    record(
                        "mission_circle_center", step=step_number,
                        north_m=before.reference.north_m, east_m=before.reference.east_m,
                        down_m=before.reference.down_m,
                    )
                result = await session.execute(
                    command, reference=before.reference if needs_reference else None,
                )
                after = (
                    session.observe_vehicle() if isinstance(command, LandCommand)
                    else await session.refresh_observation(require_reference=True)
                )
                if not _matches(step.expected_end, after):
                    raise RuntimeError(f"step {step_number} did not reach {step.expected_end.value}")
                if needs_reference and after.reference is None:
                    raise RuntimeError(f"step {step_number} ended without fresh position and heading")
                record(
                    "mission_step_completed", step=step_number, message=result.message,
                    observed=_record_state(after),
                )

        try:
            try:
                if key_fn is None:
                    await fly_steps()
                else:
                    await _watch_land_key(fly_steps(), key_fn)
            except _ImmediateLand as error:
                record("mission_immediate_land", step=step_number)
                return finish("interrupted", str(error), await recover(str(error)))
            except Exception as error:
                record(
                    "mission_step_failed", step=step_number, error=repr(error),
                    observed=_record_state(session.observe_vehicle()),
                )
                if (
                    isinstance(error, CommandRejected) and step_number == 1
                    and (prior_arm_request or not session.arm_requested)
                ):
                    return finish("rejected", str(error))
                return finish("failed", str(error), await recover(str(error)))
        except asyncio.CancelledError:
            reason = "connection lost" if session.connection_lost else "mission cancelled"
            record("mission_cancelled", step=step_number, reason=reason)
            finish("interrupted", reason, await recover(reason, cancelling=True))
            raise

        return finish("completed")
