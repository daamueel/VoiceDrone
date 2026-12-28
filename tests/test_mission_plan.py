import math

import pytest

from control.commands import CircleBehavior, CircleCommand, Direction, LandCommand, TakeoffCommand
from control.mission_plan import MissionState, build_mission_plan, format_mission_plan
from control.parser import parse_mission_request


def test_default_plan_has_ordered_commands_and_state_gates() -> None:
    plan = build_mission_plan(parse_mission_request("mission circle"))

    landed = MissionState.LANDED_DISARMED
    airborne = MissionState.AIRBORNE_ARMED
    takeoff, circle, land = plan.steps
    assert plan.source_text == "mission circle"
    assert plan.vehicle_id == "sitl-x500"
    assert plan.expected_start is landed
    assert plan.expected_end is landed
    assert takeoff.command == TakeoffCommand(altitude_m=0.5)
    assert (takeoff.expected_start, takeoff.expected_end) == (landed, airborne)
    assert circle.command == CircleCommand(CircleBehavior.CENTRIPETAL, 0.5, Direction.CLOCKWISE)
    assert (circle.expected_start, circle.expected_end) == (airborne, airborne)
    assert circle.command.speed_m_s == 1.0
    assert circle.command.duration_s == pytest.approx(math.pi)
    assert plan.circle_center_reference == "measured airborne position after takeoff settles"
    assert land.command == LandCommand()
    assert (land.expected_start, land.expected_end) == (airborne, landed)


def test_preview_displays_original_request_full_plan_and_deferred_center() -> None:
    text = "Mission, takeoff to two meters then counterclockwise circle five meters wide!"
    plan = build_mission_plan(parse_mission_request(text), vehicle_id="test-x500")

    preview = format_mission_plan(plan)
    assert f"Mission request: {text!r}" in preview
    assert "Vehicle: test-x500" in preview
    assert "Required start: landed and disarmed" in preview
    assert "1. Take off to 2.0 m above the measured starting height and settle." in preview
    assert "2. Fly one counterclockwise inward-facing circle." in preview
    assert "Radius 2.5 m (5.0 m diameter) at 1.0 m/s" in preview
    assert "Orbit duration about 15.708 s at -0.400000 rad/s" in preview
    assert (
        "Circle center: measured airborne position after takeoff settles. "
        "Coordinates are determined during execution."
    ) in preview
    assert "return to the center and settle" in preview
    assert "Entry, return, and settling add time." in preview
    assert "3. Land and wait for disarm." in preview
    assert preview.endswith("Planned finish: landed and disarmed")
    assert [line[0] for line in preview.splitlines() if line[:1].isdigit()] == ["1", "2", "3"]


def test_plan_requires_a_vehicle_identifier() -> None:
    with pytest.raises(ValueError, match="vehicle identifier"):
        build_mission_plan(parse_mission_request("mission circle"), vehicle_id="  ")
