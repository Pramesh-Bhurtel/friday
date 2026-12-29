"""The web page's server. Reachable only from this PC, only with a secret.

- listens on 127.0.0.1 only, on a random port that no other program can share
- the page opens with a one-time key, swapped for a token that lives until
  Friday closes; every request except the empty page itself needs the token
- requests carrying another site's address or name are refused, and the page
  can't be put inside another page
"""
import json
import os
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .session import Session

WEB = Path(__file__).parent / "web"
FILES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
         "/style.css": ("style.css", "text/css")}
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
                               "connect-src 'self'; base-uri 'none'; form-action 'none'; "
                               "frame-ancestors 'none'",
    "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer", "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin", "Cache-Control": "no-store"}
POLL_SECONDS = 0.5         # only affects how fast closing is noticed
MAX_BODY, MAX_STREAMS, KEY_SECONDS = 4096, 4, 60


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False        # on Windows this would let others share the port

    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        pass                           # a closed tab is not worth a warning


class PageServer:
    def __init__(self, session: Session):
        self.session = session
        self._token = secrets.token_urlsafe(32)
        self._keys: dict[str, float] = {}
        self._changed = threading.Condition()
        self._version = self._level = self._streams = 0
        self.closed = False
        self.on_quit = lambda: None
        session.on_change = self._bump
        session.on_level = self._set_level
        outer = self

        class Handler(_Handler):
            page = outer
        self._http = _Server(("127.0.0.1", 0), Handler)
        self.port = self._http.server_address[1]
        self.host = f"127.0.0.1:{self.port}"
        threading.Thread(target=self._http.serve_forever, args=(POLL_SECONDS,),
                         daemon=True).start()

    def link(self) -> str:
        """A one-time address. The part after # is never sent over the network."""
        now = time.monotonic()
        self._keys = {k: t for k, t in self._keys.items() if t > now}
        key = secrets.token_urlsafe(32)
        self._keys[key] = now + KEY_SECONDS
        return f"http://{self.host}/#{key}"

    def open(self):
        os.startfile(self.link())

    def use_key(self, key) -> str | None:
        ends = self._keys.pop(key, 0) if isinstance(key, str) else 0
        return self._token if ends > time.monotonic() else None

    def allowed(self, token: str | None) -> bool:
        return secrets.compare_digest((token or "").encode(), self._token.encode())

    # ----- pushing changes to the page -----
    def _bump(self):
        with self._changed:
            self._version += 1
            self._changed.notify_all()

    def _set_level(self, level: float):
        with self._changed:
            self._level = round(min(1.0, level / 3000), 2)
            self._changed.notify_all()

    def stream(self, send):
        with self._changed:
            if self._streams >= MAX_STREAMS:
                return
            self._streams += 1
        seen, line, sent_level = -1, 0, 0
        try:
            while not self.closed:
                with self._changed:
                    if self._version == seen and self._level == sent_level:
                        self._changed.wait(10)
                    version, level = self._version, self._level
                if version != seen:
                    seen = version
                    snap = self.session.snapshot()
                    snap["log"] = [x for x in list(self.session.log) if x["n"] > line]
                    if snap["log"]:
                        line = snap["log"][-1]["n"]
                    send(snap)
                elif level != sent_level:
                    send({"level": level})
                else:
                    send({})               # still here
                sent_level = level
        finally:
            with self._changed:
                self._streams -= 1

    def close(self):
        self.closed = True
        self._bump()
        self._http.shutdown()
        self._http.server_close()

    # ----- what the page may ask for -----
    def command(self, name: str, body: dict) -> int:
        s = self.session
        if name == "cancel":
            s.cancel()
        elif name == "hush":
            s.hush()
        elif name == "done":
            s.finish_listening()
        elif name == "mute":
            s.set_voice_muted(body.get("on") is True)
        elif name == "quit":
            threading.Thread(target=self.on_quit, daemon=True).start()
        elif name == "mode" and body.get("practice") is True:
            s.back_to_practice()
        elif name in ("type", "talk", "approve", "wake", "mode"):
            if s.busy:
                return 409
            if name == "talk":
                job = s.talk
            elif name == "wake":
                job = lambda: s.set_wake(body.get("on") is True)
            elif name == "mode":                   # only asks; approval is separate
                job = lambda: s.typed("real mode")
            elif name == "approve":
                rid = body.get("id")
                if not isinstance(rid, str) or not rid:
                    return 400
                job = lambda: s.clicked(rid)
            else:
                text, shown = body.get("text"), body.get("id")
                if not isinstance(text, str) or not text.strip() or len(text) > 500:
                    return 400
                # "" = the page was showing no request, so confirm fits nothing
                shown = shown if isinstance(shown, str) else ""
                s.show(f"\n[page] You: {text.strip()}")
                job = lambda: s.typed(text, shown)
            threading.Thread(target=job, daemon=True).start()
        else:
            return 404
        return 202


class _Handler(BaseHTTPRequestHandler):
    page: PageServer
    timeout = 20
    server_version, sys_version = "Friday", ""

    def log_message(self, *a):
        pass

    def _reply(self, code: int, data: bytes = b"", kind="application/json"):
        self.send_response(code)
        for k, v in HEADERS.items():
            self.send_header(k, v)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _from_our_page(self) -> bool:
        """Host stops DNS tricks; Origin and Sec-Fetch-Site stop other sites."""
        h, own = self.headers, f"http://{self.page.host}"
        return (h.get_all("Host") == [self.page.host]
                and h.get("Origin", own) == own
                and h.get("Sec-Fetch-Site", "same-origin") in ("same-origin", "none"))

    def do_GET(self):
        if self.path in FILES:
            # A link from elsewhere may open the empty page; it holds no secrets.
            if self.headers.get_all("Host") != [self.page.host]:
                return self._reply(403)
            name, kind = FILES[self.path]
            return self._reply(200, (WEB / name).read_bytes(), kind)
        if self.path != "/events":
            return self._reply(404)
        if not self._from_our_page() or not self.page.allowed(self.headers.get("X-Friday-Token")):
            return self._reply(403)
        self.send_response(200)
        for k, v in HEADERS.items():
            self.send_header(k, v)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.end_headers()

        def send(value):
            self.wfile.write(json.dumps(value).encode() + b"\n")
            self.wfile.flush()
        self.page.stream(send)
        self.close_connection = True

    def do_POST(self):
        self.close_connection = True
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._reply(400)
        if not 0 <= size <= MAX_BODY:
            return self._reply(413)
        raw = self.rfile.read(size)        # read first, so a refusal arrives cleanly
        if not self._from_our_page() or self.headers.get("Content-Type") != "application/json":
            return self._reply(403)
        opening = self.path == "/api/open"
        if not opening and not self.page.allowed(self.headers.get("X-Friday-Token")):
            return self._reply(403)
        try:
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._reply(400)
        if opening:
            token = self.page.use_key(body.get("key"))
            return self._reply(200, json.dumps({"token": token}).encode()) if token \
                else self._reply(403)
        if not self.path.startswith("/api/"):
            return self._reply(404)
        self._reply(self.page.command(self.path[5:], body))
