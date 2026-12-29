# Setup guide

## 1. Install what Friday needs

1. **NVIDIA driver.** Open a terminal and type `nvidia-smi`. If it shows your graphics card, you're set.
   Otherwise get the driver from [nvidia.com](https://www.nvidia.com/drivers).
2. **Python 3.12 (64-bit)** from [python.org](https://www.python.org/downloads/windows/).
   Tick *Add python.exe to PATH*. Other versions are refused, because the parts are tested only with 3.12.
3. **Ollama** from [ollama.com/download](https://ollama.com/download). Friday was tested with 0.40.26.
   You don't need to download a model yourself.
4. **Git** from [git-scm.com](https://git-scm.com/download/win), or use *Code → Download ZIP* on GitHub.

## 2. Get Friday

Choose a drive with 7 GB free. Everything Friday downloads stays in this folder.

```bat
git clone https://github.com/Pramesh-Bhurtel/friday.git
cd friday
```

## 3. Run setup

Double-click **`setup.bat`**, or run it in the terminal. It:

1. makes a private Python environment in `.venv`
2. downloads five voices and the hearing model, and checks each file's SHA-256
3. downloads the wake word model
4. copies two NVIDIA files from Ollama (or downloads them if Ollama doesn't have them)
5. downloads the AI model `qwen3.5:2b` into `models\ollama`, apart from your own Ollama models
6. puts a **Friday** shortcut on your desktop

If it stops, run it again. Finished parts are skipped and broken downloads continue.

| Option | What it does |
|---|---|
| `.\setup.bat --check` | reports what is missing, changes nothing |
| `.\setup.bat --no-shortcut` | doesn't make the desktop shortcut |

## 4. First start

1. Double-click **Friday** on the desktop, or `friday-page.bat`. A black window and a browser page open.
   Keep the black window open: it is Friday.
2. Type `open calculator`. This works without the AI.
3. Press **Talk** and say "volume thirty". The first time takes longer, while the hearing model loads.
4. Ask "why is the sky blue?" to load the AI model.
5. Type `delete` and the name of a test file on your desktop. In practice mode nothing is really deleted.

If Windows blocks the microphone, type `mic settings` and allow desktop apps to use it.

## Problems

| What you see | What to do |
|---|---|
| "Friday needs 64-bit Python 3.12" | Install 3.12. It can sit beside other versions. |
| "No NVIDIA graphics card … was found" | Install the NVIDIA driver. Friday can't hear or think without an NVIDIA card. |
| "Ollama is not installed" | Install Ollama, open a new terminal and run setup again. |
| A download stops | Run setup again. It continues. |
| "Memory is too low" | Close some apps or browser tabs. Simple typed commands still work. |
| It doesn't hear you | Type `mics`, pick the right one (`mic 1`), then check `mic settings`. |
| Ctrl+Alt+U does nothing | Another app uses it. Friday says so when it starts. |
| The page says Closed | Type `page` in the black window, or start Friday again. |
| The shortcut is gone | Run `.venv\Scripts\python.exe -m friday.desktop` in this folder. |
| You moved the folder | Delete `.venv`, then run setup again. |

AI start-up details are in `.cache\ollama.log`.

## Update

Close Friday, then run:

```bat
git pull
.\setup.bat
```

## Uninstall

1. Close Friday.
2. Delete the **Friday** shortcut and this folder. Programs, models and settings are all inside it.
3. Remove Ollama in Windows Settings only if nothing else uses it.
