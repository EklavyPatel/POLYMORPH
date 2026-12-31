#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../backend"
if ! .venv/bin/python -m pip --version >/dev/null 2>&1; then python3 -m venv .venv; fi
.venv/bin/python -m pip install --disable-pip-version-check -r requirements.lock
.venv/bin/python -m pip check
