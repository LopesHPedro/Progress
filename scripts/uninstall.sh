#!/usr/bin/env bash
set -euo pipefail

APP_HOME="${XDG_DATA_HOME:-$HOME/.local/share}/progress-app"
BIN_FILE="$HOME/.local/bin/progress"
DESKTOP_FILE="${XDG_DATA_HOME:-$HOME/.local/share}/applications/progress.desktop"
ICON_FILE="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps/progress.svg"

rm -rf "$APP_HOME" "$BIN_FILE" "$DESKTOP_FILE" "$ICON_FILE"

echo "Progress removido."
echo "Seus dados pessoais foram preservados em:"
echo "  ${XDG_DATA_HOME:-$HOME/.local/share}/progress"
echo "  ${XDG_CONFIG_HOME:-$HOME/.config}/progress"
echo "  ${XDG_STATE_HOME:-$HOME/.local/state}/progress"
echo "Para removê-los definitivamente (opcional), apague essas três pastas manualmente."
