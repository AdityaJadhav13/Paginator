"""The papers list ("clients"): one Desk per newspaper the owner designs, each with its own desk home and port.

Every paper is a separate Desk: its own home (style, fonts, editions, delivered files) and its own server on its own
127.0.0.1 port, so a browser tab of one paper can never write into another (each port is its own origin, with its
own Host check and its own saved preferences). This module keeps the list of papers and starts or stops their
Desks; it never reads or changes what is inside a paper's home except its `client.json` (the paper's name, which the
Desk shows in its top bar).

The list lives in `<clients root>/clients.json` (default `~/PageinatorPrivate/clients`, `PAGEINATOR_CLIENTS_HOME`),
never in the repository. A new paper's home is `<clients root>/<id>/desk`; an existing desk home (the owner's own
paper, `~/PageinatorPrivate/desk`) is listed where it is, never moved.
"""
from __future__ import annotations

import fcntl
import http.client
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable

from .util import DeskError, clean_text, ensure_dir, now_iso, read_json, write_json

SCHEMA = "pageinator.clients/1"
CLIENT_SCHEMA = "pageinator.client/1"
REGISTRY = "clients.json"
CLIENT_FILE = "client.json"                    # inside each paper's desk home: its name, for the Desk's top bar
LOCK_NAME = ".desk.lock"                       # written by the Desk itself (app.py): "<pid> <port>"
LOG_NAME = "desk-server.log"
DEFAULT_ROOT = "~/PageinatorPrivate/clients"
OWN_HOME = os.environ.get("PAGEINATOR_DESK_HOME") or "~/PageinatorPrivate/desk"   # the owner's own paper (as start-desk.sh)
FIRST_PORT = 8801
LAST_PORT = 8899
NAME_LIMIT = 80
CLIENT_ID = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?")
START_WAIT_S = 20.0


def slug(name: str) -> str:
    """A paper's id from its name: lower-case ASCII letters, digits and hyphens ("" when the name has none)."""
    ascii_only = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "-", ascii_only).strip("-")[:40].strip("-")


def desk_answers(port: int, timeout: float = 1.5) -> dict | None:
    """The Desk's /api/status on 127.0.0.1:<port>, or None when nothing (or not a Desk) answers there."""
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        conn.request("GET", "/api/status", headers={"Host": f"127.0.0.1:{port}"})
        res = conn.getresponse()
        body = res.read(64 * 1024)
        conn.close()
    except (OSError, http.client.HTTPException):
        return None
    if res.status != 200:
        return None
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) and "engine_ok" in data else None


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _home_free(home: Path) -> bool:
    """Whether no Desk holds this home's lock now (a Desk that has exited has let go of it, even before its parent
    collects it). Taken and given back at once, only while waiting for a Desk that was asked to stop."""
    try:
        fd = os.open(home / LOCK_NAME, os.O_RDONLY)
    except OSError:
        return True
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    finally:
        os.close(fd)                                # closing gives the lock back
    return True


