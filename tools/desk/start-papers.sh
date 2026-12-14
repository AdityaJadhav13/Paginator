#!/bin/sh
# Starts the Pageinator papers list (one Desk per newspaper) on this Mac and opens it in the browser.
# Papers: $PAGEINATOR_CLIENTS_HOME (default ~/PageinatorPrivate/clients), never inside the repository. The owner's own
# paper (~/PageinatorPrivate/desk) is listed where it is the first time.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
server_py="${PAGEINATOR_DESK_PY:-$repo/experiments/phase0/pdfx1/.venv/bin/python}"
if [ ! -x "$server_py" ]; then
  echo "Pageinator needs $server_py (see docs/DEVELOPMENT.md)." >&2
  exit 1
fi
export PYTHONDONTWRITEBYTECODE=1
cd "$repo"
exec "$server_py" tools/desk/clients.py --open "$@"
