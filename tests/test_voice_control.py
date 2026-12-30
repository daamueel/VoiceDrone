"""Voice previews use the shared parser and cannot execute flight actions."""

import asyncio
from collections.abc import Iterator
import json
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from control.commands import CircleBehavior, CircleCommand, LandCommand, MoveCommand, MoveDirection, TakeoffCommand
from control.session import FlightResult, FlightSession
from test_flight_session import FakeAdapter
from voice import continuous
from voice.run_voice import (
    main, preview_transcript, run_voice_preview, run_voice_sitl, show_preview,
)


@pytest.mark.parametrize(
    ("transcript", "expected"),
    [
        ("Take off to 5 meters", TakeoffCommand(5.0)),
        ("circle, radius 5", CircleCommand(radius_m=5.0)),
        ("land", LandCommand()),
        ("up five meters", MoveCommand(MoveDirection.UP, 5.0)),
        ("backward", MoveCommand(MoveDirection.BACKWARD)),
        ("left", MoveCommand(MoveDirection.LEFT)),
        ("right two meters", MoveCommand(MoveDirection.RIGHT, 2.0)),
    ],
)
def test_live_style_transcript_uses_keyboard_parser(transcript, expected) -> None:
    preview = preview_transcript(transcript)
    assert preview.command == expected
    assert preview.rejection is None
    if isinstance(preview.command, CircleCommand):
        assert preview.command.behavior is CircleBehavior.CENTRIPETAL


@pytest.mark.parametrize(
    ("transcript", "radius"),
    [
        ("circle, radius 5", "5.000"),
        ("circle five meters wide", "2.500"),
        ("five-meter circle", "2.500"),
    ],
)
def test_circle_confirmation_paraphrases_radius_with_transcript(
    transcript: str, radius: str,
) -> None:
    output: list[str] = []
    show_preview(preview_transcript(transcript), execution_enabled=True, output_fn=output.append)

    confirmation = next(line for line in output if line.startswith("Confirmation:"))
    assert f'Transcript "{transcript}"' in confirmation
    assert f"{radius} m radius and 1.000 m/s" in confirmation
    assert "one clockwise, inward-facing circle" in confirmation
    assert "return to its airborne start and remain airborne in PX4 SITL" in confirmation
    assert "Type Y to execute, or N to skip it." in confirmation


def test_forward_confirmation_describes_heading_reference() -> None:
    output: list[str] = []
    show_preview(preview_transcript("forward five meters"), execution_enabled=True, output_fn=output.append)
    assert "move forward 5.000 m along the nose heading measured when the move starts" in "\n".join(output)


def test_left_confirmation_describes_sideways_move() -> None:
    output: list[str] = []
    show_preview(preview_transcript("left"), execution_enabled=True, output_fn=output.append)
    assert "move left 0.500 m sideways relative to the nose heading" in "\n".join(output)


@pytest.mark.parametrize(
    "transcript",
    [
        "",
        "Hey cough",
        "so called radius 5",
        "takeoff, take off",
        "takeoff and land",
        "clockwise counterclockwise circle radius 5",
        "fixed yaw side circle radius 5",
    ],
)
def test_unknown_repeated_or_ambiguous_transcript_is_rejected(transcript) -> None:
    preview = preview_transcript(transcript)
    assert preview.command is None
    assert preview.rejection


def test_microphone_preview_only_shows_commands_and_rejections() -> None:
    class FakeMicrophone:
        def __init__(self) -> None:
            self.utterances = iter((object(), object(), object(), None))
            self.paused = False
            self.resumes = 0

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.paused = True

        async def next_utterance(self, *, key_fn):
            assert not self.paused
            self.paused = True
            return next(self.utterances)

        def resume(self):
            self.paused = False
            self.resumes += 1

    class FakeRecognizer:
        def __init__(self) -> None:
            self.transcripts: Iterator[str] = iter(("takeoff", "", "takeoff and land"))
            self.microphone = FakeMicrophone()

        def input_device(self):
            return 1, "Test microphone"

        def open_stream(self, *, max_utterance_s):
            assert max_utterance_s == 2.0
            return self.microphone

        def transcribe_audio(self, audio):
            return SimpleNamespace(text=next(self.transcripts), rms=0.02, peak=0.2)

    recognizer = FakeRecognizer()
    output: list[str] = []
    status = run_voice_preview(
        recognizer, max_utterance_s=2.0,
        input_fn=lambda _: "", output_fn=output.append,
    )

    assert status == 0
    assert recognizer.microphone.resumes == 3
    assert "Parsed command: takeoff" in output
    assert any(line.startswith("Rejected:") for line in output)
    assert "Flight action: none (preview only)" in output
    assert "Flight action: none (rejected)" in output


