# How it works

```text
 Talk / hotkey / wake word          typing (window or page)
            |                                |
   microphone -> Whisper (GPU)               |
            |     unsure? ask again          |
            +---------------+----------------+
                            |
                  fixed rules (rules.py)
                            |  no match
                  AI model (brain.py, GPU)
                            |  suggests one allowed action
                  Gate (safety.py): risky? ask first
                            |
                  action (actions.py) -> spoken reply (Piper)
```

## Code

The Python package is called `ultron`, the project's first name.

| File | Job |
|---|---|
| `__main__.py` | the black window; starts and closes everything |
| `assistant.py`, `rules.py` | turn a request into an action |
| `brain.py`, `llm.py` | the AI's instructions, and its private Ollama server |
| `safety.py` | the Gate that every risky action passes through |
| `actions.py` | apps, websites, files, volume, commands, power |
| `listen.py`, `whisper_worker.py` | microphone and speech recognition |
| `wake.py`, `wake_worker.py` | the wake word |
| `voice.py`, `piper_worker.py` | the voice |
| `session.py`, `server.py`, `web/` | shared state and the page |
| `desktop.py` | hotkey, single copy, desktop shortcut |
| `helper.py` | runs a model in its own process |
| `config.py` | settings and limits |

## Safety rules

- The AI can only suggest an action from a fixed list. It can't approve one.
- Each approval belongs to one exact action, works once and runs out.
- Speech is never accepted as approval, and Friday doesn't listen while it speaks.
- The page is reachable only from this PC and needs a new secret at every start. Other websites are blocked.
- Recordings stay in memory and are never saved.

## Memory

Models load when first needed and unload when idle. Friday checks free memory first and warns instead of
loading when it is low. Each model runs in its own process inside a Windows job, so closing or crashing
leaves nothing behind. Measured on the test laptop:

| Loaded | Graphics memory |
|---|---|
| Voice only | 0 MB (54 MB of RAM) |
| Voice and AI | about 2,100 MB |
| Voice, AI and hearing | about 2,700 MB |

## Tests

```bat
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest tests -q -n 4
```

These are silent and change nothing real. The `tests\live_*` files check the real models, microphone and
page, and run one at a time:

| File | Checks |
|---|---|
| `live_ai_check.py` | the AI understands requests and can't get past the Gate |
| `live_voice_check.py`, `live_listen_check.py` | voice (plays real sound) and hearing (computer-made speech, no microphone) |
| `live_mic_check.py` | the real microphone |
| `live_wake_check.py` | the wake word; plays sound and needs *Stereo Mix* |
| `live_page_check.mjs` | the page in Edge; needs Node.js |
| `live_whole_check.py` | the whole program starts and closes cleanly |

Some of them use extra voices or recordings that are not part of this repository.
