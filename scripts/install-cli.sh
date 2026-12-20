#!/bin/sh
# Install the standalone CLI without launching tmux, a provider, or Docker.
set -eu
fail() { printf '%s\n' "$1" >&2; exit 1; }
app=$(CDPATH= cd -P -- "$(dirname -- "$0")/.." && pwd -P)
case "${MAILBOX_ROOT:-}" in
    /*) ;;
    *) fail 'Set MAILBOX_ROOT to the absolute path of an existing mailbox containing projects.json.' ;;
esac
[ -d "$MAILBOX_ROOT" ] && [ -f "$MAILBOX_ROOT/projects.json" ] ||
    fail 'The selected mailbox directory must contain projects.json.'
root=$(CDPATH= cd -P -- "$MAILBOX_ROOT" && pwd -P)
# Update the CLI and its companion runtime together; do not make a new mailbox.
sh "$app/scripts/prepare-team.sh" "$root"
sh "$root/install-team.sh" --cli-only
