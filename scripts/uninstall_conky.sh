#!/usr/bin/env bash
set -euo pipefail

CONKY_DIR="$HOME/.conky"
PROGRESS_CONKY_DIR="$CONKY_DIR/MX-Progress"
STARTUP_FILE="$CONKY_DIR/conky-startup.sh"

pkill -f "MX-Progress-conkyrc" >/dev/null 2>&1 || true
rm -rf "$PROGRESS_CONKY_DIR"

if [ -f "$STARTUP_FILE" ]; then
  /usr/bin/python3 - "$STARTUP_FILE" <<'PY'
from pathlib import Path
import re
import sys

p = Path(sys.argv[1])
raw = p.read_text(encoding="utf-8")
pattern = re.compile(r"\n?# BEGIN progress-conky\n.*?# END progress-conky\n?", re.DOTALL)
updated = pattern.sub("\n", raw)
updated = re.sub(r"\n{3,}", "\n\n", updated).rstrip() + "\n"
p.write_text(updated, encoding="utf-8")
PY
fi

echo "Widget Conky do Progress removido de: $PROGRESS_CONKY_DIR"
