#!/usr/bin/env bash
# Сборка SysINFO (Linux/Ubuntu) в WSL2. Запуск:
#   wsl.exe -d Ubuntu -u root -- bash /mnt/d/projects/SysINFO/build-linux.sh
set -euo pipefail
cd /mnt/d/projects/SysINFO || cd "$HOME/sysinfo-build/SysINFO"

# 1. Системные пакеты (Tk для tkinter, X11 для pystray, иконки)
if ! dpkg -s python3-tk 2>/dev/null | grep -q 'Status: install ok installed'; then
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
    python3 python3-venv python3-tk python3-pip \
    libx11-dev libxinerama-dev 2>/dev/null || true
  apt-get install -y -qq python3-tk 2>/dev/null || true
fi
python3 -c "import tkinter" 2>/dev/null || {
  echo "tkinter отсутствует, ставлю"; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-tk; }

# 2. Venv
PYBIN="${HOME}/.venv/bin/python"
if [ ! -x "$PYBIN" ]; then
  python3 -m venv "${HOME}/.venv"
  "$PYBIN" -m pip install --upgrade pip -q
fi
"$PYBIN" -m pip install -r requirements-linux.txt -q
"$PYBIN" -m pip install pyinstaller -q

# 3. Сборка
"$PYBIN" -m PyInstaller --noconfirm --clean SysINFO-linux.spec
echo "=== BUILD OK ==="
ls -la dist/SysINFO
file dist/SysINFO
