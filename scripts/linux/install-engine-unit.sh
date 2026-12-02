#!/bin/bash
set -eu

UNIT=carnivore-engine.service
SYSTEMCTL="${SYSTEMCTL:-systemctl}"
HERE="$(cd "$(dirname "$0")/../.." && pwd)"
PYTHON="$HERE/venv/bin/python3"
CWD="$HERE"
ENABLE=1
UNINSTALL=0
while [ $# -gt 0 ]; do
    case "$1" in
        --python) PYTHON="$2"; shift 2 ;;
        --cwd) CWD="$2"; shift 2 ;;
        --no-enable) ENABLE=0; shift ;;
        --uninstall) UNINSTALL=1; shift ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

case "${XDG_CONFIG_HOME:-}" in /*) CONFIG="$XDG_CONFIG_HOME" ;; *) CONFIG="$HOME/.config" ;; esac
case "${XDG_DATA_HOME:-}" in /*) DATA="$XDG_DATA_HOME" ;; *) DATA="$HOME/.local/share" ;; esac
UNIT_DIR="$CONFIG/systemd/user"
UNIT_PATH="$UNIT_DIR/$UNIT"
LOG_FILE="$DATA/Carnivore Menubar/logs/server.log"

if [ "$UNINSTALL" = 1 ]; then
    "$SYSTEMCTL" --user disable --now "$UNIT" || true
    rm -f "$UNIT_PATH"
    "$SYSTEMCTL" --user daemon-reload
    exit 0
fi

if ! "$SYSTEMCTL" --user show-environment >/dev/null 2>&1; then
    echo "no user systemd answers (is XDG_RUNTIME_DIR set? try: export XDG_RUNTIME_DIR=/run/user/\$(id -u))" >&2
    exit 1
fi
[ -x "$PYTHON" ] || { echo "not an executable: $PYTHON" >&2; exit 1; }
[ -d "$CWD" ] || { echo "not a folder: $CWD" >&2; exit 1; }

q() {
    case "$1" in *[[:cntrl:]]*) echo "refusing a value with a control character" >&2; exit 1 ;; esac
    printf '"%s"' "$(printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' -e 's/%/%%/g' ${2:+-e 's/\$/$$/g'})"
}
envline() { [ -n "${2:-}" ] && printf 'Environment=%s\n' "$(q "$1=$2")" || true; }

umask 077
mkdir -p "$(dirname "$LOG_FILE")"; chmod 700 "$(dirname "$LOG_FILE")"
: >>"$LOG_FILE"; chmod 600 "$LOG_FILE"
mkdir -p "$UNIT_DIR"
TMP="$UNIT_PATH.$$.tmp"
{
    printf '[Unit]\nDescription=Carnivore engine\nAfter=network.target\n\n[Service]\nType=simple\n'
    case "$CWD" in *[[:cntrl:]]*) echo "refusing a value with a control character" >&2; exit 1 ;; esac
    printf 'WorkingDirectory=%s\n' "$(printf '%s' "$CWD" | sed 's/%/%%/g')"
    printf 'ExecStart=%s -m src.main\n' "$(q "$PYTHON" expand)"
    envline PATH "$PATH"
    envline XDG_DATA_HOME "${XDG_DATA_HOME:-}"
    envline XDG_STATE_HOME "${XDG_STATE_HOME:-}"
    envline XDG_CACHE_HOME "${XDG_CACHE_HOME:-}"
    envline CARNIVORE_STATE_DIR "${CARNIVORE_STATE_DIR:-}"
    envline CARNIVORE_LOG_FILE "$LOG_FILE"
    printf 'StandardOutput=append:%s\nStandardError=append:%s\n' "$(printf '%s' "$LOG_FILE" | sed 's/%/%%/g')" "$(printf '%s' "$LOG_FILE" | sed 's/%/%%/g')"
    printf 'KillMode=process\nRestart=on-failure\nRestartSec=10\n\n[Install]\nWantedBy=default.target\n'
} >"$TMP"
chmod 644 "$TMP"
mv -f "$TMP" "$UNIT_PATH"
"$SYSTEMCTL" --user daemon-reload
[ "$ENABLE" = 1 ] && "$SYSTEMCTL" --user enable --now "$UNIT"
echo "installed $UNIT_PATH"
if [ "$(loginctl show-user "$(id -un)" -p Linger --value 2>/dev/null || echo unknown)" != yes ]; then
    echo "the engine stops at your last logout; to keep it running run: sudo loginctl enable-linger $(id -un)"
fi
