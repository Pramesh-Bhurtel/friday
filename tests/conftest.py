import pytest
from friday import config, server, voice


@pytest.fixture(autouse=True)
def silent(monkeypatch, tmp_path):
    """Tests never make noise and never change your real settings."""
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(server, "POLL_SECONDS", 0.02)
    monkeypatch.setattr(voice.ctypes.windll.winmm, "PlaySoundW", lambda *a: 1)
