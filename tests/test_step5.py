import http.client, json, re, socket, threading, time
from pathlib import Path
import pytest
from test_step4 import FakeListener, Model, Piper, s, say     # the same fake setup
from friday import config, safety, server as server_mod, session as session_mod
from friday.server import PageServer


@pytest.fixture
def web(s, monkeypatch):
    monkeypatch.setattr(config, "CONFIRM_SECONDS", 5); s.bot.gate._seconds = 5
    monkeypatch.setattr(session_mod, "MIN_LOOK_SECONDS", 0)
    w = PageServer(s); w.s = s
    w.token = w.use_key(w.link().split("#")[1])
    yield w
    w.close()


def call(w, method, path, body=None, token=True, drop=(), **headers):
    h = {"Host": w.host, "Origin": f"http://{w.host}", "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin"}
    if token: h["X-Friday-Token"] = w.token if token is True else token
    h.update({k.replace("_", "-"): v for k, v in headers.items()})
    for d in drop: h.pop(d, None)
    c = http.client.HTTPConnection("127.0.0.1", w.port, timeout=5)
    c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    data = None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
    for k, v in h.items(): c.putheader(k, v)
    if data is not None and "Content-Length" not in h: c.putheader("Content-Length", str(len(data)))
    c.endheaders(data); r = c.getresponse(); out = r.read() if path != "/events" or r.status != 200 else b""
    c.close(); return r.status, out, r


def settle(w):
    time.sleep(0.05); end = time.monotonic() + 3
    while w.s.busy and time.monotonic() < end: time.sleep(0.01)
    w.s.bot.speaker.wait(); time.sleep(0.05)


def ask(w, text="run whoami"):
    assert call(w, "POST", "/api/type", {"text": text})[0] == 202; settle(w); return w.s._pending


def test_only_this_pc(web):
    assert web._http.server_address[0] == "127.0.0.1"
    lan = [a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET) if not a[4][0].startswith("127.")]
    for ip in lan:
        with pytest.raises(OSError): socket.create_connection((ip, web.port), timeout=0.5).close()
    with pytest.raises(OSError):                       # no other program can share the port
        x = socket.socket(); x.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); x.bind(("127.0.0.1", web.port))


@pytest.mark.parametrize("change", [dict(token=False), dict(token="wrong"), dict(Host="evil.com"), dict(Host="localhost:1"),
    dict(Origin="http://evil.com"), dict(Origin="null"), dict(Origin="http://127.0.0.1:1"), dict(Sec_Fetch_Site="cross-site"),
    dict(Sec_Fetch_Site="same-site"), dict(Content_Type="text/plain"), dict(Content_Type="application/x-www-form-urlencoded")])
@pytest.mark.parametrize("api", ["type", "talk", "approve", "cancel", "mute"])
def test_strangers_are_refused(web, change, api):
    p = ask(web); n = len(web.s.log)
    assert call(web, "POST", "/api/" + api, {"text": "confirm", "id": p.id, "on": True}, **change)[0] == 403
    settle(web); assert web.s.did == [] and web.s._pending.id == p.id and len(web.s.log) == n


@pytest.mark.parametrize("change", [dict(token=False), dict(token="x"), dict(Host="evil.com"), dict(Origin="http://evil.com"), dict(Sec_Fetch_Site="cross-site")])
def test_transcript_needs_the_token(web, change): assert call(web, "GET", "/events", **change)[0] == 403


def test_no_browser_permission_for_other_sites(web):
    code, _, r = call(web, "OPTIONS", "/api/type", token=False, Origin="http://evil.com")
    assert code == 501 and not [h for h in r.headers if h.lower().startswith("access-control")]
    for path in ["/", "/app.js", "/events"]:
        r = call(web, "GET", path)[2]
        assert not [h for h in r.headers if h.lower().startswith("access-control")]
        assert r.headers["X-Frame-Options"] == "DENY" and "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]


def test_page_itself_has_no_secrets(web):
    for path in ["/", "/app.js", "/style.css"]:
        out = call(web, "GET", path, token=False)[1]; assert web.token.encode() not in out
    assert call(web, "GET", "/../config.py")[0] == 404 and call(web, "GET", "/..%2fconfig.py")[0] == 404


def test_opening_key_works_once_and_expires(web, monkeypatch):
    key = web.link().split("#")[1]
    assert json.loads(call(web, "POST", "/api/open", {"key": key}, token=False)[1])["token"] == web.token
    assert call(web, "POST", "/api/open", {"key": key}, token=False)[0] == 403
    monkeypatch.setattr(server_mod, "KEY_SECONDS", -1)
    assert call(web, "POST", "/api/open", {"key": web.link().split("#")[1]}, token=False)[0] == 403
    for bad in [{}, {"key": 5}, {"key": None}, {"key": ""}]: assert call(web, "POST", "/api/open", bad, token=False)[0] == 403
    other = PageServer(web.s); assert other._token != web._token; other.close()


