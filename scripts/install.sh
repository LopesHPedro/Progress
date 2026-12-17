#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_HOME="${XDG_DATA_HOME:-$HOME/.local/share}/progress-app"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"

echo "Instalando Progress a partir de $REPO_ROOT ..."

mkdir -p "$APP_HOME" "$BIN_DIR" "$APPS_DIR" "$ICONS_DIR"
rm -rf "$APP_HOME/progress"
cp -r "$REPO_ROOT/src/progress" "$APP_HOME/progress"

cat > "$BIN_DIR/progress" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="$APP_HOME\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/python3 -m progress "\$@"
EOF
chmod +x "$BIN_DIR/progress"

cat > "$BIN_DIR/progress-conky-status" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="$APP_HOME\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/python3 -m progress.conky_status "\$@"
EOF
chmod +x "$BIN_DIR/progress-conky-status"

cp "$REPO_ROOT/data/icons/progress.svg" "$ICONS_DIR/progress.svg"
sed "s|^Exec=.*|Exec=$BIN_DIR/progress|" "$REPO_ROOT/data/progress.desktop" > "$APPS_DIR/progress.desktop"
chmod 644 "$APPS_DIR/progress.desktop"

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" >/dev/null 2>&1 || true
fi

echo "Instalação concluída."
echo "Executável: $BIN_DIR/progress"
echo "Lançador:   $APPS_DIR/progress.desktop"
echo "Dados do usuário permanecem vazios até a primeira abertura e configuração."
