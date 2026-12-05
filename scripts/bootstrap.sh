#!/bin/sh
set -eu
TEAM_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
VENV_DIR=${VENV_DIR:-"$TEAM_DIR/.venv"}
PYTHON312=${PYTHON312:-}
if [ -z "$PYTHON312" ]; then
  PYTHON312=$(command -v python3.12 || true)
fi
if [ -z "$PYTHON312" ] || ! "$PYTHON312" -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12))'; then
  echo "请安装 Python 3.12，或用 PYTHON312=/完整路径/python3.12 指定解释器。" >&2
  exit 1
fi
"$PYTHON312" -m venv "$VENV_DIR"
"$VENV_DIR/bin/python" -m pip install --disable-pip-version-check --index-url "${PIP_INDEX_URL:-https://pypi.org/simple}" -r "$TEAM_DIR/requirements.txt"
echo "环境已就绪：$VENV_DIR/bin/python"
