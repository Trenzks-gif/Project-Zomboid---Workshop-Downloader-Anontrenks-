#!/usr/bin/env bash
# Build a standalone app on Linux/macOS. Run from the project root:  bash packaging/build.sh
set -euo pipefail
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
pyinstaller packaging/pzwd.spec --noconfirm
echo
echo "Done. Run dist/PZWorkshopDownloader/PZWorkshopDownloader"
