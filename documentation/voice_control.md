# Voice control

## Set up the microphone and speech model

Use the Windows `voicedrone` environment. List available audio devices and
use the input index shown for your microphone. The Realtek microphone array
was device 1 in the verified run. The controller requests mono 16 kHz input.

```powershell
python -X utf8 -m sounddevice
```

The controller uses the locally cached `small.en` model on CPU by default.
If it is missing, download it once from the same Python environment before
running the controller:

```powershell
python -c "from faster_whisper.utils import download_model; download_model('small.en')"
```

The optional `--model base.en` also requires that model to be cached. Voice
recognition itself runs locally. Audio samples are held in memory and
discarded. The command record stores completed transcripts.

## Preview without flying

Preview a supplied transcript without opening the microphone:

```powershell
voicedrone-voice --transcript "Mission, circle five meters wide!"
```

For continuous microphone preview, run `voicedrone-voice --device 1` and
press Enter once. Speak, then pause. The preview displays the completed
transcript and its interpretation. Press `Q` to stop. A circle number without
`radius` describes the diameter, so this example gives a 2.5 m radius.

For a fixed capture that only transcribes, run:

```powershell
python -m voice.run_transcription --device 1 --duration 6
```

Press Enter to capture six seconds and see the transcript and input level.
Type `q` to exit. The continuous listener has a separate
`--max-utterance` limit of 10 seconds by default (`--duration` is its alias).
The supplied transcript mode is preview only.

## Spoken circle missions

Start visible x500 SITL and route telemetry to Windows. Use an interactive
Windows console. See [Setup](setup.md#launch-visible-gazebo-x500).

```powershell
voicedrone-voice --sitl --device 1
```

1. Press Enter once to start listening. Speak one request such as
   `mission takeoff to two meters then circle radius five`.
2. Pause after speaking. Speech activity detection closes the phrase after
   about 0.72 seconds of quiet. Whisper transcribes it, then the shared parser
   checks the text. Blank or rejected transcripts do not prompt for approval.
3. Review the transcript and all three steps. Check the altitude, radius, and
   direction. The mission requires landed and disarmed telemetry. Type
   `Y` or `y` and press Enter once to approve the entire plan. Any other
   answer skips it. Without the `mission` prefix, `circle radius five`
   requests one airborne maneuver.
4. Press `L` without Enter to request landing during a mission or maneuver.
   Incoming audio is discarded during transcription, confirmation, and
   flight execution. Listening resumes with an empty buffer. Press `Q`
   while listening to close the session.

Speech detection estimates whether the input contains speech. Whisper can
mishear words or numbers, and the controller has no speaker identification.
If the displayed plan differs from the request, skip it and speak again. If
no transcript appears, check the selected input and try the fixed capture
above. If only part of the mission appears, say the request in one phrase
and pause at the end.

The observed microphone transcript, path measurements, and dated speech
experiments are in [Verification](verification.md).
