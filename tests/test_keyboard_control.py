import asyncio
from collections.abc import Iterator
from dataclasses import replace
from io import StringIO
import json
import sys

import pytest

from control.commands import CircleCommand, MoveCommand, MoveDirection, TakeoffCommand
from control.run_keyboard import (
    DryRunController,
    FlightState,
    effective_parameters,
    execute_with_land_hotkey,
    _read_sitl_input,
    run_keyboard,
    run_sitl_keyboard,
)
from flight.trajectory import LandedState
from test_flight_session import FakeAdapter


def scripted_input(lines: list[str]) -> tuple[Iterator[str], object]:
    iterator = iter(lines)

    def read(_: str) -> str:
        return next(iterator)

    return iterator, read


def test_effective_parameters_show_permanent_user_defaults() -> None:
    assert effective_parameters(TakeoffCommand()) == "altitude=0.500 m"
    assert effective_parameters(CircleCommand()) == (
        "behavior=circle_centripetal, direction=clockwise, radius=0.500 m, "
        "speed=1.000 m/s, angular_velocity=2.000000 rad/s, duration=3.142 s"
    )


def test_dry_run_controller_enforces_flight_state() -> None:
    controller = DryRunController()

    assert controller.execute(CircleCommand()).rejected
    assert controller.state is FlightState.LANDED
    assert not controller.execute(TakeoffCommand()).rejected
    assert controller.state is FlightState.AIRBORNE
    assert controller.execute(TakeoffCommand()).rejected
    assert not controller.execute(CircleCommand()).rejected


def test_dry_run_relative_moves_track_height_and_reject_ground_crossing() -> None:
    controller = DryRunController()
    assert controller.execute(MoveCommand(MoveDirection.UP)).rejected
    controller.execute(TakeoffCommand())
    assert controller.execute(MoveCommand(MoveDirection.DOWN)).rejected
    assert not controller.execute(MoveCommand(MoveDirection.UP)).rejected
    assert controller.height_m == pytest.approx(1.0)
    assert not controller.execute(MoveCommand(MoveDirection.DOWN)).rejected
    assert controller.height_m == pytest.approx(0.5)
    assert not controller.execute(MoveCommand(MoveDirection.FORWARD, 2)).rejected
    assert not controller.execute(MoveCommand(MoveDirection.LEFT)).rejected
    assert not controller.execute(MoveCommand(MoveDirection.RIGHT)).rejected
    assert controller.height_m == pytest.approx(0.5)


def test_keyboard_sequence_previews_commands_without_px4() -> None:
    _, read = scripted_input(
        [
            "circle",
            "takeoff",
            "takeoff 5",
            "fixed yaw circle radius 4",
            "land",
            "land",
            "status",
            "help",
            "exit",
        ]
    )
    output: list[str] = []

    exit_code = run_keyboard(input_fn=read, output_fn=output.append)
    joined = "\n".join(output)

    assert exit_code == 0
    assert "No PX4 connection will be opened" in joined
    assert "behavior=circle, direction=clockwise, radius=4.000 m" in joined
    assert "circle is unavailable while landed" in joined
    assert "takeoff is unavailable while already airborne" in joined
    assert "land is unavailable while already landed" in joined
    assert "dry-run flight state is landed" in joined
    assert "Supported commands:" in joined
    assert joined.count("no PX4 action was sent") == 3


def test_rejected_text_does_not_change_dry_run_state() -> None:
    _, read = scripted_input(["takeoff maybe", "status", "exit"])
    output: list[str] = []

    run_keyboard(input_fn=read, output_fn=output.append)
    joined = "\n".join(output)

    assert "Rejected: invalid spoken number" in joined
    assert "dry-run flight state is landed" in joined


@pytest.mark.parametrize("answer", ["Y", "N", "yes", ""])
def test_dry_run_mission_previews_and_confirms_once(answer) -> None:
    text = "MISSION, takeoff to one meter then circle radius five!"
    inputs = iter([text, answer, "status", "exit"])
    prompts: list[str] = []
    output: list[str] = []

    def read(prompt: str) -> str:
        prompts.append(prompt)
        if "entire mission" in prompt:
            preview = "\n".join(output)
            assert text in preview
            assert "1. Take off to 1.0 m" in preview
            assert "2. Fly one clockwise inward-facing circle." in preview
            assert "Radius 5.0 m" in preview
            assert "3. Land and wait for disarm." in preview
            assert "Planned finish: landed and disarmed" in preview
            assert "Action:" not in preview
        return next(inputs)

    assert run_keyboard(input_fn=read, output_fn=output.append) == 0
    assert sum("entire mission" in prompt for prompt in prompts) == 1
    joined = "\n".join(output)
    assert "dry-run flight state is landed" in joined
    if answer == "Y":
        assert "Simulated mission complete" in joined
        assert joined.count("Action: simulate") == 3
    else:
        assert "Mission skipped" in joined
        assert "Action: simulate" not in joined


