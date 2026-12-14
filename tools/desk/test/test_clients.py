"""Tests for the papers list (tools/desk/clients.py, deskserver/clients.py, deskserver/lobby.py).

Standard-library unittest, fictional papers in temporary folders. One test starts a real Desk server (server.py) for a
paper and stops it again; it needs no engine and no private data. Run from the repository root:
    experiments/phase0/pdfx1/.venv/bin/python -B -m unittest tools/desk/test/test_clients.py -v
"""
from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))       # tools/desk
REPO = Path(__file__).resolve().parents[3]

from deskserver import api  # noqa: E402
from deskserver.app import Desk  # noqa: E402
from deskserver.clients import CLIENT_FILE, REGISTRY, Clients, client_info, slug  # noqa: E402
from deskserver.lobby import LobbyServer  # noqa: E402
from deskserver.util import DeskError, write_json  # noqa: E402

STATIC = REPO / "tools/desk/static"


def no_launch(cmd, home, env):
    raise AssertionError("no Desk should start in this test")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="papers-test-"))
        self.root = self.tmp / "clients"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def clients(self, **kw) -> Clients:
        kw.setdefault("launch", no_launch)
        kw.setdefault("own_home", None)
        return Clients(self.root, repo_root=REPO, lobby_url="http://127.0.0.1:8760/", **kw)


class ListTests(Base):
    def test_slug(self):
        self.assertEqual(slug("Lok Awaaz Daily"), "lok-awaaz-daily")
        self.assertEqual(slug("  Ānand  Times!! "), "anand-times")
        self.assertEqual(slug("लोकवार्ता"), "")

    def test_create_and_list(self):
        c = self.clients()
        self.assertEqual(c.list(), [])
        a = c.create({"name": "Lok Awaaz", "name_mr": "लोक आवाज"})
        self.assertEqual(a["id"], "lok-awaaz")
        self.assertEqual(a["port"], 8801)
        self.assertFalse(a["set_up"])
        self.assertFalse(a["running"])
        self.assertTrue(a["home_found"])
        home = Path(a["home"])
        self.assertEqual(home, (self.root / "lok-awaaz" / "desk").resolve())
        self.assertEqual(home.stat().st_mode & 0o777, 0o700)
        info = client_info(home)
        self.assertEqual(info, {"name": "Lok Awaaz", "name_mr": "लोक आवाज", "lobby": "http://127.0.0.1:8760/"})
        b = c.create({"name": "लोकवार्ता"})                       # no Latin letters: a plain id
        self.assertEqual(b["id"], "paper")
        self.assertEqual(b["port"], 8802)
        self.assertEqual([p["id"] for p in c.list()], ["lok-awaaz", "paper"])
        doc = json.loads((self.root / REGISTRY).read_text("utf-8"))
        self.assertEqual(doc["schema"], "pageinator.clients/1")

    def test_names_are_checked(self):
        c = self.clients()
        with self.assertRaises(DeskError) as e:
            c.create({"name": "  "})
        self.assertEqual(e.exception.status, 400)
        with self.assertRaises(DeskError):
            c.create({"name": "x" * 81})
        with self.assertRaises(DeskError):
            c.create({"name": ["a list"]})
        c.create({"name": "Lok Awaaz"})
        with self.assertRaises(DeskError) as e:
            c.create({"name": "lok awaaz"})                       # the same name, another case
        self.assertEqual(e.exception.status, 409)

    def test_same_slug_gets_a_number(self):
        c = self.clients()
        c.create({"name": "Lok Awaaz"})
        self.assertEqual(c.create({"name": "Lok-Awaaz"})["id"], "lok-awaaz-2")

    def test_rename(self):
        c = self.clients()
        a = c.create({"name": "Lok Awaaz"})
        c.create({"name": "Other Paper"})
        r = c.rename(a["id"], {"name": "Lok Awaaz Daily", "name_mr": "दैनिक लोक आवाज"})
        self.assertEqual(r["name"], "Lok Awaaz Daily")
        self.assertEqual(client_info(Path(a["home"]))["name_mr"], "दैनिक लोक आवाज")
        with self.assertRaises(DeskError) as e:
            c.rename(a["id"], {"name": "other paper"})
        self.assertEqual(e.exception.status, 409)
        with self.assertRaises(DeskError) as e:
            c.rename("no-such", {"name": "x"})
        self.assertEqual(e.exception.status, 404)

    def test_existing_home_is_listed_where_it_is(self):
        own = self.tmp / "desk"
        own.mkdir()
        write_json(own / "config.json", {"schema": "pageinator.desk.config/1"})
        c = self.clients(own_home=own)
        papers = c.list()
        self.assertEqual(len(papers), 1)
        self.assertEqual(papers[0]["name"], "My paper")
        self.assertEqual(Path(papers[0]["home"]), own.resolve())
        self.assertTrue(papers[0]["set_up"])
        self.assertTrue((own / CLIENT_FILE).is_file())
        self.assertTrue((own / "config.json").is_file())          # nothing of the home is moved or changed
        # only the first time: once the list exists, it is not adopted again (even after a rename)
        c.rename(papers[0]["id"], {"name": "Maha Daily"})
        self.assertEqual([p["name"] for p in self.clients(own_home=own).list()], ["Maha Daily"])

    def test_home_without_config_is_not_adopted(self):
        own = self.tmp / "desk"
        own.mkdir()
        self.assertEqual(self.clients(own_home=own).list(), [])

    def test_home_rules(self):
        c = self.clients()
        with self.assertRaises(DeskError):
            c.create({"name": "A", "home": "relative/path"})
        with self.assertRaises(DeskError):
            c.create({"name": "B", "home": str(REPO / "tools")})       # inside the repository
        full = self.tmp / "full"
        full.mkdir()
        (full / "something.txt").write_text("x")
        with self.assertRaises(DeskError):
            c.create({"name": "C", "home": str(full)})                 # not empty and not a desk home
        a = c.create({"name": "D", "home": str(self.tmp / "d-home")})
        with self.assertRaises(DeskError) as e:
            c.create({"name": "E", "home": str(Path(a["home"]) / "inner")})
        self.assertEqual(e.exception.status, 409)

    def test_root_outside_repository(self):
        with self.assertRaises(DeskError):
            Clients(REPO / "tools" / "papers-test", repo_root=REPO, own_home=None)
        self.assertFalse((REPO / "tools" / "papers-test").exists())   # refused before anything is made

    def test_damaged_list_is_never_replaced(self):
        self.root.mkdir(parents=True)
        (self.root / REGISTRY).write_text("{not json")
        c = self.clients()
        with self.assertRaises(DeskError) as e:
            c.list()
        self.assertEqual(e.exception.status, 500)
        with self.assertRaises(DeskError):
            c.create({"name": "A"})
        self.assertEqual((self.root / REGISTRY).read_text(), "{not json")

    def test_damaged_client_file_does_not_break_the_desk(self):
        home = self.tmp / "home"
        home.mkdir()
        (home / CLIENT_FILE).write_text("{bad")
        with self.assertRaises(DeskError):
            client_info(home)
        write_json(home / CLIENT_FILE, {"schema": "pageinator.client/1", "name": "A", "name_mr": "",
                                        "lobby": "http://evil.example/"})
        self.assertEqual(client_info(home)["lobby"], "")              # only a local papers list is linked

    def test_open_missing_home(self):
        c = self.clients()
        a = c.create({"name": "A"})
        shutil.rmtree(a["home"])
        self.assertFalse(c.get(a["id"])["home_found"])
        with self.assertRaises(DeskError) as e:
            c.open(a["id"])
        self.assertEqual(e.exception.status, 409)

    def test_open_that_never_starts(self):
        launched = []
        c = self.clients(launch=lambda cmd, home, env: launched.append(cmd) or 0, start_wait=0.5)
        a = c.create({"name": "A"})
        with self.assertRaises(DeskError) as e:
            c.open(a["id"])
        self.assertEqual(e.exception.status, 500)
        cmd = launched[0]
        self.assertEqual(cmd[1:], [str(REPO / "tools/desk/server.py"), "--home", a["home"], "--port", "8801"])


