"""Exercise mission orchestration on a real FlightSession with a fake adapter."""

import asyncio
from dataclasses import replace
import json

import pytest

from control.commands import TakeoffCommand
from control.mission_executor import MissionExecutor
from control.mission_plan import build_mission_plan
from control.parser import parse_mission_request
from control.session import FlightSession
from flight.trajectory import LandedState
from test_flight_session import FakeAdapter


@pytest.fixture
def plan():
    return build_mission_plan(parse_mission_request("mission takeoff to one meter then circle radius five"))


@pytest.fixture
def adapter(monkeypatch):
    adapter = FakeAdapter()

    async def settled_takeoff(adapter, _log, behavior, reference, *_limits):
        adapter.calls.append("takeoff_settled")
        adapter.measured = replace(adapter.measured, north_m=0.2, east_m=-0.3, down_m=-1.02)
        return behavior.point_at(behavior.duration, reference)

    async def completed_circle(adapter, _log, behavior, reference, *_limits):
        adapter.calls.append("circle")
        adapter.circle_reference = reference
        return behavior.return_point_at(behavior.return_duration, reference)

    monkeypatch.setattr("control.session.execute_takeoff", settled_takeoff)
    monkeypatch.setattr("control.session.execute_centered_circle_behavior", completed_circle)
    return adapter


def events(directory):
    record = next(directory.glob("control_*.jsonl"))
    return [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]


def event(records, name):
    return next(record for record in records if record["event"] == name)


def started_steps(records):
    return [record["step"] for record in records if record["event"] == "mission_step_started"]


def test_mission_runs_three_steps_and_records_actual_center_and_end(plan, adapter, tmp_path):
    async def scenario():
        async with FlightSession(adapter=adapter, directory=tmp_path) as session:
            return await MissionExecutor(session).execute(plan, confirmed=True)

    result = asyncio.run(scenario())

    assert result.status == "completed"
    assert result.final_state.landed_and_disarmed
    assert adapter.calls.count("connect") == adapter.calls.count("land") == 1
    assert adapter.calls.index("takeoff_settled") < adapter.calls.index("circle") < adapter.calls.index("land")
    records = events(tmp_path)
    assert started_steps(records) == [1, 2, 3]
    assert [r["step"] for r in records if r["event"] == "mission_step_completed"] == [1, 2, 3]
    request = event(records, "mission_requested")
    assert request["source_text"] == plan.source_text
    assert request["vehicle_id"] == plan.vehicle_id
    assert request["telemetry_csv"].endswith(".csv")
    assert request["command_record"].endswith(".jsonl")
    assert event(records, "mission_confirmation")["accepted"] is True
    circle = event(records, "mission_plan")["plan"]["steps"][1]["command"]
    assert circle["speed_m_s"] == 1.0
    assert circle["radius_m"] == 5.0
    assert circle["duration_s"] == pytest.approx(31.416, abs=0.001)
    center = event(records, "mission_circle_center")
    measured = adapter.circle_reference
    assert (center["north_m"], center["east_m"], center["down_m"]) == (0.2, -0.3, -1.02)
    assert (measured.north_m, measured.east_m, measured.down_m) == (0.2, -0.3, -1.02)
    final = event(records, "mission_finished")
    assert final["final_state"] == {"armed": False, "landed_state": "on_ground", "flight_mode": "LAND"}
    assert {r["mission_id"] for r in records if "mission_id" in r} == {request["mission_id"]}


@pytest.mark.parametrize("change", ["declined", "vehicle", "takeoff"])
def test_skip_or_reject_cannot_send_flight_actions(plan, adapter, tmp_path, change):
    confirmed = change != "declined"
    submitted = plan
    if change == "vehicle":
        submitted = replace(plan, vehicle_id="different-x500")
    elif change == "takeoff":
        first = replace(plan.steps[0], command=TakeoffCommand(2.0))
        submitted = replace(plan, steps=(first, *plan.steps[1:]))

    async def scenario():
        async with FlightSession(adapter=adapter, directory=tmp_path) as session:
            return await MissionExecutor(session).execute(submitted, confirmed=confirmed)

    result = asyncio.run(scenario())

    assert result.status == ("rejected" if confirmed else "skipped")
    assert {"send", "arm", "land"}.isdisjoint(adapter.calls)
    assert event(events(tmp_path), "mission_confirmation")["accepted"] is confirmed


