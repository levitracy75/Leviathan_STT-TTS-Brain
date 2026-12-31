"""
Lightweight overlay server.
Serves the overlay page and the JSON it polls, and accepts context and game events.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from .state import write_json

if TYPE_CHECKING:
    from cohost import CoHost

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"
MAX_BODY = 64 * 1024
MAX_TEXT = 500
LOG_LOCK = threading.Lock()


class OverlayHandler(SimpleHTTPRequestHandler):
    folder: Path
    state_path: Path
    cohost: "CoHost | None" = None  # set in demo mode only

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        logger.debug(format, *args)

    def do_GET(self):  # noqa: N802
        if not self._origin_allowed():
            return self._json(403, {"error": "origin not allowed"})
        path = urlparse(self.path).path.rstrip("/")
        if path == "/state":
            self._json(200, {"mode": "clear", "text": "", "font_size": 30, "persona": "leviathan",
                             "source": "", "ts": 0} | self._read(self.state_path))
        elif path == "/context":
            self._json(200, {"url": "", "selection": "", "ts": 0} | self._read(self.folder / "context.json"))
        elif path == "/gamestate":
            self._json(200, self._read(self.folder / "gamestate.json"))
        elif path == "/demo/info" and self.cohost:
            self._json(200, self.cohost.info())
        elif path == "/demo" and self.cohost:
            self.path = "/demo.html"
            super().do_GET()
        elif path == "/demo.html":
            self._json(404, {"error": "start with --demo to use this page"})
        else:
            super().do_GET()

    def do_OPTIONS(self):  # noqa: N802
        self._send(204 if self._origin_allowed() else 403)

    def do_POST(self):  # noqa: N802
        if not self._origin_allowed():
            return self._json(403, {"error": "origin not allowed"})
        data = self._body()
        if data is None:
            return self._json(400, {"error": "send a JSON object under 64 KB"})
        path = urlparse(self.path).path.rstrip("/")
        if path == "/context":
            write_json(self.folder / "context.json", data)
            self._send(204)
        elif path == "/gamestate":
            write_json(self.folder / "gamestate.json", data)
            with LOG_LOCK, (self.folder / "gamestate.log").open("a", encoding="utf-8") as f:
                f.write(json.dumps(data, ensure_ascii=False) + "\n")
            self._send(204)
        elif path == "/demo/say" and self.cohost:
            self._say(data)
        elif path == "/demo/persona" and self.cohost:
            try:
                if self.cohost.set_persona(str(data.get("persona"))):
                    self._send(204)
                else:
                    self._still_talking()
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
        else:
            self._json(404, {"error": "not found"})

    def _say(self, data: dict) -> None:
        text = str(data.get("text") or "").strip()[:MAX_TEXT]
        if not text:
            return self._json(400, {"error": "type something first"})
        if not self.cohost.say_in_background(text):
            return self._still_talking()
        self._send(202)

    def _still_talking(self) -> None:
        self._json(409, {"error": f"{self.cohost.persona.name} is still talking"})

    def _origin_allowed(self) -> bool:
        """
        Browsers send Origin on requests from other sites. Without this check, any page open in
        the streamer's browser could read the clipboard text in /context or make the co-host talk.
        """
        origin = self.headers.get("Origin")
        if not origin:
            return True
        if urlparse(origin).hostname in ("127.0.0.1", "localhost"):
            return True
        if urlparse(origin).netloc == self.headers.get("Host"):
            return True
        return origin in os.environ.get("OVERLAY_ALLOWED_ORIGINS", "").replace(" ", "").split(",")

    def _body(self) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= MAX_BODY:
                return None
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    @staticmethod
    def _read(path: Path) -> dict:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            logger.warning("Could not read %s: %s", path.name, exc)
            return {}

    def _json(self, status: int, data: dict[str, Any]) -> None:
        self._send(status, json.dumps(data).encode("utf-8"))

    def _send(self, status: int, body: bytes = b"") -> None:
        self.send_response(status)
        origin = self.headers.get("Origin")
        if origin and self._origin_allowed():
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Vary", "Origin")
        self.send_header("Cache-Control", "no-store")
        if body:
            self.send_header("Content-Type", "application/json")
        if status != 204:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def start_overlay_server(state_path: str | Path, host: str = "127.0.0.1", port: int = 5005,
                         cohost: "CoHost | None" = None) -> ThreadingHTTPServer:
    """
    Start the overlay server in a background thread. Returns the server instance.
    """
    state_path = Path(state_path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    handler_class = type("BoundOverlayHandler", (OverlayHandler,),
                         {"state_path": state_path, "folder": state_path.parent, "cohost": cohost})
    httpd = ThreadingHTTPServer((host, port), handler_class)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    logger.info("Overlay server started at http://%s:%s", host, httpd.server_port)
    return httpd
