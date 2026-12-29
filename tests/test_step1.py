import subprocess, time
from pathlib import Path
import pytest
from friday import actions, config
from friday.assistant import Assistant
from friday.rules import parse
from friday.safety import Gate, Refused, check_command, check_deletable


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Fake Desktop + fake Recycle Bin; nothing real can be touched."""
    root = tmp_path / "Desktop"; root.mkdir()
    binned, ran, power = [], [], []
    monkeypatch.setattr(config, "DELETE_ROOTS", [root])
    monkeypatch.setattr(actions, "recycle", binned.append)
    monkeypatch.setattr(actions, "run_command", lambda c: ran.append(c) or "ok")
    now = [0.0]
    bot = Assistant(practice=False, gate=Gate(20, lambda: now[0]))
    bot.power = actions.Power(0.05, power.append)
    class W: pass
    w = W(); w.__dict__.update(root=root, tmp=tmp_path, binned=binned, ran=ran, power=power, now=now, bot=bot)
    return w


def junction(link, target):
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


def test_risky_actions_wait_for_confirmation(world):
    f = world.root / "a.txt"; f.write_text("x")
    for act, args in [("delete", {"target": "a.txt"}), ("run_command", {"command": "whoami"}), ("shutdown", {}), ("restart", {})]:
        r = world.bot.do(act, **args)
        assert r.pending, r.text
    time.sleep(0.15)
    assert not (world.binned or world.ran or world.power)
    assert str(f) in world.bot.do("delete", target="a.txt").text
    assert "whoami" in world.bot.do("run_command", command="whoami").text


def test_confirm_runs_exactly_once(world):
    r = world.bot.do("run_command", command="whoami")
    world.bot.confirm(r.pending.id); world.bot.confirm(r.pending.id)
    assert world.ran == ["whoami"]


def test_timeout_wrong_id_replaced_and_cancelled(world):
    b = world.bot
    r = b.do("run_command", command="one"); assert b.gate.start_clock(r.pending.id); world.now[0] = 20
    assert "timed out" in b.confirm(r.pending.id).text
    r = b.do("run_command", command="two"); b.confirm("wrong"); b.do("cancel"); b.confirm(r.pending.id)
    old = b.do("run_command", command="three"); b.do("run_command", command="four"); b.confirm(old.pending.id)
    old = b.do("run_command", command="five"); b.do("nonsense"); b.confirm(old.pending.id)
    assert world.ran == []


def test_delete_works_inside_allowed_folder(world):
    f = world.root / "sub" / "a.txt"; f.parent.mkdir(); f.write_text("x")
    r = world.bot.do("delete", target="a.txt"); world.bot.confirm(r.pending.id)
    assert world.binned == [f.resolve()]


def test_delete_refused_outside(world):
    out = world.tmp / "secret.txt"; out.write_text("x")
    sibling = world.tmp / "Desktop2"; sibling.mkdir(); (sibling / "b.txt").write_text("x")
    junction(world.root / "link", sibling)
    for t in [out, world.root / ".." / "secret.txt", world.root, world.tmp, sibling / "b.txt",
              world.root / "link" / "b.txt", world.root / "link", world.root / "missing.txt",
              Path("C:/Windows/notepad.exe"), Path("E:/")]:
        assert world.bot.do("delete", target=str(t)).pending is None, t
    assert world.bot.do("delete", target="b.txt").pending is None


def test_real_roots_exclude_e_drive():
    assert [r.name for r in config.DELETE_ROOTS] == ["Desktop", "Downloads"]
    assert all(str(r).upper().startswith("C:") for r in config.DELETE_ROOTS)
    with pytest.raises(Refused):
        check_deletable(Path(__file__))


def test_ambiguous_or_changed_delete_refused(world):
    for d in "xy":
        (world.root / d).mkdir(); (world.root / d / "same.txt").write_text("x")
    assert world.bot.do("delete", target="same.txt").pending is None
    f = world.root / "c.txt"; f.write_text("x")
    r = world.bot.do("delete", target="c.txt"); f.write_text("changed!")
    assert "changed" in world.bot.confirm(r.pending.id).text
    assert not world.binned


def test_commands_with_hidden_characters_refused():
    for bad in ["dir\nRemove-Item x", "dir \u202e x", "", "a" * 501, "dir\u200b"]:
        with pytest.raises(Refused): check_command(bad)


def test_power_countdown_and_cancel(world):
    b = world.bot
    b.confirm(b.do("shutdown").pending.id); time.sleep(0.3)
    assert world.power == ["/s"]
    b.power.seconds = 0.3
    b.confirm(b.do("restart").pending.id); assert b.do("cancel").text == "Cancelled."
    time.sleep(0.5); assert world.power == ["/s"]


def test_practice_mode_never_acts(world):
    b = Assistant(practice=True); b.power = world.bot.power
    (world.root / "a.txt").write_text("x")
    for act, args in [("delete", {"target": "a.txt"}), ("run_command", {"command": "whoami"}), ("shutdown", {})]:
        assert "Nothing happened" in b.confirm(b.do(act, **args).pending.id).text
    time.sleep(0.15); assert not (world.binned or world.ran or world.power)


@pytest.mark.parametrize("text,ok", [("youtube", 1), ("wikipedia.org", 1), ("https://a.com/x?y=1", 1),
    ("file:///C:/x.exe", 0), ("javascript:alert(1)", 0), ("ms-settings:x", 0), ("calculator", 0),
    ("https://user@evil.com", 0), ("C:\\x.exe", 0), ('https://a.com/" x', 0)])
def test_websites(text, ok): assert bool(actions.site_url(text)) == bool(ok)


def test_app_matching():
    apps = ["Calculator", "Google Chrome", "Uninstall Foo", "Visual Studio Code"]
    assert actions.match_app("calculator", apps) == "Calculator"
    assert actions.match_app("chrome", apps) == "Google Chrome"
    assert actions.match_app("vs code", apps) == "Visual Studio Code"
    assert actions.match_app("calculater", apps) == "Calculator"
    assert actions.match_app("foo", apps) is None and actions.match_app("zzz", apps) is None


@pytest.mark.parametrize("text,want", [
    ("Friday, open Calculator.", ("open", {"name": "Calculator"})), ("volume up", ("change_volume", {"delta": 10})),
    ("set volume to 30%", ("set_volume", {"percent": 30})), ("volume 30", ("set_volume", {"percent": 30})),
    ("unmute", ("unmute", {})), ("find budget", ("search_files", {"query": "budget"})),
    ("find my file called budget", ("search_files", {"query": "budget"})),
    ("google cats", ("web_search", {"query": "cats"})), ("delete old notes.txt", ("delete", {"target": "old notes.txt"})),
    ("run Get-Date", ("run_command", {"command": "Get-Date"})), ("shut down", ("shutdown", {})),
    ("shutdown my pc", ("shutdown", {})), ("cancel", ("cancel", {})), ("cancel shutdown", ("cancel", {})),
    ("stop the shutdown", ("cancel", {})), ("cancel the restart", ("cancel", {})), ("tell me a joke", None)])
def test_rules(text, want): assert parse(text) == want


def test_search_skips_junctions_and_handles_words(world):
    (world.root / "My Budget 2026.xlsx").write_text("x")
    junction(world.root / "loop", world.root)
    found, done = actions.find_files("2026 budget", roots=[world.root])
    assert done and [f.name for f in found] == ["My Budget 2026.xlsx"]


def test_powershell_exact_text_and_timeout():
    assert actions.powershell("Write-Output 'a \"b\" $x नमस्ते'", 30) == (0, "a \"b\" $x नमस्ते")
    t = time.monotonic()
    with pytest.raises(Refused): actions.powershell("Start-Sleep 60", 2)
    assert time.monotonic() - t < 15
