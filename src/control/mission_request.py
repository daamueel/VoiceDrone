"""Validated input for a takeoff, inward-facing circle, and landing mission."""

from dataclasses import dataclass

from .commands import CircleBehavior, CircleCommand, Direction, TakeoffCommand


@dataclass(frozen=True, slots=True)
class MissionRequest:
    """Keep the original input alongside its two configurable actions."""

    source_text: str
    takeoff: TakeoffCommand = TakeoffCommand()
    circle: CircleCommand = CircleCommand()

    def __post_init__(self) -> None:
        if not isinstance(self.source_text, str) or not self.source_text.strip():
            raise ValueError("mission source text must not be empty")
        if not isinstance(self.takeoff, TakeoffCommand):
            raise TypeError("mission takeoff must be a TakeoffCommand")
        if not isinstance(self.circle, CircleCommand):
            raise TypeError("mission circle must be a CircleCommand")
        if self.circle.behavior is not CircleBehavior.CENTRIPETAL:
            raise ValueError("mission circle must be inward-facing and centered")
        if not isinstance(self.circle.direction, Direction):
            raise ValueError("mission circle must have a valid direction")