def test_vehicle_becomes_airborne_while_operator_reviews_plan(plan, adapter, tmp_path):
    async def scenario():
        async with FlightSession(adapter=adapter, directory=tmp_path) as session:
            assert session.observe_vehicle().landed_and_disarmed
            await session.execute(TakeoffCommand())
            result = await MissionExecutor(session).execute(plan, confirmed=True)

            assert result.status == "rejected"
            assert result.final_state.landed_state is LandedState.IN_AIR
            assert result.final_state.armed is True
            assert adapter.calls.count("arm") == 1
            assert "land" not in adapter.calls

    asyncio.run(scenario())
    assert started_steps(events(tmp_path)) == []
    assert adapter.calls.count("land") == 1  # Ordinary session exit owns this landing.


@pytest.mark.parametrize("missing", ["landed_state", "armed", "reference"])
def test_missing_measurement_blocks_mission_admission(plan, adapter, tmp_path, monkeypatch, missing):
    async def no_fresh_observation(*, require_reference):
        return replace(adapter.observation(), **{missing: None})

    monkeypatch.setattr(adapter, "next_observation", no_fresh_observation)

    async def scenario():
        async with FlightSession(adapter=adapter, directory=tmp_path) as session:
            return await MissionExecutor(session).execute(plan, confirmed=True)

    assert asyncio.run(scenario()).status == "rejected"
    assert {"send", "arm", "land"}.isdisjoint(adapter.calls)


def test_rechecks_after_takeoff_before_starting_circle(plan, adapter, tmp_path, monkeypatch):
    count = 0

    async def offboard_lost_before_circle(*, require_reference):
        nonlocal count
        count += 1
        if count == 3:
            adapter.measured = replace(adapter.measured, flight_mode="HOLD")
        return adapter.observation()

    monkeypatch.setattr(adapter, "next_observation", offboard_lost_before_circle)

    async def scenario():
        async with FlightSession(adapter=adapter, directory=tmp_path) as session:
            return await MissionExecutor(session).execute(plan, confirmed=True)

    result = asyncio.run(scenario())
    assert result.status == "failed"
    assert "Offboard" in result.reason
    assert result.final_state.landed_and_disarmed
    assert started_steps(events(tmp_path)) == [1]
    assert "circle" not in adapter.calls
    assert adapter.calls.count("land") == 1


def test_mission_rechecks_ground_state_after_preloading_takeoff_setpoint(
    plan, adapter, tmp_path, monkeypatch,
):
    send = adapter.send

    async def send_during_external_arm(point):
        await send(point)
        adapter.measured = replace(adapter.measured, armed=True)

    monkeypatch.setattr(adapter, "send", send_during_external_arm)

    async def scenario():
        async with FlightSession(adapter=adapter, directory=tmp_path) as session:
            result = await MissionExecutor(session).execute(plan, confirmed=True)
            assert result.status == "rejected"
            assert result.final_state.armed is True
            assert "arm" not in adapter.calls
            assert "land" not in adapter.calls

    asyncio.run(scenario())


def test_failed_circle_aborts_plan_and_lands_once(plan, adapter, tmp_path, monkeypatch):
    async def failed_circle(*_args):
        raise TimeoutError("circle did not settle")

    monkeypatch.setattr("control.session.execute_centered_circle_behavior", failed_circle)

    async def scenario():
        async with FlightSession(adapter=adapter, directory=tmp_path) as session:
            return await MissionExecutor(session).execute(plan, confirmed=True)

    result = asyncio.run(scenario())
    assert result.status == "failed"
    assert result.reason == "circle did not settle"
    assert result.final_state.landed_and_disarmed
    assert started_steps(events(tmp_path)) == [1, 2]
    assert event(events(tmp_path), "mission_landing_intervention")["step"] == 2
    assert adapter.calls.count("land") == 1


def test_l_preempts_circle_before_landing(plan, adapter, tmp_path, monkeypatch):
    async def scenario():
        circle_active = asyncio.Event()

        async def active_circle(*_args):
            circle_active.set()
            try:
                await asyncio.Future()
            finally:
                adapter.calls.append("circle_stopped")

        monkeypatch.setattr("control.session.execute_centered_circle_behavior", active_circle)
        async with FlightSession(adapter=adapter, directory=tmp_path) as session:
            return await MissionExecutor(session).execute(
                plan, confirmed=True, key_fn=lambda: "l" if circle_active.is_set() else None,
            )

    result = asyncio.run(scenario())
    assert result.status == "interrupted"
    assert result.final_state.landed_and_disarmed
    assert started_steps(events(tmp_path)) == [1, 2]
    assert event(events(tmp_path), "mission_immediate_land")["step"] == 2
    assert adapter.calls.count("land") == 1
    assert adapter.calls.index("circle_stopped") < adapter.calls.index("land")


