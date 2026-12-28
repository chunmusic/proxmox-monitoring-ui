#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
exec /usr/bin/flock -n "$HOME/.config/pve-pulse/run.lock" /usr/bin/python3 -u pulse.py >>"$HOME/.config/pve-pulse/service.log" 2>&1