@pytest.fixture
def sitl_adapter(monkeypatch, tmp_path):
    from control.session import FlightSession

    adapter = FakeAdapter()

    async def settle_takeoff(adapter, _log, behavior, reference, *_limits):
        return behavior.point_at(behavior.duration, reference)

    async def finish_circle(adapter, _log, behavior, reference, *_limits):
        adapter.calls.append("circle")
        return behavior.return_point_at(behavior.return_duration, reference)

    monkeypatch.setattr("control.session.execute_takeoff", settle_takeoff)
    monkeypatch.setattr("control.session.execute_centered_circle_behavior", finish_circle)
    monkeypatch.setattr("control.session.FlightSession", lambda: FlightSession(adapter=adapter, directory=tmp_path))
    return adapter


def _keyboard_records(tmp_path):
    record = next(tmp_path.glob("control_*_keyboard.jsonl"))
    return [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("answer", ["Y", "y", "N", "n", "yes", ""])
def test_typed_sitl_mission_waits_for_one_confirmation(sitl_adapter, tmp_path, answer):
    output: list[str] = []
    text = "mission counterclockwise circle five meters wide"
    inputs = iter((text, answer, "status", "exit"))
    confirmations = 0

    def read(prompt: str) -> str:
        nonlocal confirmations
        if "entire mission" in prompt:
            confirmations += 1
            assert {"send", "arm", "land"}.isdisjoint(sitl_adapter.calls)
            preview = output[-1]
            assert text in preview
            assert "counterclockwise" in preview
            assert "Radius 2.5 m" in preview
            assert preview.endswith("Planned finish: landed and disarmed")
        return next(inputs)

    assert asyncio.run(run_sitl_keyboard(input_fn=read, output_fn=output.append)) == 0
    assert confirmations == 1
    accepted = answer in ("Y", "y")
    assert sitl_adapter.calls.count("arm") == sitl_adapter.calls.count("land") == int(accepted)
    records = _keyboard_records(tmp_path)
    assert [r["accepted"] for r in records if r["event"] == "mission_confirmation"] == [accepted]
    assert next(r["status"] for r in records if r["event"] == "mission_finished") == (
        "completed" if accepted else "skipped"
    )
    assert "Observed vehicle state: on ground, armed=false" in "\n".join(output)
    if not accepted:
        assert "send" not in sitl_adapter.calls


def test_typed_sitl_rejects_unsupported_and_airborne_missions(sitl_adapter, tmp_path):
    _, read = scripted_input(["mission circle me", "takeoff", "mission circle", "circle", "status", "land", "exit"])
    output: list[str] = []

    def read_without_confirmation(prompt: str) -> str:
        assert "entire mission" not in prompt
        return read(prompt)

    assert asyncio.run(run_sitl_keyboard(input_fn=read_without_confirmation, output_fn=output.append)) == 0
    assert sitl_adapter.calls.count("arm") == sitl_adapter.calls.count("circle") == sitl_adapter.calls.count("land") == 1
    assert "state=airborne, armed=True" in "\n".join(output)
    records = _keyboard_records(tmp_path)
    assert any(r["event"] == "rejected" and r["text"] == "mission circle me" for r in records)
    rejection = next(r for r in records if r["event"] == "mission_preview_rejected")
    assert rejection["final_state"]["landed_state"] == "in_air"
    assert rejection["confirmation"] is None
    assert not any(r["event"] == "mission_step_started" for r in records)


def test_typed_sitl_rechecks_state_after_confirmation(sitl_adapter, tmp_path):
    inputs = iter(("mission circle", "Y", "exit"))
    output: list[str] = []

    def read(prompt: str) -> str:
        if "entire mission" in prompt:
            sitl_adapter.measured = replace(sitl_adapter.measured, armed=True)
            sitl_adapter.landed_state = LandedState.IN_AIR
        if output and output[-1].startswith("Observed vehicle state:"):
            assert {"send", "arm", "land"}.isdisjoint(sitl_adapter.calls)
            sitl_adapter.measured = replace(sitl_adapter.measured, armed=False)
            sitl_adapter.landed_state = LandedState.ON_GROUND
        return next(inputs)

    assert asyncio.run(run_sitl_keyboard(input_fn=read, output_fn=output.append)) == 0
    assert {"send", "arm", "land"}.isdisjoint(sitl_adapter.calls)
    result = next(r for r in _keyboard_records(tmp_path) if r["event"] == "mission_finished")
    assert result["status"] == "rejected"
    assert result["final_state"]["armed"] is True


def test_typed_sitl_cannot_confirm_from_redirected_stdin(sitl_adapter, tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "stdin", StringIO("mission circle\nY\nexit\n"))
    output: list[str] = []

    assert asyncio.run(run_sitl_keyboard(output_fn=output.append)) == 0
    assert {"send", "arm", "land"}.isdisjoint(sitl_adapter.calls)
    assert "Use an interactive Windows console" in "\n".join(output)
    assert any(r["event"] == "mission_confirmation" and not r["accepted"] for r in _keyboard_records(tmp_path))


def test_eof_during_mission_confirmation_logs_skip_without_arming(sitl_adapter, tmp_path):
    def read(prompt: str) -> str:
        if "entire mission" in prompt:
            raise EOFError
        return "mission circle"

    assert asyncio.run(run_sitl_keyboard(input_fn=read, output_fn=lambda _: None)) == 0
    assert {"send", "arm", "land"}.isdisjoint(sitl_adapter.calls)
    assert any(r["event"] == "mission_finished" and r["status"] == "skipped" for r in _keyboard_records(tmp_path))


def test_typed_sitl_mission_passes_land_hotkey_to_executor(sitl_adapter, monkeypatch):
    async def active_circle(*_args):
        sitl_adapter.calls.append("circle")
        await asyncio.Future()

    monkeypatch.setattr("control.session.execute_centered_circle_behavior", active_circle)
    _, read = scripted_input(["mission circle", "Y", "exit"])
    output: list[str] = []

    def key() -> str | None:
        return "l" if "circle" in sitl_adapter.calls else None

    assert asyncio.run(run_sitl_keyboard(input_fn=read, output_fn=output.append, key_fn=key)) == 0
    assert sitl_adapter.calls.count("land") == 1
    assert "Mission interrupted: operator pressed L." in output
    assert "Observed vehicle state: on ground, armed=false, mode=LAND." in output


def test_end_of_input_closes_cleanly() -> None:
    def end_of_input(_: str) -> str:
        raise EOFError

    output: list[str] = []
    assert run_keyboard(input_fn=end_of_input, output_fn=output.append) == 0
    assert "end of input" in output[-1]


def test_keyboard_interrupt_returns_standard_exit_code() -> None:
    def interrupt(_: str) -> str:
        raise KeyboardInterrupt

    output: list[str] = []
    assert run_keyboard(input_fn=interrupt, output_fn=output.append) == 130
    assert "cancelled" in output[-1]


def test_controller_rejects_unknown_structured_type() -> None:
    with pytest.raises(TypeError, match="unsupported structured command"):
        DryRunController().execute(object())  # type: ignore[arg-type]


@pytest.mark.parametrize("maneuver", [CircleCommand(), MoveCommand(MoveDirection.FORWARD)])
def test_immediate_land_preempts_active_maneuver(maneuver) -> None:
    from control.session import FlightResult
    from control.commands import LandCommand

    class FakeSession:
        def __init__(self) -> None:
            self.cancelled = False
            self.landed = False
            self.emergency_recorded = False

        def record_immediate_land(self) -> None:
            self.emergency_recorded = True

        async def execute(self, command):
            if isinstance(command, LandCommand):
                self.landed = True
                return FlightResult("landing complete")
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                self.cancelled = True
                raise

    session = FakeSession()
    keys = iter((None, "l"))
    output: list[str] = []
    result = asyncio.run(
        execute_with_land_hotkey(
            session, maneuver, output_fn=output.append,
            key_fn=lambda: next(keys),
        )
    )

    assert session.cancelled
    assert session.landed
    assert session.emergency_recorded
    assert result.message == "landing complete"
    assert "Immediate land requested" in output[0]


def test_console_input_can_be_cancelled_on_connection_loss(monkeypatch) -> None:
    class ConsoleInput:
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(sys, "stdin", ConsoleInput())
    monkeypatch.setattr(sys, "platform", "win32")
    import msvcrt

    monkeypatch.setattr(msvcrt, "kbhit", lambda: False)

    async def scenario() -> None:
        reading = asyncio.create_task(_read_sitl_input(input, "test> "))
        await asyncio.sleep(0.1)
        reading.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(reading, 1.0)

    asyncio.run(scenario())


def test_confirmation_ignores_keys_typed_before_preview(monkeypatch) -> None:
    class ConsoleInput:
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(sys, "stdin", ConsoleInput())
    monkeypatch.setattr(sys, "platform", "win32")
    import msvcrt

    pending = list("YES\r")
    monkeypatch.setattr(msvcrt, "kbhit", lambda: bool(pending))
    monkeypatch.setattr(msvcrt, "getwch", lambda: pending.pop(0))

    async def scenario() -> str:
        reading = asyncio.create_task(
            _read_sitl_input(input, "confirm> ", clear_pending=True)
        )
        await asyncio.sleep(0.1)
        pending.extend("no\r")
        return await asyncio.wait_for(reading, 1.0)

    assert asyncio.run(scenario()) == "no"