def test_l_during_planned_landing_joins_the_original_attempt(plan, adapter, tmp_path, monkeypatch):
    async def scenario():
        landing_active = asyncio.Event()
        release = asyncio.Event()
        land = adapter.land

        async def slow_land():
            landing_active.set()
            await release.wait()
            await land()

        def key_fn():
            if landing_active.is_set():
                release.set()
                return "L"

        monkeypatch.setattr(adapter, "land", slow_land)
        async with FlightSession(adapter=adapter, directory=tmp_path) as session:
            return await MissionExecutor(session).execute(plan, confirmed=True, key_fn=key_fn)

    result = asyncio.run(scenario())
    assert result.status == "interrupted"
    assert result.final_state.landed_and_disarmed
    assert started_steps(events(tmp_path)) == [1, 2, 3]
    assert adapter.calls.count("land") == 1


def test_cancel_during_arm_ack_still_lands(plan, adapter, tmp_path, monkeypatch):
    async def scenario():
        arming = asyncio.Event()

        async def arm_without_ack():
            adapter.calls.append("arm_requested")
            arming.set()
            await asyncio.Future()

        monkeypatch.setattr(adapter, "arm", arm_without_ack)
        async with FlightSession(adapter=adapter, directory=tmp_path) as session:
            mission = asyncio.create_task(MissionExecutor(session).execute(plan, confirmed=True))
            await asyncio.wait_for(arming.wait(), timeout=1.0)
            mission.cancel()
            with pytest.raises(asyncio.CancelledError):
                await mission

    asyncio.run(scenario())
    assert started_steps(events(tmp_path)) == [1]
    assert adapter.calls.count("land") == 1
    assert event(events(tmp_path), "mission_finished")["final_state"]["armed"] is False


def test_link_loss_cancels_mission_and_reports_unknown_state(plan, adapter, tmp_path, monkeypatch):
    async def scenario():
        disconnected = asyncio.Event()

        async def circle_during_link_loss(*_args):
            disconnected.set()
            await asyncio.Future()

        async def unavailable_land():
            adapter.calls.append("land")
            raise ConnectionError("link unavailable")

        monkeypatch.setattr(adapter, "wait_until_disconnected", disconnected.wait, raising=False)
        monkeypatch.setattr(adapter, "land", unavailable_land)
        monkeypatch.setattr("control.session.execute_centered_circle_behavior", circle_during_link_loss)
        with pytest.raises(asyncio.CancelledError, match="connection lost"):
            async with FlightSession(adapter=adapter, directory=tmp_path) as session:
                await MissionExecutor(session).execute(plan, confirmed=True)

    asyncio.run(scenario())
    records = events(tmp_path)
    assert started_steps(records) == [1, 2]
    assert adapter.calls.count("land") == 1
    assert adapter.calls.index("configure_failsafe") < adapter.calls.index("arm")
    assert event(records, "mission_landing_unconfirmed")["error"] == "ConnectionError('link unavailable')"
    final = event(records, "mission_finished")
    assert final["status"] == "interrupted"
    assert final["connection_lost"] is True
    assert final["final_state"] == {"armed": None, "landed_state": None, "flight_mode": None}


def test_disarm_alone_does_not_confirm_landing(plan, adapter, tmp_path, monkeypatch):
    async def disarmed_in_air():
        adapter.calls.append("land")
        adapter.measured = replace(adapter.measured, armed=False, flight_mode="LAND")

    monkeypatch.setattr(adapter, "land", disarmed_in_air)
    monkeypatch.setattr("control.session.LANDING_TIMEOUT_S", 0.0)

    async def scenario():
        async with FlightSession(adapter=adapter, directory=tmp_path) as session:
            return await MissionExecutor(session).execute(plan, confirmed=True)

    result = asyncio.run(scenario())
    assert result.status == "failed"
    assert result.final_state.armed is False
    assert result.final_state.landed_state is LandedState.IN_AIR
    assert result.landing_error is not None
    assert adapter.calls.count("land") == 1
    assert event(events(tmp_path), "mission_finished")["final_state"]["landed_state"] == "in_air"
