#!/usr/bin/env bash
# Reat's Video Studio: visual browser installer for Linux (counterpart of install.bat).
# Finds a working Python 3.9+ (or fetches uv and an isolated Python 3.12 into .installer_runtime/), then starts the
# installer page. Nothing outside this folder is changed: no sudo, no PATH, no system packages.
#   bash install.sh                       normal start
#   bash install.sh --python /path/python use this interpreter for the installer itself
set -u
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR" || exit 1
export LC_ALL="${LC_ALL:-C.UTF-8}"

RUNTIME_DIR="$DIR/.installer_runtime"
PY_EXE=""

echo "============================================================================"
echo "  Reat's Video Studio: Visual Browser Installer (Linux)"
echo "  100% Local  |  Isolated Runtime  |  No sudo, no system changes"
echo "============================================================================"
echo

# Waits for Enter only when a person is watching, so a failed start in a terminal window stays readable.
pause_if_tty() { if [ -t 0 ]; then read -r -p "Press Enter to close..." _; fi; }
fail() { echo; echo "[ERROR] $*"; pause_if_tty; exit 1; }

# env_value FILE KEY: one value of a .env file (shared with the generated start_video_studio.sh)
. "$DIR/installer/read_env.sh" || exit 1

# Sets PY_EXE when $1 is a working Python 3.9+. The base interpreter is used, so the installer never runs from
# inside a venv it may have to repair or recreate.
candidate() {
    local cand="$1" base
    [ -n "$PY_EXE" ] && return 0
    [ -n "$cand" ] || return 0
    [ -d "$cand" ] && [ -x "$cand/bin/python" ] && cand="$cand/bin/python"
    [ -f "$cand" ] && [ -x "$cand" ] || return 0
    base="$("$cand" -I -c "import sys; sys.version_info >= (3, 9) or sys.exit(1); print(getattr(sys, '_base_executable', '') or sys.executable)" 2>/dev/null)" || return 0
    if [ -n "$base" ] && [ -x "$base" ]; then PY_EXE="$base"; else PY_EXE="$cand"; fi
}

find_runtime() {
    local d
    for d in "$RUNTIME_DIR"/python/*/; do
        [ -d "$d" ] || continue
        candidate "${d%/}/bin/python3"
    done
}

download() {    # url target
    if command -v curl >/dev/null 2>&1; then curl -fsSL --retry 2 -o "$2" "$1"
    elif command -v wget >/dev/null 2>&1; then wget -q -O "$2" "$1"
    else return 1; fi
}

find_uv() {
    local u
    for u in "$RUNTIME_DIR"/uv "$RUNTIME_DIR"/uv-*/uv; do
        if [ -x "$u" ] && "$u" --version >/dev/null 2>&1; then printf '%s' "$u"; return 0; fi
    done
    if command -v uv >/dev/null 2>&1; then command -v uv; return 0; fi
    return 1
}

# uv creates the studio venv with the Python version the studio wants, whatever the system ships.
# Prints why it failed and returns 1; the caller decides whether that is fatal.
ensure_uv() {
    UV_EXE="$(find_uv)" && return 0
    local arch
    case "$(uname -m)" in
        x86_64|amd64) arch="x86_64" ;;
        aarch64|arm64) arch="aarch64" ;;
        *) echo "[Bootstrap] No uv build for this processor ($(uname -m))."; return 1 ;;
    esac
    if ! mkdir -p "$RUNTIME_DIR"; then echo "[Bootstrap] Cannot create the folder \"$RUNTIME_DIR\"."; return 1; fi
    echo "[Bootstrap] Downloading the isolated Astral uv runtime into .installer_runtime/ ..."
    local tgz="$RUNTIME_DIR/uv.tar.gz"
    if ! download "https://github.com/astral-sh/uv/releases/latest/download/uv-$arch-unknown-linux-gnu.tar.gz" "$tgz" \
        || ! tar -xzf "$tgz" -C "$RUNTIME_DIR"; then
        rm -f "$tgz"
        echo "[Bootstrap] Could not download uv."
        return 1
    fi
    rm -f "$tgz"
    UV_EXE="$(find_uv)" || { echo "[Bootstrap] uv was downloaded but does not run on this system."; return 1; }
}

# --- Optional override: bash install.sh --python /path/to/python
if [ "${1:-}" = "--python" ]; then
    candidate "${2:-}"
    [ -n "$PY_EXE" ] || fail "--python does not point to a working Python 3.9 or newer: \"${2:-}\""
    shift 2
else
    # 1. isolated runtime from an earlier start  2. STUDIO_PYTHON from .env  3. local or parent venv  4. system python3
    find_runtime
    ENV_FILE="$DIR/.env"
    [ -f "$ENV_FILE" ] || ENV_FILE="$DIR/../.env"
    candidate "$(env_value "$ENV_FILE" STUDIO_PYTHON)"
    candidate "$DIR/venv/bin/python"
    candidate "$DIR/../venv/bin/python"
    candidate "$(command -v python3 2>/dev/null)"
fi

UV_EXE=""
if ! ensure_uv; then
    [ -n "$PY_EXE" ] || fail "Without uv there is no way to get Python here. Check your internet connection and start again, or pass: bash install.sh --python /usr/bin/python3"
    echo "[Bootstrap] Continuing without uv: the studio venv will be made with \"$PY_EXE -m venv\" (needs the python3-venv package)."
fi
if [ -z "$PY_EXE" ]; then
    echo "[Bootstrap] No working Python found. Installing an isolated Python 3.12 into .installer_runtime/python ..."
    "$UV_EXE" python install 3.12 --install-dir "$RUNTIME_DIR/python" --no-bin || fail "Failed to install the isolated Python 3.12. Check your internet connection and start again."
    find_runtime
    [ -n "$PY_EXE" ] || fail "Could not locate a working Python after the bootstrap."
fi

# without a desktop Python's webbrowser would start a text browser (lynx, w3m) inside this terminal
ARGS=()
HEADLESS=0
for arg in "$@"; do
    case "$arg" in
        --apply-profile|--apply-profile=*) HEADLESS=1 ;;
    esac
done
[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] || ARGS+=(--no-browser)
if [ "$HEADLESS" -eq 1 ]; then
    echo "[Installer] Running headless installer with: \"$PY_EXE\""
else
    echo "[Installer] Starting the local web server with: \"$PY_EXE\""
fi
echo
"$PY_EXE" -I "$DIR/installer/server.py" "${ARGS[@]}" "$@"
RC=$?
if [ "$RC" -ne 0 ] && [ "$RC" -ne 130 ] && [ "$RC" -ne 143 ]; then
    echo
    echo "[ERROR] The installer server exited with code $RC."
    [ "$HEADLESS" -eq 0 ] && pause_if_tty
fi
exit "$RC"
