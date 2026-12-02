#!/usr/bin/env bash
set -euo pipefail
launcher="$(readlink -f -- "$0")"
exec node "$(dirname "$launcher")/download-browser.cjs" "${1:-}"