def test_preview_can_quit_before_opening_microphone() -> None:
    class FakeRecognizer:
        def input_device(self):
            return 1, "Test microphone"

        def open_stream(self, **_):
            pytest.fail("microphone opened before Enter")

    assert run_voice_preview(FakeRecognizer(), input_fn=lambda _: "q") == 0


@pytest.mark.parametrize(
    ("decline", "accept"),
    [("n", "y"), ("N", "Y"), ("YES", "Y"), ("CANCEL", "y")],
)
def test_sitl_voice_requires_confirmation_for_each_spoken_command(
    decline: str, accept: str,
) -> None:
    class FakeMicrophone:
        def __init__(self) -> None:
            self.utterances = iter((object(), object(), object(), object(), None))
            self.paused = False
            self.resumes = 0

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.paused = True

        async def next_utterance(self, *, key_fn):
            assert not self.paused
            self.paused = True
            return next(self.utterances)

        def resume(self):
            self.paused = False
            self.resumes += 1

    class FakeRecognizer:
        def __init__(self) -> None:
            self.transcripts = iter(("takeoff", "", "takeoff and land", "circle radius 5"))
            self.microphone = FakeMicrophone()

        def input_device(self):
            return 1, "Test microphone"

        def open_stream(self, *, max_utterance_s):
            assert max_utterance_s == 2.0
            return self.microphone

        def transcribe_audio(self, audio):
            return SimpleNamespace(text=next(self.transcripts), rms=0.02, peak=0.2)

    class FakeSession:
        instance = None

        def __init__(self, *, input_type):
            assert input_type == "voice"
            self.log = SimpleNamespace(path="test.csv")
            self.record_path = "test.jsonl"
            self.executed = []
            self.confirmations = []
            self.rejections = []
            FakeSession.instance = self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        def record_voice_transcript(self, text):
            pass

        def record_voice_confirmation(self, accepted):
            self.confirmations.append(accepted)

        def record_rejection(self, text, reason):
            self.rejections.append(text)

        async def execute(self, command):
            assert recognizer.microphone.paused
            self.executed.append(command)
            return FlightResult("complete")

    recognizer = FakeRecognizer()
    answers = iter(("", decline, accept))
    output: list[str] = []
    status = asyncio.run(run_voice_sitl(
        recognizer, max_utterance_s=2.0,
        input_fn=lambda _: next(answers), output_fn=output.append,
        session_factory=FakeSession,
    ))

    assert status == 0
    assert recognizer.microphone.resumes == 4
    assert FakeSession.instance.executed == [CircleCommand(radius_m=5.0)]
    assert FakeSession.instance.confirmations == [False, True]
    assert FakeSession.instance.rejections == ["takeoff and land"]
    assert "Cancelled; no flight action was taken." in output
    assert "Each spoken command requires typed Y before execution." in output
    assert any(line.startswith("Confirmation: Transcript") for line in output)


@pytest.mark.parametrize("transcript", ["takeoff", "mission circle"])
def test_supplied_transcript_cannot_enable_sitl_execution(monkeypatch, transcript) -> None:
    monkeypatch.setattr(sys, "argv", ["voicedrone-voice", "--sitl", "--transcript", transcript])
    with pytest.raises(SystemExit) as exit_result:
        main()
    assert exit_result.value.code == 2


def test_supplied_mission_transcript_shows_full_plan_without_microphone(monkeypatch, capsys) -> None:
    transcript = "Mission, circle five meters wide!"
    monkeypatch.setattr(sys, "argv", ["voicedrone-voice", "--transcript", transcript])
    monkeypatch.setattr(
        "voice.run_voice.MicrophoneRecognizer", lambda **_: pytest.fail("microphone opened"),
    )
    main()

    output = capsys.readouterr().out
    assert transcript in output
    assert "1. Take off to 0.5 m" in output
    assert "Radius 2.5 m (5.0 m diameter)" in output
    assert "3. Land and wait for disarm." in output
    assert "Flight action: none (preview only)" in output


