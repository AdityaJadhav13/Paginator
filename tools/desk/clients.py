"""Pageinator Desk: the papers list (one Desk per newspaper; see tools/desk/README.md, "Several papers").

Usage (from the repository root):
    experiments/phase0/pdfx1/.venv/bin/python tools/desk/clients.py [--port 8760] [--root DIR] [--open]

Environment: PAGEINATOR_CLIENTS_HOME (the papers folder, default ~/PageinatorPrivate/clients) and, as for the Desk,
PAGEINATOR_DESK_PY (the server's Python, default experiments/phase0/pdfx1/.venv/bin/python).
"""
import sys

sys.dont_write_bytecode = True          # no __pycache__ in the repository

import argparse  # noqa: E402
import errno  # noqa: E402
import os  # noqa: E402
import signal  # noqa: E402
import threading  # noqa: E402
import webbrowser  # noqa: E402
from pathlib import Path  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from deskserver.clients import DEFAULT_ROOT, Clients  # noqa: E402
from deskserver.lobby import LobbyServer  # noqa: E402
from deskserver.util import DeskError  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="clients.py", description="Pageinator Desk: the papers list "
                                     "(listens on 127.0.0.1 only).")
    parser.add_argument("--port", type=int, default=8760, help="port on 127.0.0.1 (default 8760)")
    parser.add_argument("--root", help="the papers folder (default: $PAGEINATOR_CLIENTS_HOME, else "
                                       "~/PageinatorPrivate/clients)")
    parser.add_argument("--open", action="store_true", help="open the papers list in the web browser")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("the port must be between 1 and 65535")
    root = args.root or os.environ.get("PAGEINATOR_CLIENTS_HOME") or DEFAULT_ROOT
    url = f"http://127.0.0.1:{args.port}/"
    try:
        clients = Clients(root, repo_root=HERE.parents[1], lobby_url=url)
        server = LobbyServer(clients, HERE / "static", args.port)
    except DeskError as e:
        print(f"Pageinator papers list: {e.message}", file=sys.stderr)
        return 2
    except OSError as e:
        if e.errno == errno.EADDRINUSE:
            print(f"Pageinator papers list: port {args.port} is already in use. Is it already running? {url}",
                  file=sys.stderr)
            if args.open:
                webbrowser.open(url)
            return 0
        print(f"Pageinator papers list: cannot start ({e}).", file=sys.stderr)
        return 1
    print(f"Pageinator papers list: {url}\n  papers folder: {clients.root}\n  Press Ctrl+C to stop "
          "(the papers' Desks keep running).", file=sys.stderr, flush=True)

    def stop(signum: int, frame: object) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)
    if args.open:
        threading.Timer(0.3, webbrowser.open, (url,)).start()
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nPageinator papers list: stopping.", file=sys.stderr)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
