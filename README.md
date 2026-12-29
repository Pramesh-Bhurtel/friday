# Friday

A voice assistant for Windows that runs entirely on your own PC. Speech recognition, the AI
model and the voice are all local: nothing you say is saved or sent anywhere. Friday goes
online only when you ask it to open a website or search the web.

![Friday asking for approval before running a command](docs/images/confirm.png)

## What it can do

- Open apps and websites, and search the web
- Find files, and move files from Desktop or Downloads to the Recycle Bin
- Change the volume, run PowerShell commands, shut down or restart the PC
- Answer questions and work out requests said in your own words

You can press **Talk**, press **Ctrl+Alt+U** in any app, say **"Friday, …"** or type.

## Safe by design

- Deleting, running commands, shutting down and leaving practice mode always ask first.
- Only a real mouse click or typing `confirm` approves. **Speech never can**, and neither can the AI.
- It always starts in **practice mode**, where risky actions are only pretended.
- The wake word is off at every start, and a sign shows whenever the microphone is on.

## What you need

| | |
|---|---|
| Windows | 11 (64-bit) |
| Graphics card | NVIDIA with about 4 GB of memory or more, and a current driver |
| RAM | 8 GB or more, with about 1 GB free when the AI loads |
| Disk | 7 GB free |
| Python | 3.12, 64-bit |
| Ollama | installed from [ollama.com](https://ollama.com/download) |

Built and tested on one laptop: Ryzen 5 8645HS, 8 GB RAM, RTX 4050 (6 GB). Other PCs are untested.

## Quick start

```bat
git clone https://github.com/Pramesh-Bhurtel/friday.git
cd friday
.\setup.bat
```

Setup downloads about 3.5 GB the first time. Then double-click **Friday** on your desktop.
The [setup guide](docs/SETUP.md) has every step and fixes for common problems.

## Documentation

- [Setup guide](docs/SETUP.md): install, update, uninstall, fix problems
- [Using Friday](docs/USING.md): commands, approvals and settings
- [How it works](docs/HOW-IT-WORKS.md): the parts, the safety rules, memory use and tests
- [Third-party licences](THIRD-PARTY.md): voices, models and libraries

## Known limits

- English only.
- The wake word sometimes misses you, and "Friday" on its own can wake it by accident. It then only listens.
- The AI model is small and sometimes picks the wrong app or gets a fact wrong. Short commands such as `open calculator` skip the AI.
- Hearing is sometimes wrong. Friday shows what it heard before acting, and asks again when unsure.

## Licence

Copyright (C) 2026 Pramesh-Bhurtel

Friday is free software under the [GNU General Public License, version 3](LICENSE) only. You may use, change and
share it. If you pass on Friday or a changed version, you must share its source code under the same licence.
It comes with no warranty.

The voices, models and libraries it uses have their own licences: see [THIRD-PARTY.md](THIRD-PARTY.md).