@pytest.mark.parametrize("answer", ["N", "y"])
def test_spoken_mission_shares_confirmation_and_resumes_without_stale_audio(
    answer, tmp_path, monkeypatch,
) -> None:
    mission = "Mission, take off to two meters then circle radius five!"
    transcripts = (" ", "Hello there", "mission clockwise counterclockwise circle", mission, "status")
    transcribed = []
    streams = []

    class InputStream:
        def __init__(self, *, callback, **_):
            self.callback = callback
            self.closed = False
            streams.append(self)

        def start(self):
            pass

        def stop(self):
            pass

        def close(self):
            self.closed = True

    class Detector:
        def reset(self):
            pass

        def push(self, chunk):
            return chunk

    def feed(sample):
        audio = np.full((continuous.CHUNK_SAMPLES, 1), sample, dtype=np.float32)
        streams[0].callback(audio, continuous.CHUNK_SAMPLES, None, None)

    class Microphone(continuous.ContinuousMicrophone):
        samples = iter(range(len(transcripts)))

        async def next_utterance(self, *, key_fn):
            sample = next(self.samples, None)
            if sample is None:
                return await super().next_utterance(key_fn=lambda: "q")
            feed(sample)
            if transcripts[sample] == mission:
                feed(99)  # Queued before the completed phrase pauses listening.
            return await super().next_utterance(key_fn=key_fn)

    class Recognizer:
        def input_device(self):
            return 1, "Test microphone"

        def open_stream(self, **_):
            return Microphone(device=1, detector=Detector())

        def transcribe_audio(self, audio):
            sample = int(audio[0])
            transcribed.append(sample)
            assert sample != 99
            return SimpleNamespace(text=transcripts[sample], rms=0.02, peak=0.2)

    monkeypatch.setattr(continuous.sd, "InputStream", InputStream)
    adapter = FakeAdapter()
    send = adapter.send
    land = adapter.land

    async def send_while_audio_arrives(point):
        feed(99)
        await send(point)

    async def land_while_audio_arrives():
        feed(99)
        await land()

    async def settle(_adapter, _log, behavior, reference, *_limits):
        return behavior.point_at(behavior.duration, reference)

    async def circle(_adapter, _log, behavior, reference, *_limits):
        return behavior.return_point_at(behavior.return_duration, reference)

    monkeypatch.setattr(adapter, "send", send_while_audio_arrives)
    monkeypatch.setattr(adapter, "land", land_while_audio_arrives)
    monkeypatch.setattr("control.session.execute_takeoff", settle)
    monkeypatch.setattr("control.session.execute_centered_circle_behavior", circle)

    output = []
    prompts = []

    def read(prompt):
        prompts.append(prompt)
        if prompt.startswith("Press Enter"):
            return ""
        if "entire mission" in prompt:
            assert {"send", "arm", "land"}.isdisjoint(adapter.calls)
            preview = output[-1]
            assert mission in preview
            assert "1. Take off to 2.0 m" in preview
            assert "Radius 5.0 m" in preview
            assert preview.endswith("Planned finish: landed and disarmed")
            feed(99)  # Audio received during keyboard confirmation.
            return answer
        assert prompt.startswith("Type Y to execute, or N to cancel")
        return "y"

    status = asyncio.run(run_voice_sitl(
        Recognizer(), input_fn=read, output_fn=output.append, key_fn=lambda: None,
        session_factory=lambda **kwargs: FlightSession(adapter=adapter, directory=tmp_path, **kwargs),
    ))

    assert status == 0
    assert len(prompts) == 3  # Start listening, one mission confirmation, then status.
    assert transcribed == list(range(len(transcripts)))
    assert streams[0].closed
    accepted = answer == "y"
    assert adapter.calls.count("arm") == adapter.calls.count("land") == int(accepted)
    if not accepted:
        assert "send" not in adapter.calls
    record_file = next(tmp_path.glob("control_*_voice.jsonl"))
    records = [json.loads(line) for line in record_file.read_text(encoding="utf-8").splitlines()]
    assert [r["text"] for r in records if r["event"] == "voice_transcript"] == list(transcripts[1:])
    assert [r["text"] for r in records if r["event"] == "rejected"] == list(transcripts[1:3])
    confirmations = [r for r in records if r["event"] == "mission_confirmation"]
    assert [(r["input_type"], r["accepted"]) for r in confirmations] == [("voice", accepted)]
    finished = next(r for r in records if r["event"] == "mission_finished")
    assert finished["status"] == ("completed" if accepted else "skipped")
    assert finished["final_state"]["armed"] is False
