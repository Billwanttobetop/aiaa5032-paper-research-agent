#!/bin/sh
cd "$(dirname "$0")" || exit 1
LAUNCHER=scripts/launch.py
[ -f "$LAUNCHER" ] || LAUNCHER=team/scripts/launch.py
for candidate in .venv/bin/python team/.venv/bin/python; do
  if [ -x "$candidate" ]; then
    exec "$candidate" -B "$LAUNCHER" "$@"
  fi
done
if command -v python3 >/dev/null 2>&1; then
  exec python3 -B "$LAUNCHER" "$@"
fi
echo 'Python was not found. Install Python 3.12 and run Setup first.' >&2
exit 1
