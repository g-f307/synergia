#!/usr/bin/env bash
# A dedicated X11 screen and browser profile for one GERP run.
set -euo pipefail
umask 077

if [[ "${GERP_RPA_ISOLATED_SESSION:-}" != inside ]]; then
  export GERP_RPA_ISOLATED_SESSION=inside
  unset DISPLAY WAYLAND_DISPLAY XAUTHORITY
  exec dbus-run-session -- xvfb-run -a -s '-screen 0 1920x1080x24 -nolisten tcp' "$0" "$@"
fi

runtime="$(mktemp -d "${TMPDIR:-/tmp}/gerp-display.XXXXXX")"
wm_pid=
finish() {
  if [[ -n "$wm_pid" ]]; then
    kill "$wm_pid" 2>/dev/null || true
    wait "$wm_pid" 2>/dev/null || true
  fi
  python3 - "$runtime" <<'PY'
import shutil
import sys
shutil.rmtree(sys.argv[1], ignore_errors=True)
PY
}
trap finish EXIT
trap 'exit 143' TERM
trap 'exit 130' INT

original_config="${XDG_CONFIG_HOME:-$HOME/.config}"
original_cache="${XDG_CACHE_HOME:-$HOME/.cache}"
persistent_itw_cache="${GERP_ITW_CACHE:-${TMPDIR:-/tmp}/gerp-itw-cache}"
persistent_itw_config="${GERP_ITW_CONFIG:-${TMPDIR:-/tmp}/gerp-itw-config}"
export XDG_CONFIG_HOME="$runtime/config"
export XDG_CACHE_HOME="$persistent_itw_cache"
export XDG_DATA_HOME="$runtime/data"
export XDG_RUNTIME_DIR="$runtime/run"
export XDG_CURRENT_DESKTOP=X-Generic
export DESKTOP_SESSION=gerp-x11
export GDK_BACKEND=x11
export QT_QPA_PLATFORM=xcb
mkdir -p "$XDG_CACHE_HOME/icedtea-web/cache" \
  "$XDG_CONFIG_HOME" "$XDG_DATA_HOME/applications" "$XDG_RUNTIME_DIR" "$runtime/bin"
if [[ -n "${GERP_ITW_PUBLISHER_STORE:-}" ]]; then
  mkdir -p "$XDG_CONFIG_HOME/icedtea-web/security"
  install -m 0600 "$GERP_ITW_PUBLISHER_STORE" "$XDG_CONFIG_HOME/icedtea-web/security/trusted.certs"
else
  mkdir -p "$persistent_itw_config/security"
  ln -sfn "$persistent_itw_config" "$XDG_CONFIG_HOME/icedtea-web"
  if [[ -d "$original_config/icedtea-web" && "$original_config/icedtea-web" != "$persistent_itw_config" ]]; then
    cp -an "$original_config/icedtea-web/." "$persistent_itw_config/"
  fi
fi
if [[ -z "${GERP_RPA_DOWNLOADS:-}" ]]; then
  mkdir -p "$runtime/downloads"
  export GERP_RPA_DOWNLOADS="$runtime/downloads"
fi
if [[ -d "$original_cache/icedtea-web" && "$original_cache" != "$XDG_CACHE_HOME" ]]; then
  cp -an "$original_cache/icedtea-web/." "$XDG_CACHE_HOME/icedtea-web/"
fi

launcher="$(cd "$(dirname "$0")" && pwd -P)/download-browser.sh"
export BROWSER="$launcher"
ln -s "$launcher" "$runtime/bin/xdg-open"
export PATH="$runtime/bin:$PATH"
cat > "$XDG_DATA_HOME/applications/gerp-download.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=GERP download browser
Exec="$launcher" %u
MimeType=x-scheme-handler/http;x-scheme-handler/https;
NoDisplay=true
EOF
cat > "$XDG_CONFIG_HOME/mimeapps.list" <<'EOF'
[Default Applications]
x-scheme-handler/http=gerp-download.desktop;
x-scheme-handler/https=gerp-download.desktop;
EOF
if command -v gio >/dev/null 2>&1; then
  gio mime x-scheme-handler/http gerp-download.desktop >/dev/null
  gio mime x-scheme-handler/https gerp-download.desktop >/dev/null
fi

if command -v xfwm4 >/dev/null 2>&1; then
  xfwm4 --replace --compositor=off >"$runtime/window-manager.log" 2>&1 &
else
  openbox --replace >"$runtime/window-manager.log" 2>&1 &
fi
wm_pid=$!
for ((attempt = 0; attempt < 60; attempt++)); do
  if xprop -root _NET_SUPPORTING_WM_CHECK 2>/dev/null | grep -q 'window id # 0x[1-9a-f]'; then
    "$@"
    exit "$?"
  fi
  kill -0 "$wm_pid" 2>/dev/null || break
  sleep 0.2
done
printf '%s\n' 'O gerenciador de janelas X11 do GERP não iniciou.' >&2
exit 1
