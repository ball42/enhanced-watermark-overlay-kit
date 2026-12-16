#!/usr/bin/env bash
# CI's browser job: Chromium's headless shell, the system libraries it needs, and a phone-like font.
#
# apt runs only for what the runner lacks: Chromium's libraries when the shell can't start without
# them, and the fonts when Liberation Sans is missing. Each apt step, and the browser download, is
# tried once more after CI_APT_WAIT seconds (30 by default) before the job fails.
#
# Usage: scripts/ci-tools.sh [venv]   (default .venv)
set -euo pipefail

venv="${1:-.venv}"
wait_s="${CI_APT_WAIT:-30}"

# Runs "$@"; on a failure, says so and runs it once more after wait_s.
again() {
  "$@" && return 0
  echo "::warning::'$*' failed; trying once more in ${wait_s}s (an Ubuntu mirror mid-sync fails this way)"
  sleep "$wait_s"
  "$@"
}

apt_get() { sudo apt-get update -qq && sudo apt-get install -y -qq "$@"; }

# The browser itself comes from Playwright's CDN, not apt.
again "$venv/bin/playwright" install --only-shell chromium

# Can the shell start with what the runner has? Then no apt at all.
launches() {
  "$venv/bin/python" - <<'PY'
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    p.chromium.launch().close()
PY
}

if launches >/dev/null 2>&1; then
  echo "chromium: its libraries are on the runner"
else
  again "$venv/bin/playwright" install-deps chromium-headless-shell
  launches
fi

# The pages use the reader's system font. A bare runner falls back to DejaVu Sans, which is much wider than a
# phone's, so text that fits on a phone measures as cut off. Liberation Sans has Arial's widths. CI only, and kept
# in the job's own folder, so nothing in a home directory changes.
if [ -n "${GITHUB_ENV:-}" ]; then
  if ! command -v fc-match >/dev/null || ! fc-list | grep -i LiberationSans-Regular >/dev/null; then
    again apt_get fontconfig fonts-liberation
  fi
  conf="$RUNNER_TEMP/fonts.conf"
  {
    echo '<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd"><fontconfig>'
    echo '<include ignore_missing="yes">/etc/fonts/fonts.conf</include>'
    for family in system-ui sans-serif sans; do
      echo "<match target=\"pattern\"><test name=\"family\"><string>$family</string></test>"
      echo '<edit name="family" mode="prepend" binding="strong"><string>Liberation Sans</string></edit></match>'
    done
    echo '</fontconfig>'
  } > "$conf"
  echo "FONTCONFIG_FILE=$conf" >> "$GITHUB_ENV"
  echo "system-ui: $(FONTCONFIG_FILE="$conf" fc-match system-ui)"
fi