class Clients:
    """The papers list and their Desks. `launch` starts a Desk (tests replace it); everything is checked first."""

    def __init__(self, root: str | Path, *, repo_root: Path, lobby_url: str = "",
                 launch: Callable[[list[str], Path, dict], int] | None = None, start_wait: float = START_WAIT_S,
                 own_home: str | Path | None = OWN_HOME):
        self.root = Path(root).expanduser().resolve()
        self.repo_root = Path(repo_root).resolve()
        if self.root == self.repo_root or self.repo_root in self.root.parents:   # checked before anything is made
            raise DeskError(400, "The papers folder must be outside the repository: it holds the papers' own work.")
        ensure_dir(self.root)
        self.lobby_url = lobby_url
        self.launch = launch or self._launch
        self.start_wait = start_wait
        self.lock = threading.RLock()
        self.children: list[subprocess.Popen] = []     # the Desks this list started (they outlive it on purpose)
        self.server_py = os.environ.get("PAGEINATOR_DESK_PY") or str(
            self.repo_root / "experiments/phase0/pdfx1/.venv/bin/python")
        if own_home is not None:
            self._adopt_own(Path(own_home).expanduser())

    # ---------------------------------------------------------------------------------------------- the list

    def _read(self) -> list[dict]:
        doc = read_json(self.root / REGISTRY, None)
        if doc is None:
            return []
        if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or not isinstance(doc.get("clients"), list):
            raise DeskError(500, f"The papers list ({self.root / REGISTRY}) is damaged: fix or remove it.")
        return [c for c in doc["clients"] if isinstance(c, dict) and CLIENT_ID.fullmatch(str(c.get("id", "")))]

    def _write(self, clients: list[dict]) -> None:
        write_json(self.root / REGISTRY, {"schema": SCHEMA, "clients": clients})

    def _adopt_own(self, home: Path) -> None:
        """The first time: the owner's own paper (a desk home already set up) becomes the first paper, where it is."""
        with self.lock:
            if (self.root / REGISTRY).exists() or not (home / "config.json").is_file():
                return
            self._add({"name": "My paper", "name_mr": "", "home": str(home)}, existing_ok=True)

    def list(self) -> list[dict]:
        with self.lock:
            clients = self._read()
        return [self._view(c) for c in clients]        # each Desk is asked outside the lock: the list stays usable

    def get(self, cid: str) -> dict:
        with self.lock:
            c = self._find(self._read(), cid)
        return self._view(c)

    @staticmethod
    def _find(clients: list[dict], cid: str) -> dict:
        for c in clients:
            if c["id"] == cid:
                return c
        raise DeskError(404, "There is no such paper.")

    def _view(self, c: dict) -> dict:
        home = Path(c["home"])
        running = self._running(c)
        port = running[1] if running else c["port"]     # a Desk of this home started elsewhere (start-desk.sh: 8765)
        return {"id": c["id"], "name": c.get("name", ""), "name_mr": c.get("name_mr", ""), "home": str(home),
                "port": port, "created": c.get("created", ""),
                "set_up": (home / "config.json").is_file(), "home_found": home.is_dir(),
                "running": running is not None, "url": f"http://127.0.0.1:{port}/"}

    @staticmethod
    def _names(fields: dict) -> tuple[str, str]:
        name = clean_text(fields.get("name"), "paper's name", NAME_LIMIT).replace("\n", " ")
        name_mr = clean_text(fields.get("name_mr"), "paper's Marathi name", NAME_LIMIT).replace("\n", " ")
        if not name:
            raise DeskError(400, "Give the paper a name.")
        return name, name_mr

    def create(self, fields: dict) -> dict:
        if not isinstance(fields, dict):
            raise DeskError(400, "Send the paper as a JSON object.")
        with self.lock:
            return self._view(self._add(fields))

    def _add(self, fields: dict, existing_ok: bool = False) -> dict:
        name, name_mr = self._names(fields)
        clients = self._read()
        if any(c.get("name", "").casefold() == name.casefold() for c in clients):
            raise DeskError(409, "There is already a paper with that name.")
        taken = {c["id"] for c in clients}
        base = slug(name) or "paper"
        cid, n = base, 2
        while cid in taken:
            cid, n = f"{base[:36]}-{n}", n + 1
        home_arg = fields.get("home")
        if home_arg is None or home_arg == "":
            home = self.root / cid / "desk"
        else:
            if not isinstance(home_arg, str):
                raise DeskError(400, "Give the paper's desk home as a folder path.")
            home = Path(os.path.expanduser(home_arg.strip()))
            if not home.is_absolute():
                raise DeskError(400, "Give the paper's desk home as a full folder path.")
            home = home.resolve()
            if home.exists() and not home.is_dir():
                raise DeskError(400, "The paper's desk home must be a folder.")
            if not existing_ok and home.exists() and any(home.iterdir()) and not (home / "config.json").is_file():
                raise DeskError(400, "That folder is not empty and is not a desk home.")
        if home == self.repo_root or self.repo_root in home.parents:
            raise DeskError(400, "The paper's desk home must be outside the repository.")
        for c in clients:
            other = Path(c["home"])
            if other == home or other in home.parents or home in other.parents:
                raise DeskError(409, f"That folder already belongs to the paper “{c.get('name', '')}”.")
        used = {c["port"] for c in clients}
        port = next((p for p in range(FIRST_PORT, LAST_PORT + 1) if p not in used), None)
        if port is None:
            raise DeskError(409, "There is no free port left for another paper.")
        entry = {"id": cid, "name": name, "name_mr": name_mr, "home": str(home), "port": port, "created": now_iso()}
        ensure_dir(home)
        self._write_client_file(entry)
        self._write([*clients, entry])
        return entry

    def rename(self, cid: str, fields: dict) -> dict:
        if not isinstance(fields, dict):
            raise DeskError(400, "Send the paper as a JSON object.")
        with self.lock:
            clients = self._read()
            c = self._find(clients, cid)
            name, name_mr = self._names({"name": fields.get("name", c.get("name")),
                                         "name_mr": fields.get("name_mr", c.get("name_mr"))})
            if any(o is not c and o.get("name", "").casefold() == name.casefold() for o in clients):
                raise DeskError(409, "There is already a paper with that name.")
            c["name"], c["name_mr"] = name, name_mr
            self._write(clients)
            if Path(c["home"]).is_dir():
                self._write_client_file(c)
            return self._view(c)

    def _write_client_file(self, c: dict) -> None:
        write_json(Path(c["home"]) / CLIENT_FILE, {"schema": CLIENT_SCHEMA, "id": c["id"], "name": c["name"],
                                                   "name_mr": c.get("name_mr", ""), "lobby": self.lobby_url})

    # ------------------------------------------------------------------------------------------- their Desks

    def _reap(self) -> None:
        """Collects the Desks this list started that have ended (no zombies left behind)."""
        self.children = [p for p in self.children if p.poll() is None]

    def _running(self, c: dict) -> tuple[int, int] | None:
        """(pid, port) of the Desk serving this paper's home, or None. The Desk writes "<pid> <port>" into its home's
        lock file; it counts only when that process lives and a Desk of this very home answers on that port (its own
        port in the list, or another one when the Desk was started some other way, such as start-desk.sh)."""
        self._reap()
        try:
            pid_s, port_s = (Path(c["home"]) / LOCK_NAME).read_text("ascii").split()[:2]
            pid, port = int(pid_s), int(port_s)
        except (OSError, ValueError, UnicodeDecodeError):
            return None
        if not 1 <= port <= 65535 or not _pid_alive(pid):
            return None
        status = desk_answers(port)
        if not status or Path(str(status.get("home", ""))).resolve() != Path(c["home"]).resolve():
            return None
        return pid, port

    def open(self, cid: str) -> dict:
        """Starts the paper's Desk if it is not running (and waits until it answers) → the paper, with its url."""
        with self.lock:
            c = self._find(self._read(), cid)
            home = Path(c["home"])
            if not home.is_dir():
                raise DeskError(409, f"This paper's desk home is missing ({home}).")
            if self._running(c) is not None:
                return self._view(c)
            if desk_answers(c["port"]) is not None:
                raise DeskError(409, f"Another Desk is already using port {c['port']}. Stop it, then open this paper.")
            self._write_client_file(c)               # the Desk shows the paper's current name
            cmd = [self.server_py, str(self.repo_root / "tools/desk/server.py"), "--home", str(home),
                   "--port", str(c["port"])]
            env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
            self.launch(cmd, home, env)
        deadline = time.monotonic() + self.start_wait      # waited for outside the lock: the list stays usable
        while time.monotonic() < deadline:
            if self._running(c) is not None:
                return self._view(c)
            time.sleep(0.2)
        raise DeskError(500, f"This paper's Desk did not start. The details are in {home / LOG_NAME}.")

    def stop(self, cid: str) -> dict:
        """Asks the paper's Desk to stop (SIGTERM: it stops its runs cleanly) and waits for it."""
        with self.lock:
            c = self._find(self._read(), cid)
            running = self._running(c)
        if running is None:
            return self._view(c)
        pid = running[0]
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return self._view(c)
        # the Desk stops answering first and lets go of its home only when its runs have ended and it exits: wait
        # for the process itself, so that an Open right after starts a Desk that can claim the home
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            self._reap()
            if not _pid_alive(pid) or _home_free(Path(c["home"])):
                break
            time.sleep(0.2)
        else:
            raise DeskError(409, "This paper's Desk is still finishing its work. Try again in a moment.")
        return self._view(c)

    def _launch(self, cmd: list[str], home: Path, env: dict) -> int:
        if not os.access(cmd[0], os.X_OK):
            raise DeskError(500, f"The Desk needs {cmd[0]} (see docs/DEVELOPMENT.md).")
        fd = os.open(home / LOG_NAME, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            proc = subprocess.Popen(cmd, cwd=self.repo_root, env=env, stdin=subprocess.DEVNULL, stdout=fd,
                                    stderr=fd, start_new_session=True)  # keeps running when the papers list stops
        finally:
            os.close(fd)
        self._reap()
        self.children.append(proc)
        return proc.pid


def client_info(home: Path) -> dict | None:
    """The paper a desk home belongs to (its client.json), for the Desk's top bar; None for a home not in the list."""
    doc = read_json(Path(home) / CLIENT_FILE, None)
    if not isinstance(doc, dict) or doc.get("schema") != CLIENT_SCHEMA:
        return None
    out = {k: doc.get(k) for k in ("name", "name_mr", "lobby")}
    if not all(isinstance(v, str) for v in out.values()) or not out["name"]:
        return None
    if out["lobby"] and not re.fullmatch(r"http://127\.0\.0\.1:\d{1,5}/", out["lobby"]):
        out["lobby"] = ""
    return out


if __name__ == "__main__":                       # pragma: no cover
    sys.exit("Run tools/desk/clients.py instead.")
