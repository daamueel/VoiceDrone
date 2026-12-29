"""PX4-independent trajectory data types using local NED coordinates."""

from dataclasses import dataclass
from enum import Enum


@dataclass(frozen=True)
class TrajectoryPoint:
    """A commanded local-NED state at one explicit trajectory time."""

    north_m: float
    east_m: float
    down_m: float
    north_m_s: float = 0.0
    east_m_s: float = 0.0
    down_m_s: float = 0.0
    yaw_rad: float = 0.0
    yaw_rate_rad_s: float = 0.0


@dataclass(frozen=True)
class VehicleState:
    """Measured state needed by trajectory behaviors and SITL logging."""

    north_m: float
    east_m: float
    down_m: float
    north_m_s: float = 0.0
    east_m_s: float = 0.0
    down_m_s: float = 0.0
    yaw_rad: float = 0.0
    yaw_rate_rad_s: float = 0.0
    flight_mode: str = "UNKNOWN"
    armed: bool = False


class LandedState(str, Enum):
    ON_GROUND = "on_ground"
    IN_AIR = "in_air"
    TAKING_OFF = "taking_off"
    LANDING = "landing"


@dataclass(frozen=True, slots=True)
class FlightObservation:
    """Recent measurements for flight decisions. None means unavailable."""

    armed: bool | None = None
    landed_state: LandedState | None = None
    flight_mode: str | None = None
    reference: VehicleState | None = None

    @property
    def landed_and_disarmed(self) -> bool:
        return self.landed_state is LandedState.ON_GROUND and self.armed is False
