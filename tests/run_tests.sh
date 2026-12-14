#!/usr/bin/env bash
# Runs the studio's tests on Linux (counterpart of run_tests.ps1). From the studio folder:
#   bash tests/run_tests.sh            unit tests: Python, JavaScript, translations
#   bash tests/run_tests.sh --ui       the same plus the browser tests in tests/ui
#   bash tests/run_tests.sh --only-ui
# The Python of the studio is taken from .env (STUDIO_PYTHON, written by install.sh). Nothing here touches your
# library, drafts or settings: the unit tests work in temporary folders, the browser tests start their own copy.
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1
UI=""; ONLY_UI=""
for a in "$@"; do
    case "$a" in
        --ui) UI=1 ;;
        --only-ui) UI=1; ONLY_UI=1 ;;
        *) echo "Unknown option: $a (use --ui or --only-ui)"; exit 2 ;;
    esac
done
FAILED=()

studio_python() {
    local py c
    . "$ROOT/installer/read_env.sh"
    py="$(env_value "$ROOT/.env" STUDIO_PYTHON)"
    [ -d "$py" ] && py="$py/bin/python"
    if [ -n "$py" ] && [ -x "$py" ]; then printf '%s' "$py"; return 0; fi
    for c in "$ROOT/../venv/bin/python" "$ROOT/venv/bin/python"; do
        if [ -x "$c" ]; then printf '%s' "$c"; return 0; fi
    done
    return 1
}

step() {    # name command...
    local name="$1"; shift
    echo; echo "== $name"
    if "$@"; then echo "   $name: ok"; else echo "   $name: FAILED"; FAILED+=("$name"); fi
}

if [ -z "$ONLY_UI" ]; then
    PY="$(studio_python)" || { echo "No studio Python found. Run ./install.sh once first."; exit 1; }
    step "Python unit tests" "$PY" -m unittest discover -s tests -p 'test_*.py'
    step "Translations (de/en)" "$PY" -I tests/check_i18n.py
    if command -v node >/dev/null 2>&1; then
        step "JavaScript unit tests" node --test tests/*.test.cjs
    else
        echo "Node.js is not installed: JavaScript and browser tests are skipped (https://nodejs.org)."
    fi
fi

if [ -n "$UI" ]; then
    command -v node >/dev/null 2>&1 || { echo "The browser tests need Node.js (https://nodejs.org)."; exit 1; }
    cd "$ROOT/tests/ui" || exit 1
    if [ ! -d node_modules/@playwright/test ]; then
        step "Install the browser test tools (once)" npm install --no-fund --no-audit
        # Playwright's Chromium (about 150 MB). Missing system libraries: sudo npx playwright install-deps chromium
        step "Download the test browser (once)" npx playwright install chromium
    fi
    step "Browser tests" npx playwright test
    cd "$ROOT" || exit 1
fi

echo
if [ "${#FAILED[@]}" -gt 0 ]; then echo "Failed: ${FAILED[*]}"; exit 1; fi
echo "All tests passed."
exit 0
