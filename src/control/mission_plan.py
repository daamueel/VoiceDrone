"""Build and preview a mission without connecting to the vehicle."""

from dataclasses import dataclass, field
from enum import Enum

from .commands import CircleCommand, LandCommand, TakeoffCommand
from .mission_request import MissionRequest


DEFAULT_VEHICLE_ID = "sitl-x500"


class MissionState(str, Enum):
    LANDED_DISARMED = "landed and disarmed"
    AIRBORNE_ARMED = "airborne and armed"


@dataclass(frozen=True, slots=True)
class MissionStep:
    command: TakeoffCommand | CircleCommand | LandCommand
    expected_start: MissionState
    expected_end: MissionState


@dataclass(frozen=True, slots=True)
class MissionPlan:
    source_text: str
    vehicle_id: str
    steps: tuple[MissionStep, ...]
    circle_center_reference: str = field(
        init=False, default="measured airborne position after takeoff settles"
    )

    @property
    def expected_start(self) -> MissionState:
        return self.steps[0].expected_start

    @property
    def expected_end(self) -> MissionState:
        return self.steps[-1].expected_end


def build_mission_plan(
    request: MissionRequest, *, vehicle_id: str = DEFAULT_VEHICLE_ID,
) -> MissionPlan:
    """Expand a validated request into the three commands and their state gates."""
    if not isinstance(vehicle_id, str) or not vehicle_id.strip():
        raise ValueError("mission vehicle identifier must not be empty")

    landed = MissionState.LANDED_DISARMED
    airborne = MissionState.AIRBORNE_ARMED
    return MissionPlan(
        source_text=request.source_text,
        vehicle_id=vehicle_id,
        steps=(
            MissionStep(request.takeoff, landed, airborne),
            MissionStep(request.circle, airborne, airborne),
            MissionStep(LandCommand(), airborne, landed),
        ),
    )


def format_mission_plan(plan: MissionPlan) -> str:
    """Show the intended motion and state transitions before confirmation."""
    lines = [
        f"Mission request: {plan.source_text!r}",
        f"Vehicle: {plan.vehicle_id}",
        f"Required start: {plan.expected_start.value}",
        "This plan assumes a clear flight area in Gazebo SITL.",
    ]
    for index, step in enumerate(plan.steps, start=1):
        command = step.command
        if isinstance(command, TakeoffCommand):
            lines.append(
                f"{index}. Take off to {command.altitude_m} m above the measured "
                "starting height and settle."
            )
        elif isinstance(command, CircleCommand):
            lines.extend((
                f"{index}. Fly one {command.direction.value} inward-facing circle.",
                f"   Radius {command.radius_m} m ({2.0 * command.radius_m} m diameter) "
                f"at {command.speed_m_s} m/s.",
                f"   Orbit duration about {command.duration_s:.3f} s at "
                f"{command.angular_velocity_rad_s:+.6f} rad/s.",
                f"   Circle center: {plan.circle_center_reference}. "
                "Coordinates are determined during execution.",
                "   Fly out to the circumference, complete the orbit, then return "
                "to the center and settle. Entry, return, and settling add time.",
            ))
        elif isinstance(command, LandCommand):
            lines.append(f"{index}. Land and wait for disarm.")
        lines.append(f"   State: {step.expected_start.value} -> {step.expected_end.value}")
    lines.append(f"Planned finish: {plan.expected_end.value}")
    return "\n".join(lines)
