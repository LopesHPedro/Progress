#!/usr/bin/env bash
set -euo pipefail

NO_START=0
for arg in "$@"; do
  case "$arg" in
    --no-start) NO_START=1 ;;
    *)
      echo "Uso: $0 [--no-start]" >&2
      exit 2
      ;;
  esac
done

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
"$REPO_ROOT/scripts/install.sh"

CONKY_DIR="$HOME/.conky"
PROGRESS_CONKY_DIR="$CONKY_DIR/MX-Progress"
STARTUP_FILE="$CONKY_DIR/conky-startup.sh"
DEFAULT_MX_RC="/usr/share/mx-conky-data/themes/MX-Infinity/MX-Infinity-conkyrc"
DEFAULT_MX_DIR="/usr/share/mx-conky-data/themes/MX-Infinity"

mkdir -p "$CONKY_DIR"
rm -rf "$PROGRESS_CONKY_DIR"
cp -r "$REPO_ROOT/data/conky/MX-Progress" "$PROGRESS_CONKY_DIR"

/usr/bin/python3 - "$STARTUP_FILE" "$DEFAULT_MX_RC" "$DEFAULT_MX_DIR" <<'PY'
from pathlib import Path
import re
import sys

startup_path = Path(sys.argv[1])
mx_rc = sys.argv[2]
mx_dir = sys.argv[3]

block = """# BEGIN progress-conky
conky -c "$HOME/.conky/MX-Progress/MX-Progress-conkyrc" &
# END progress-conky"""

pattern = re.compile(r"\n?# BEGIN progress-conky\n.*?# END progress-conky\n?", re.DOTALL)

if startup_path.exists():
    bak = startup_path.with_name(startup_path.name + ".bak")
    if not bak.exists():
        bak.write_text(startup_path.read_text(encoding="utf-8"), encoding="utf-8")
    raw = startup_path.read_text(encoding="utf-8")
    cleaned = pattern.sub("\n", raw).rstrip() + "\n"
    exit_match = re.search(r"^exit\s+0\b.*$", cleaned, flags=re.MULTILINE)
    if exit_match:
        idx = exit_match.start()
        prefix = cleaned[:idx].rstrip()
        suffix = cleaned[idx:].lstrip()
        new_text = (f"{prefix}\n\n{block}\n\n{suffix}").rstrip() + "\n"
    else:
        new_text = cleaned.rstrip() + f"\n\n{block}\n"
else:
    lines = [
        "#!/bin/sh",
        "# Gerado pelo instalador do Conky do Progress (preserva MX-Infinity + MX-Progress)",
        "",
        'if [ "$XDG_CURRENT_DESKTOP" = "XFCE" ]; then',
        "    tries=0",
        "    while ! pidof xfdesktop >/dev/null 2>&1 && [ \"$tries\" -lt 30 ]; do",
        "        tries=$((tries + 1))",
        "        sleep 1",
        "    done",
        "fi",
        "",
        "sleep 5",
        "killall conky >/dev/null 2>&1 || true",
        "",
    ]
    if Path(mx_rc).is_file():
        lines.extend([
            f'cd "{mx_dir}"',
            f'conky -c "{mx_rc}" &',
            "",
        ])
    lines.extend([block, "", "exit 0", ""])
    new_text = "\n".join(lines)

startup_path.write_text(new_text, encoding="utf-8")
startup_path.chmod(0o755)
PY

if [ "$NO_START" -eq 0 ] && command -v conky >/dev/null 2>&1 && { [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; }; then
  pkill -f "MX-Progress-conkyrc" >/dev/null 2>&1 || true
  sleep 0.2
  conky -c "$PROGRESS_CONKY_DIR/MX-Progress-conkyrc" >/dev/null 2>&1 &
fi

echo "Widget Conky do Progress instalado em: $PROGRESS_CONKY_DIR"
echo "Startup configurado em: $STARTUP_FILE"
