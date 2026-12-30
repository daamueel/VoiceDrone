# Local speech transcription

Step 6 provides transcription without command parsing or flight execution.
The microphone samples stay in memory and are discarded after each attempt.
The selected model is `small.en`, running on CPU with int8 requested. `base.en`
remains available through `--model base.en`.

From the `voicedrone` Windows environment at the repository root:

```powershell
python -m voice.run_transcription --device 1 --duration 6
```

Press Enter, speak during the six-second capture, and read the transcript and
input level. Type `q` to quit. The Realtek microphone array was device 1 when
tested; check `python -m sounddevice` if Windows changes the device indices.
The tool does not import the command parser, flight session, or MAVSDK.

On 2026-11-09, `base.en` recognized `Take off to 5 meters` and `land, land`, but
heard `Hey cough` for `takeoff` and twice missed `circle` (`So cool radius 5`
and `So Colby`). Vocabulary hints improved `small.en` on the same Realtek input:

| Spoken phrase | `small.en` transcript |
| --- | --- |
| circle radius five | `circle, radius 5` |
| takeoff, repeated | `takeoff, take off` |
| land | `land` |

With the same hints, `base.en` still returned only `radius 5` for `circle radius
five`, so `small.en` is the default. A four-second near-silent microphone
capture returned no transcript (RMS 0.000015, peak 0.000092). Voice activity
detection filters silence; without it, an earlier synthetic silence sample
produced `You`. Transcription can still miss words, so later steps must reject
unknown text and require keyboard confirmation before any flight action.

The downloaded `small.en` model is cached outside the repository at
`C:\Users\daamu\.cache\huggingface\hub\models--Systran--faster-whisper-small.en\snapshots\d1d751a5f8271d482d14ca55d9e2deeebbae577f`.

## Command preview (step 7)

The preview tool sends each transcript to the same deterministic parser used
by keyboard control. It prints the parsed command and effective parameters or
the rejection reason, then states that no flight action was taken. It does not
create a flight session or connect to PX4.

```powershell
python -m voice.run_voice --device 1
python -m voice.run_voice --transcript "circle, radius 5" --transcript "takeoff and land"
```

For the microphone form, press Enter once to start continuous listening. The
microphone stays open until `Q` stops the session. Streaming Silero VAD waits
for a completed phrase before Whisper transcribes it; no provisional word can
become a command. Blank transcripts are ignored. `--max-utterance` defaults to
10 seconds and caps one phrase; `--duration` remains an alias for this cap, not
a fixed recording window. The separate `run_transcription` tool above still
uses fixed captures. The second form previews supplied text without opening
the microphone. In a live microphone check on 2026-11-09, `takeoff to 5 meters`
became a takeoff preview at 5.000 m; `take off and land` was rejected. Two spoken
circle tries were heard as `so` and `so cool` and were rejected. A supplied
transcript of `circle, radius 5` correctly previews the centered inward-facing
circle at 5.000 m radius, 1.000 m/s speed, and 31.416 s duration. Live recognition of
`circle` is still inconsistent even though one step 6 capture succeeded.

Circle phrases with an explicit `radius` use that value as the radius. A number
without `radius` is the diameter: `five-meter circle`, `circle five meters
wide`, and `circle 5` each select a 2.5 m radius. A bare `circle` keeps the
0.5 m default radius. The confirmation preview repeats the transcript and
states the interpreted radius and speed before `Y` can execute a command.

## Keyboard confirmation and SITL gate (step 8)

To enable spoken commands against the same persistent session used by keyboard
control, launch PX4 v1.17.0 with Gazebo x500 and route its MAVLink stream to
Windows as described in `setup.md`, then run:

```powershell
python -m voice.run_voice --sitl --device 1
```

Press Enter once to begin listening. Speech detection runs on incoming audio
and Whisper transcribes a phrase after its ending pause. Blank or unsupported
phrases do not prompt for confirmation; listening continues. The program shows
the transcript, parsed command, effective parameters, and
complete action. Type `Y` (or `y`) at the keyboard after that preview to execute
it; `N` (or `n`) cancels it. Any other response also cancels it. On the verified
Windows console, keys entered before the confirmation prompt are discarded.
Rejected transcripts never prompt for confirmation. `--transcript`
remains preview-only and cannot be combined with `--sitl`.

The microphone device remains open during confirmation and flight execution,
but incoming samples are discarded. Listening resumes with an empty buffer
after confirmation, cancellation, or execution. Press `Q` while listening to
end the session; session cleanup lands if airborne. During an active maneuver,
`L` remains the immediate land key. No ASR confidence threshold is used.

Before changing PX4 parameters or arming, the shared session checks
`SYS_AUTOSTART=4001` and `SIM_GZ_EN=1`, the configured Gazebo x500 SITL setup.
The voice CLI has no option for a hardware address. Confirmed commands use the
existing `FlightSession`, including state validation, logs, cancellation,
landing cleanup, and the immediate `L` land key during a maneuver. Records are
named `control_<UTC-timestamp>_voice.jsonl`; raw audio is not saved.

On 2026-11-11, a live disarmed Gazebo x500 connection passed the SITL check.
A simulated `takeoff` transcript was displayed but given no keyboard
confirmation. The voice record logged `accepted: false`, had no requested
flight command, and PX4 remained disarmed.

## Spoken circle missions

After starting visible x500 SITL and routing telemetry to Windows, open an
interactive Windows console and run `voicedrone-voice --sitl --device 1`. If the
input device index has changed, use `python -X utf8 -m sounddevice` to list devices.

1. Press Enter once to start the microphone listener. Say the full request in
   one phrase, for example `mission takeoff to two meters then circle radius five`.
