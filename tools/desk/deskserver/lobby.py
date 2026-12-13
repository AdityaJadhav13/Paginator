"""The papers list's own small server (tools/desk/clients.py): its page and its JSON API, on 127.0.0.1 only.

The same rules as the Desk's server (api.py): the Host must name this server, every POST and PUT carries `X-Desk: 1`
and, when the browser sends an Origin, comes from this page's own origin. Only the papers list's own files are served.
"""
from __future__ import annotations

import json
import re
import sys
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from typing import Any
from urllib.parse import unquote, urlsplit

from . import __version__
from .api import CSP, STATIC_TYPES
from .clients import CLIENT_ID, Clients
from .util import DeskError

JSON_LIMIT = 64 * 1024
STATIC_FILES = {"clients.html", "clients.js", "clients.css"}

ROUTES = [(m, re.compile(p), name) for m, p, name in [
    ("GET", r"/", "page"),
    ("GET", r"/static/([A-Za-z0-9._-]{1,60})", "static"),
    ("GET", r"/api/clients", "list"),
    ("POST", r"/api/clients", "create"),
    ("PUT", r"/api/clients/([^/]+)", "rename"),
    ("POST", r"/api/clients/([^/]+)/open", "open"),
    ("POST", r"/api/clients/([^/]+)/stop", "stop"),
]]


class LobbyServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, clients: Clients, static_dir: Path, port: int):
        self.clients = clients
        self.static_dir = Path(static_dir)
        super().__init__(("127.0.0.1", port), LobbyHandler)
        port = self.server_address[1]
        self.allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.allowed_origins = {f"http://{host}" for host in self.allowed_hosts}

    def server_bind(self) -> None:
        TCPServer.server_bind(self)                     # no reverse-DNS lookup of the address
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]


def _cid(value: str) -> str:
    if not CLIENT_ID.fullmatch(value):
        raise DeskError(404, "There is no such paper.")
    return value


class LobbyHandler(BaseHTTPRequestHandler):
    server: LobbyServer
    server_version = f"PageinatorPapers/{__version__}"
    sys_version = ""
    protocol_version = "HTTP/1.0"
    timeout = 60

    def do_GET(self) -> None:
        self._handle()

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_GET

    def _handle(self) -> None:
        start = time.monotonic()
        code = 200
        try:
            self._check()
            name, args = self._route(self.command, urlsplit(self.path).path)
            body = self._body()
            code = getattr(self, "r_" + name)(body, *args) or 200
        except DeskError as e:
            code = e.status
            self._json(e.status, {"error": e.message})
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:
            code = 500
            traceback.print_exc(file=sys.stderr)
            self._json(500, {"error": "Something went wrong inside the papers list. The details are in its window."})
        finally:
            if code >= 400 or self.command != "GET":
                ms = (time.monotonic() - start) * 1000
                sys.stderr.write(f"[papers] {self.command} {urlsplit(self.path).path} {code} {ms:.0f} ms\n")

    def _check(self) -> None:
        host = (self.headers.get("Host") or "").strip().lower()
        if host not in self.server.allowed_hosts:
            raise DeskError(403, f"Open the papers list at http://127.0.0.1:{self.server.server_address[1]}/ "
                                 "(this address is not allowed).")
        if self.command not in ("GET", "POST", "PUT"):
            raise DeskError(405, "The papers list accepts only GET, POST and PUT requests.")
        if self.command != "GET":
            if (self.headers.get("X-Desk") or "").strip() != "1":
                raise DeskError(403, "This request was refused: it did not come from the papers list's own page.")
            origin = self.headers.get("Origin")
            if origin is not None and origin.strip().lower() not in self.server.allowed_origins:
                raise DeskError(403, "Requests from other web sites are refused.")

    @staticmethod
    def _route(method: str, path: str) -> tuple[str, tuple[str, ...]]:
        if len(path) > 1 and path.endswith("/"):
            path = path[:-1]
        known = False
        for m, pattern, name in ROUTES:
            match = pattern.fullmatch(path)
            if not match:
                continue
            if m != method:
                known = True
                continue
            return name, tuple(unquote(g) for g in match.groups())
        raise DeskError(405 if known else 404, "That action is not possible here." if known else "There is no such page.")

    def _body(self) -> Any:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise DeskError(400, "The request's Content-Length is not a number.") from None
        if n < 0 or n > JSON_LIMIT:
            raise DeskError(413, "The request is too large.")
        if self.command == "GET" or n == 0:
            return {}
        data = self.rfile.read(n)
        try:
            return json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise DeskError(400, "The request is not valid JSON.") from None

    # ------------------------------------------------------------------------------------------- answers

    def _json(self, code: int, obj: Any) -> None:
        body = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        self._send(code, "application/json; charset=utf-8", body)

    def _send(self, code: int, ctype: str, body: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if ctype.startswith("text/html"):
            self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        self.wfile.write(body)

    def _file(self, name: str) -> None:
        path = self.server.static_dir / name
        try:
            data = path.read_bytes()
        except OSError:
            raise DeskError(404, "There is no such file.") from None
        self._send(200, STATIC_TYPES[path.suffix.lower()], data)

    def r_page(self, body: Any) -> None:
        self._file("clients.html")

    def r_static(self, body: Any, name: str) -> None:
        if name not in STATIC_FILES:
            raise DeskError(404, "There is no such file.")
        self._file(name)

    def r_list(self, body: Any) -> None:
        self._json(200, {"clients": self.server.clients.list(), "root": str(self.server.clients.root)})

    def r_create(self, body: Any) -> int:
        if not isinstance(body, dict):
            raise DeskError(400, "Send the paper as a JSON object.")
        fields = {k: body.get(k) for k in ("name", "name_mr")}   # a page never chooses where a paper's files go
        self._json(201, self.server.clients.create(fields))
        return 201

    def r_rename(self, body: Any, cid: str) -> None:
        self._json(200, self.server.clients.rename(_cid(cid), body))

    def r_open(self, body: Any, cid: str) -> None:
        self._json(200, self.server.clients.open(_cid(cid)))

    def r_stop(self, body: Any, cid: str) -> None:
        self._json(200, self.server.clients.stop(_cid(cid)))

    def log_message(self, format: str, *args: Any) -> None:
        pass
