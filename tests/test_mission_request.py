import math

import pytest

from control.commands import CircleBehavior, CircleCommand, Direction, TakeoffCommand
from control.mission_request import MissionRequest
from control.parser import CommandParseError, parse_command, parse_mission_request


def test_default_mission_request() -> None:
    request = parse_mission_request("mission circle")

    assert request.takeoff.altitude_m == 0.5
    assert request.circle == CircleCommand(CircleBehavior.CENTRIPETAL, 0.5, Direction.CLOCKWISE)
    assert request.circle.speed_m_s == 1.0
    assert request.circle.angular_velocity_rad_s == 2.0
    assert request.circle.duration_s == pytest.approx(math.pi)


@pytest.mark.parametrize(
    ("text", "altitude", "radius", "direction"),
    [
        ("mission circle radius five", 0.5, 5.0, Direction.CLOCKWISE),
        ("mission counterclockwise circle radius five", 0.5, 5.0, Direction.COUNTERCLOCKWISE),
        ("mission circle five meters wide", 0.5, 2.5, Direction.CLOCKWISE),
        ("mission circle 5", 0.5, 2.5, Direction.CLOCKWISE),
        ("mission five-meter circle", 0.5, 2.5, Direction.CLOCKWISE),
        ("mission takeoff to one meter then circle radius five", 1.0, 5.0, Direction.CLOCKWISE),
        (
            "  Mission, take-off to ONE point five metres, then COUNTER-CLOCKWISE "
            "circle radius 5.5 meters!  ",
            1.5,
            5.5,
            Direction.COUNTERCLOCKWISE,
        ),
    ],
)
def test_explicit_mission_parameters(text, altitude, radius, direction) -> None:
    request = parse_mission_request(text)

    assert request.source_text == text
    assert request.takeoff == TakeoffCommand(altitude)
    assert request.circle == CircleCommand(CircleBehavior.CENTRIPETAL, radius, direction)
    assert request.circle.angular_velocity_rad_s == pytest.approx(direction.sign / radius)
    assert request.circle.duration_s == pytest.approx(2.0 * math.pi * radius)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "...?!",
        "circle",
        "please mission circle",
        "missionary circle",
        "mission",
        "mission takeoff to one meter",
        "mission takeoff then circle",
        "mission takeoff to then circle",
        "mission takeoff to 1 and 2 meters then circle",
        "mission takeoff to 0 meters then circle",
        "mission takeoff to 121 meters then circle",
        "mission takeoff to 1 meter then circle then land",
        "mission circle then circle",
        "mission circle circle",
        "mission clockwise counterclockwise circle",
        "mission circle radius five and six",
        "mission circle radius five diameter ten",
        "mission circle radius one clockwise hundred",
        "mission circle radius",
        "mission circle radius 1e309",
        "mission circle radius -5",
        "mission circle radius 1001",
        "mission circle diameter 0.1",
        "mission circle radius five feet",
        "mission circle me",
        "mission circle and record video",
        "mission circle while avoiding obstacles",
        "mission circle two revolutions",
        "mission circle at two meters per second",
        "mission fixed yaw circle",
        "mission circle side",
    ],
)
def test_reject_invalid_mission_phrases(text: str) -> None:
    with pytest.raises(CommandParseError):
        parse_mission_request(text)


@pytest.mark.parametrize("behavior", [CircleBehavior.SIDE, CircleBehavior.FIXED_YAW])
def test_mission_request_only_allows_centered_inward_facing_circles(behavior) -> None:
    with pytest.raises(ValueError, match="inward-facing and centered"):
        MissionRequest("mission circle", circle=CircleCommand(behavior=behavior))


def test_mission_and_single_command_parsers_stay_separate() -> None:
    assert parse_command("circle") == CircleCommand()
    assert parse_command("fixed yaw circle") == CircleCommand(CircleBehavior.FIXED_YAW)
    with pytest.raises(CommandParseError):
        parse_command("mission circle")
    with pytest.raises(CommandParseError, match="empty"):
        parse_command("...?!")
