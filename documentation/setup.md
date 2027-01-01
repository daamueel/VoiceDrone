# VoiceDrone setup

Use Windows for VoiceDrone and WSL2 Ubuntu for PX4 and Gazebo. A keyboard
dry run only needs the Windows environment. The verified simulator stack
is Ubuntu 24.04 under WSL2, PX4 v1.17.0, Gazebo Sim 8.15.0, Python 3.11,
and MAVSDK 3.17.2. The dated flight results are in [Verification](verification.md).

## Set up Windows

In an Anaconda-enabled shell at the repository root, create the environment
once. Activate it each time you open a new shell.

```powershell
conda create -n voicedrone python=3.11
conda activate voicedrone
python -m pip install -r documentation/requirements.txt
python -m pip install --no-deps -e .
python -m pip check
```

If the environment already exists, begin with `conda activate voicedrone`.
You can also use `conda run -n voicedrone` with the Conda executable for
your installation. An unactivated PowerShell may resolve `python` to a
Windows app alias.

## Preview and test without flying

Run `voicedrone-control` and enter
`mission takeoff to two meters then circle radius five`. Review the full
plan, then type `Y` to simulate it or `N` to skip. Type `exit` to close the
controller. A dry run checks the request and simulated state transitions.

Run the automated suite from the Windows project environment:

```powershell
python -m pytest -q
```

The mission request and plan tests run without PX4 or a microphone.
Executor, keyboard, and voice tests use fake inputs or adapters for
recovery, confirmation, and audio buffering. See [Voice control](voice_control.md)
for microphone and offline transcript previews.

## Set up PX4 in WSL

- Distribution: Ubuntu 24.04.4 LTS under WSL2
- PX4: v1.17.0 at `~/PX4-Autopilot`
- PX4 commit: `d6f12ad1c4f70ad3230afd7d86e971421e02fef4`
- Gazebo: Harmonic / Gazebo Sim 8.15.0
- PX4 Gazebo models submodule:
  `b6127f4ec20de867e215fb5f78ae88b80f371909`

The checkout can be reproduced with:

```bash
git clone --branch v1.17.0 --recurse-submodules \
  https://github.com/PX4/PX4-Autopilot.git ~/PX4-Autopilot
cd ~/PX4-Autopilot
bash Tools/setup/ubuntu.sh --no-nuttx
```

Select the Ubuntu distribution explicitly from Windows:

```powershell
wsl.exe -d Ubuntu-24.04
```

## Launch visible Gazebo x500

From Ubuntu 24.04:

```bash
cd ~/PX4-Autopilot
make px4_sitl gz_x500
```

The first build is substantial. A successful launch reaches the `pxh>` prompt,
prints `Startup script returned successfully`, reports Gazebo world `default`
as ready, and connects `gz_bridge` to model `x500_0`. The model can be checked
from a second Ubuntu shell with:

```bash
gz model --list
```

The verified result contains `ground_plane` and `x500_0`. Warnings about the
model's `gz_frame_id` elements are non-fatal with the verified Gazebo version.

## Route PX4 telemetry to Windows

On the verified WSL2 NAT setup, PX4 initially sends its onboard MAVLink
stream to WSL localhost. After PX4 reaches the `pxh>` prompt, route the
stream to the Windows side of the WSL network.

First, find the current gateway in a separate Ubuntu 24.04 shell:

```bash
ip route show default
```

Use the gateway shown on the current system. WSL can assign a different
address after a restart.

At the PX4 `pxh>` prompt, replace `<windows-wsl-gateway>` with that gateway:

```text
mavlink stop -u 14580
mavlink start -x -f -u 14580 -r 4000000 -m onboard -o 14540 -t <windows-wsl-gateway>
mavlink status
```

This is a runtime-only change; it does not modify PX4 parameters or
`.wslconfig` and must be repeated after each fresh SITL launch. The relevant
ports and addresses are:

- PX4/WSL source and receive port: UDP `14580`
- MAVSDK/Windows receive port: UDP `14540`
- MAVSDK connection URL: `udpin://0.0.0.0:14540`

## Interactive keyboard and voice sessions

Run `commander status` at the PX4 prompt to check for `Disarmed`. With the
MAVLink route in place, use an interactive Windows console in the project
environment and start one controller:

```powershell
voicedrone-control --sitl
voicedrone-voice --sitl --device 1
```

The keyboard controller accepts individual commands immediately. The voice
controller asks for Enter once, then keeps the microphone open and transcribes
each completed phrase. A typed or spoken request beginning with `mission`
shows the full plan and requires fresh landed and disarmed telemetry. Use an
interactive Windows console to type `Y` or `y`, followed by Enter, once for
the whole mission. Any other response skips it. The executor checks state
again before arming. `L` without Enter requests immediate landing during an
active step. `Q` stops the voice listener after the mission. See
[Voice control](voice_control.md#spoken-circle-missions).

## Individual commands

`circle` and `circle radius 5` point the drone toward the center throughout
the circle. `fixed yaw circle radius 5` holds its starting heading. `up`,
`down`, `forward`, `backward`, `left`, and `right` default to 0.5 m. For example,
`up five meters` and `right 2 meters` select explicit distances. Horizontal
moves use the nose heading measured at the start of each move and hold that
heading. Left and right move sideways relative to the nose.

Down is rejected if its requested distance would leave less than 0.25 m above
the takeoff plane, based on current position telemetry; use `land` for the
final descent. These movements have no obstacle avoidance and are currently
limited to verified Gazebo x500 SITL.

## Shut down

Use `exit` in the keyboard controller or `Q` while the voice controller is
listening. Verify landed and disarmed with the final state and PX4
`commander status`. If landing cannot be confirmed, inspect the simulator
and PX4 state before stopping the simulator.

The shared session sets PX4's offboard-loss (`COM_OBL_RC_ACT=4`) and
data-link-loss (`NAV_DLL_ACT=3`) actions to Land before arming. Restore
previous values at the PX4 prompt if needed. Then stop the simulator:

1. Enter `shutdown` at the PX4 `pxh>` prompt and wait for `Exiting NOW.`
2. Press `Ctrl+C` once in the original launch terminal to stop the remaining
   Gazebo server and GUI processes owned by `make`.

Afterward, the following command should produce no simulator processes:

```bash
pgrep -a -f 'build/px4_sitl_default/bin/px4|gz sim --verbose=1|gz sim -g'
```

## Inspect a run

The controller prints the paths to its telemetry CSV and command record.
Generate a north/east path plot using the printed CSV filename:

```powershell
voicedrone-analyze 'logs\sitl_<timestamp>_<session>.csv'
```

For flight metrics, logs, and the scope of the live tests, see
[Verification](verification.md#verified-typed-and-spoken-missions).
