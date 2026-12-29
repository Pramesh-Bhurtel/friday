# Using Friday

## Start and stop

- **Start:** double-click **Friday** on the desktop. `friday.bat` starts it without the page; type `page` to open it later.
- **Stop:** press **Close Friday** on the page, type `quit`, or close the black window. All parts stop and
  the memory is freed. Closing only the browser tab doesn't stop it.
- Friday doesn't start with Windows, and only one copy runs at a time.

## Talk to it

- **Talk** button, **Enter** in the black window, or **Ctrl+Alt+U** in any app.
  Press again to finish early, or to stop it speaking.
- **Wake word** switch, or type `wake word on`. Then say "Friday, open calculator". Start with the name:
  "See you on Friday" is ignored. It is off every time Friday starts. While it is on, the microphone is on.
- Whenever the microphone is on, the page shows a green **MIC ON** sign and the window title starts with **MIC ON**.
- Or type.

## Commands

| Type or say | What happens |
|---|---|
| `open calculator`, `open youtube`, `go to wikipedia.org` | opens an app or website |
| `google weather today` | searches the web |
| `find budget` | finds files by name |
| `volume 30`, `volume up`, `mute`, `unmute` | changes the PC's sound |
| `delete NAME` or `delete FULL PATH` | asks, then moves it to the Recycle Bin |
| `run COMMAND` | asks, then runs a PowerShell command |
| `shut down`, `restart` | asks, then counts down 30 seconds; `cancel` stops it |
| `memory` | shows memory use |
| `unload everything` | frees memory at once |
| `help` | shows examples (black window) |

These work without the AI. Anything else goes to the AI, for example "it's too loud in here".

## Approving risky actions

Deleting, running commands, shutting down, restarting and switching to real mode always ask first.
Only a **mouse click on Confirm** or **typing `confirm`** approves. Speech never can.
You have 20 seconds after Friday finishes speaking.

- **Practice mode** (always on at start): risky actions are only pretended.
- **Real mode:** press *Switch to real mode* or type `real mode`, then approve the warning.
  Go back with `practice mode`, or by closing Friday.
- Deleting works only inside Desktop and Downloads. A folder that OneDrive syncs is left out automatically.

## Settings

Friday remembers these in `settings.json`:

| Type | What it does |
|---|---|
| `voices`, then `voice 2` | chooses a voice |
| `mute voice` / `unmute voice` | silences Friday, not the PC |
| `mics`, then `mic 1` | chooses the microphone |
| `mic settings` | opens the Windows microphone page |

Limits and timings are in `friday\config.py`. Close Friday before editing it. File search looks in your
user folder and on drive `E:` if there is one; change `SEARCH_ROOTS` to search elsewhere.