class RealDeskTests(Base):
    """A real Desk server for a paper: started, found running, its status names the paper, and stopped."""

    def test_open_and_stop(self):
        os.environ["PAGEINATOR_DESK_PY"] = sys.executable
        self.addCleanup(os.environ.pop, "PAGEINATOR_DESK_PY", None)
        c = self.clients(launch=None)
        port = free_port()
        a = c.create({"name": "Lok Awaaz", "name_mr": "लोक आवाज"})
        reg = json.loads((self.root / REGISTRY).read_text("utf-8"))
        reg["clients"][0]["port"] = port                          # a free port, whatever this machine runs
        write_json(self.root / REGISTRY, reg)
        try:
            opened = c.open(a["id"])
            self.assertTrue(opened["running"])
            self.assertEqual(opened["url"], f"http://127.0.0.1:{port}/")
            status = get_json(port, "/api/status")
            self.assertEqual(status["client"]["name"], "Lok Awaaz")
            self.assertEqual(Path(status["home"]), Path(a["home"]))
            self.assertTrue(c.open(a["id"])["running"])           # opening again starts nothing new
        finally:
            stopped = c.stop(a["id"])
        self.assertFalse(stopped["running"])
        self.assertTrue(c.open(a["id"])["running"])               # Close then Open at once: the home is free
        self.assertFalse(c.stop(a["id"])["running"])


    def test_desk_started_elsewhere_is_found(self):
        """The owner's paper opened with start-desk.sh (another port): shown open, at that port, and never started
        twice."""
        own = self.tmp / "desk"
        own.mkdir()
        write_json(own / "config.json", {"schema": "pageinator.desk.config/1"})
        c = self.clients(own_home=own)
        cid = c.list()[0]["id"]
        port = free_port()
        proc = subprocess.Popen([sys.executable, str(REPO / "tools/desk/server.py"), "--home", str(own), "--port",
                                 str(port)], cwd=REPO, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(proc.wait, 20)
        self.addCleanup(proc.terminate)
        for _ in range(100):
            if c.get(cid)["running"]:
                break
            time.sleep(0.1)
        got = c.open(cid)                                          # no_launch: nothing new may start
        self.assertTrue(got["running"])
        self.assertEqual(got["url"], f"http://127.0.0.1:{port}/")
        c.stop(cid)
        self.assertIsNotNone(proc.poll())                          # it has exited (the home is free again)
        self.assertFalse(c.get(cid)["running"])


class StatusTests(Base):
    def test_desk_status_names_the_paper(self):
        home = self.tmp / "home"
        desk = Desk(home, poll_interval=0.05, kill_after=0.5, measure_delay=0.05)
        self.addCleanup(desk.close)
        self.assertIsNone(desk.api.status(None)["client"])
        write_json(home / CLIENT_FILE, {"schema": "pageinator.client/1", "name": "Lok Awaaz", "name_mr": "",
                                        "lobby": "http://127.0.0.1:8760/"})
        self.assertEqual(desk.api.status(None)["client"]["name"], "Lok Awaaz")
        (home / CLIENT_FILE).write_text("{bad")
        self.assertIsNone(desk.api.status(None)["client"])        # a damaged file never breaks the Desk


class LobbyTests(Base):
    def setUp(self):
        super().setUp()
        self.server = LobbyServer(self.clients(), STATIC, 0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def call(self, method, path, body=None, headers=None):
        h = {"Host": f"127.0.0.1:{self.port}"}
        if method != "GET":
            h["X-Desk"] = "1"
            h["Content-Type"] = "application/json"
        for k, v in (headers or {}).items():
            if v is None:
                h.pop(k, None)
            else:
                h[k] = v
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        data = None if body is None else json.dumps(body).encode("utf-8")
        conn.request(method, path, body=data, headers=h)
        res = conn.getresponse()
        raw = res.read()
        conn.close()
        return res, raw

    def test_page_and_files(self):
        res, raw = self.call("GET", "/")
        self.assertEqual(res.status, 200)
        self.assertIn(b"clients.js", raw)
        self.assertIn("default-src 'self'", res.getheader("Content-Security-Policy"))
        for name in ("clients.js", "clients.css"):
            self.assertEqual(self.call("GET", f"/static/{name}")[0].status, 200)
        self.assertEqual(self.call("GET", "/static/app.js")[0].status, 404)   # only the papers list's own files
        self.assertEqual(self.call("GET", "/static/..%2fserver.py")[0].status, 404)

    def test_create_list_rename(self):
        res, raw = self.call("POST", "/api/clients", {"name": "Lok Awaaz"})
        self.assertEqual(res.status, 201)
        self.assertEqual(json.loads(raw)["id"], "lok-awaaz")
        res, raw = self.call("GET", "/api/clients")
        self.assertEqual([p["name"] for p in json.loads(raw)["clients"]], ["Lok Awaaz"])
        res, raw = self.call("PUT", "/api/clients/lok-awaaz", {"name": "Lok Awaaz Daily"})
        self.assertEqual(json.loads(raw)["name"], "Lok Awaaz Daily")
        res, raw = self.call("POST", "/api/clients", {"name": "Elsewhere", "home": str(self.tmp / "chosen")})
        self.assertEqual(res.status, 201)
        self.assertFalse((self.tmp / "chosen").exists())          # a page never chooses where a paper's files go
        res, raw = self.call("POST", "/api/clients", {"name": ""})
        self.assertEqual(res.status, 400)
        self.assertIn("name", json.loads(raw)["error"])
        self.assertEqual(self.call("PUT", "/api/clients/..", {"name": "x"})[0].status, 404)

    def test_requests_are_guarded(self):
        self.assertEqual(self.call("GET", "/api/clients", headers={"Host": "evil.example"})[0].status, 403)
        self.assertEqual(self.call("POST", "/api/clients", {"name": "A"}, headers={"X-Desk": None})[0].status, 403)
        self.assertEqual(self.call("POST", "/api/clients", {"name": "A"},
                                   headers={"Origin": "http://evil.example"})[0].status, 403)
        self.assertEqual(self.call("DELETE", "/api/clients/a")[0].status, 405)
        res, raw = self.call("POST", "/api/clients", headers={"Content-Length": "999999"})
        self.assertEqual(res.status, 413)
        self.assertEqual(json.loads(self.call("GET", "/api/clients")[1])["clients"], [])


def free_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get_json(port: int, path: str) -> dict:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", path, headers={"Host": f"127.0.0.1:{port}"})
    res = conn.getresponse()
    data = json.loads(res.read())
    conn.close()
    return data


if __name__ == "__main__":
    unittest.main()