2. Pause after speaking. Speech activity detection closes the phrase after
   about 0.72 seconds of quiet. Whisper transcribes the phrase and the same
   parser used for typed input checks the transcript. Blank, unrelated, and
   ambiguous phrases trigger no flight action.
3. Check the displayed transcript, altitude, radius, direction, and all three
   steps. The vehicle must be landed and disarmed. Type `Y` or `y` and press
   Enter once for the entire mission. Any other response skips it. A transcript
   of `circle radius five` without `mission` requests a single airborne circle.
4. Use `L` without Enter to request landing during the mission. The microphone
   discards audio during confirmation and execution, then resumes with an empty
   buffer. Press `Q` while listening to end the session.

Speech activity detection estimates whether the input contains speech. It has
no speaker identification, and Whisper can mishear words or numbers. Review the
transcript and effective plan on every run. The JSONL record saves the
transcript and the mission outcome. Raw microphone audio stays in memory.

For a preview without a microphone or PX4, use:

```powershell
voicedrone-voice --transcript "Mission, circle five meters wide!"
```

The live microphone run produced `mission, takeoff to 2 meters, then circle,
radius 5`. One keyboard confirmation authorized that whole plan. Gazebo and
PX4 telemetry showed a circle, return, touchdown, and disarm. The listener
resumed after landing and exited on `Q`. The path measurements and artifact
names are listed in [Setup](setup.md#verified-typed-and-spoken-missions).

## Historical spoken takeoff, circle, and land (separate commands)

On 2026-11-11 (Pacific time), PX4 v1.17.0/Gazebo x500 completed a real
microphone sequence with separate spoken commands. The user typed `YES` in the
Codex chat after each preview; that confirmation was relayed to the waiting
CLI. The first capture was silent and rejected without a flight action.

| Spoken command | Transcript | Parsed action | Result |
| --- | --- | --- | --- |
| takeoff | `take off` | takeoff to 0.500 m | settled and remained airborne |
| circle radius five | `circle, radius 5` | clockwise `circle_centripetal`, 5.000 m radius | full circle, closure, and return completed |
| land | `land` | land and wait for disarm | touchdown and disarm completed |

The UTC artifacts are
`logs/control_20261112T015647430226Z_voice.jsonl`,
`logs/sitl_20261112T015647Z_control_20261112T015647430226Z.csv`, and the
matching `_ne.png` path plot. The record contains one accepted confirmation
before each requested command and no unexpected flight command. The CSV has
1,256 rows: 195 takeoff, 154 entry, 642 circle, 47 closure, 154 return, and
64 landing samples. Its final sample is disarmed at -0.012 m down position.

CSV analysis reported a 5.002 m measured mean circle radius against 5.000 m
commanded, 0.025 m radial RMSE, 0.992 m/s measured speed against 1.000 m/s
commanded, and 0.005 m mean altitude error during the circle. The return ended
0.138 m from the airborne center; touchdown was 0.026 m from that center.
PX4 separately reported `Disarmed by landing`. The takeoff settled 0.165 m
short of the 0.500 m commanded gain, within the configured settling criteria.
The voice session exited cleanly, prior PX4 failsafe parameter values were
restored, and PX4/Gazebo and MAVSDK Server were shut down.

### Visible Gazebo rerun

On 2026-11-12 (Pacific time), the spoken sequence was repeated with Gazebo's
GUI running. The user confirmed the x500 simulation window was visible before
arming. The separate microphone captures produced `take off`, `circle, radius
5`, and `land`. Each parsed command was previewed, and the user's `YES` in the
Codex chat was relayed to the waiting CLI. All three commands completed; the
circle returned to its airborne start, and landing ended disarmed. PX4 reported
no failsafe.

The record is `logs/control_20261112T225206697538Z_voice.jsonl`; telemetry is
`logs/sitl_20261112T225206Z_control_20261112T225206697538Z.csv` with a matching
`_ne.png` path plot. CSV analysis found a 4.993 m mean radius against 5.000 m
commanded, 0.025 m radial RMSE, 0.963 m/s mean measured speed, and 0.006 m
mean altitude error during the circle. The return ended 0.126 m from the
airborne center, and touchdown was 0.019 m from it. The takeoff settled
0.158 m below the requested 0.500 m gain, within its configured settling
criteria. The voice CLI exited cleanly, the prior PX4 failsafe parameters were
restored, and PX4/Gazebo and MAVSDK Server were shut down.

### Continuous listening run

On 2026-11-14 (Pacific time), the sequence was repeated with the new
continuous microphone loop and Gazebo GUI visible to the user. Enter started
listening once. The microphone recognized `takeoff`, `circle, radius, 5`, and
`land` as separate complete phrases. Each parsed action appeared with its
effective parameters; the user replied `Y` in the Codex chat, and that choice
was relayed to the CLI for each keyboard confirmation. The circle held a
5.000 m radius and returned to its airborne start. Landing completed and PX4
reported disarm. `Q` then ended the listening session without another Enter.

The artifacts are `logs/control_20261115T010707637902Z_voice.jsonl`,
`logs/sitl_20261115T010707Z_control_20261115T010707637902Z.csv`, and the
matching `_ne.png` path plot. The record contains exactly three transcripts,
accepted confirmations, requests, and completed commands, with no rejection or
failure. CSV analysis found a 4.994 m mean circle radius against 5.000 m
commanded, 0.022 m radial RMSE, 0.935 m/s mean measured speed, and 0.006 m
mean altitude error. The return ended 0.142 m from the airborne center;
touchdown was 0.064 m from it. The takeoff settled 0.166 m below the requested
0.500 m gain, within its configured settling criteria. The last telemetry
sample is disarmed. Prior PX4 failsafe values were restored, and PX4/Gazebo
and MAVSDK Server were shut down.