@pytest.mark.parametrize("body", [b"", b"[]", b"nope", b'{"text":5}', b'{"text":""}', json.dumps({"text": "a" * 501}).encode()])
def test_bad_bodies(web, body): assert call(web, "POST", "/api/type", body)[0] == 400

def test_big_body(web): assert call(web, "POST", "/api/type", b"x", Content_Length="99999999")[0] == 413


def test_click_approves_once_only_that_action(web):
    p = ask(web, "run whoami"); old = p.id
    p2 = ask(web, "run hostname")
    call(web, "POST", "/api/approve", {"id": old}); settle(web); assert web.s.did == []      # an older request
    assert web.s._pending.id == p2.id
    for _ in range(3): call(web, "POST", "/api/approve", {"id": p2.id}); settle(web)
    assert web.s.did == ["hostname"]
    for bad in [None, "", 5, "x"]: call(web, "POST", "/api/approve", {"id": bad})
    settle(web); assert web.s.did == ["hostname"]


def test_racing_clicks_run_once(web):
    p = ask(web); ts = [threading.Thread(target=web.s.clicked, args=(p.id,)) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]; assert web.s.did == ["whoami"]


def test_instant_click_is_ignored(web, monkeypatch):
    monkeypatch.setattr(session_mod, "MIN_LOOK_SECONDS", 0.8)
    web.s.typed("run whoami"); p = web.s._pending; web.s.clicked(p.id); assert web.s.did == [] and web.s._pending.id == p.id


def test_typed_confirm_only_fits_the_request_on_screen(web):
    p = ask(web)
    for shown in ["other", None, ""]:
        call(web, "POST", "/api/type", {"text": "confirm", "id": shown}); settle(web); assert web.s.did == []
    call(web, "POST", "/api/type", {"text": "confirm", "id": p.id}); settle(web); assert web.s.did == ["whoami"]


def test_speech_still_cannot_approve_with_the_page_open(web):
    ask(web)
    for t in ["Confirm.", "Yes, confirm.", "Click confirm.", "Press the confirm button."]:
        web.s.bot.listener.heard = session_mod.config and __import__("friday.listen", fromlist=["Heard"]).Heard(t, True)
        call(web, "POST", "/api/talk", {}); settle(web)
    assert web.s.did == []


def test_cancel_works_even_while_busy(web):
    p = ask(web); web.s._turn.acquire()
    try:
        assert call(web, "POST", "/api/approve", {"id": p.id})[0] == 409
        assert call(web, "POST", "/api/cancel", {})[0] == 202 and web.s._pending is None
    finally: web.s._turn.release()
    web.s.bot.power.seconds = 30; web.s.typed("shut down"); web.s.typed("confirm")
    assert web.s.snapshot()["power"]["left"] > 25; call(web, "POST", "/api/cancel", {}); assert web.s.snapshot()["power"] is None and web.s.did == []


def test_snapshot_states(web):
    x = web.s; assert x.snapshot()["state"] == "idle"
    p = ask(web, "delete junk.txt"); w = x.snapshot(); assert w["state"] == "confirm"
    assert w["waiting"]["exact"].endswith("Desktop\\junk.txt") and w["waiting"]["button"] == "Confirm delete" and 3 < w["waiting"]["left"] <= 5
    x.cancel(); assert x.snapshot()["state"] == "idle"
    x.bot.listener.error = "Windows is blocking the microphone"; x.talk(); x.bot.speaker.wait()
    assert x.snapshot()["state"] == "error" and "blocking" in x.snapshot()["detail"]
    x.bot.listener.error = None; seen = []
    x.on_change = lambda: seen.append(x.snapshot()["state"]); say(x, "Tell me a joke."); x.bot.speaker.wait(); time.sleep(0.05)
    assert [k for k in ("listening", "thinking", "speaking") if k in seen] == ["listening", "thinking", "speaking"]
    assert x.snapshot()["state"] == "idle"


def test_disguised_file_names_are_unmasked():
    assert safety.visible("photo\u202etxt.exe") == "photo[U+202E]txt.exe" and safety.visible("नमस्ते a.txt")


def test_stream_sends_state_and_new_lines_only(web):
    got = []; t = threading.Thread(target=lambda: web.stream(got.append), daemon=True); t.start(); time.sleep(0.1)
    ask(web, "volume"); web._set_level(1500); time.sleep(0.1)
    lines = [l["n"] for g in got for l in g.get("log", [])]; assert lines == sorted(set(lines)) and {"level": 0.5} in got
    web.closed = True; web._bump(); t.join(2); assert not t.is_alive() and web._streams == 0


def test_page_script_never_builds_html_from_text():
    js = (server_mod.WEB / "app.js").read_text("utf-8")
    assert not re.search(r"innerHTML|outerHTML|insertAdjacent|document\.write|eval\(", js)
    assert "http" not in (server_mod.WEB / "index.html").read_text("utf-8")      # nothing loaded from the internet
