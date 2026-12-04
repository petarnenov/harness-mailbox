#!/bin/sh
# Deploy the published team files into the selected mailbox. Runtime records stay local.
set -eu
app=$(CDPATH= cd -P -- "$(dirname -- "$0")/.." && pwd -P)
root=$(CDPATH= cd -P -- "$1" && pwd -P)
cd "$app/workspace"

fail() { printf 'ERROR: %s\n' "$1" >&2; exit 1; }
present() { [ -e "$1" ] || [ -L "$1" ]; }
# Walk the destination one component at a time, before writing through it.
ensure_dir() {
    case "$1" in */*) ensure_dir "${1%/*}" ;; esac
    [ ! -L "$root/$1" ] || fail 'A team installation directory is a symbolic link. Check the selected mailbox.'
    if [ ! -d "$root/$1" ]; then
        mkdir "$root/$1" 2>/dev/null || [ -d "$root/$1" ] || fail 'Cannot prepare a directory for team.'
    fi
}
temp=
trap '[ -z "$temp" ] || rm -f "$temp"' EXIT
copy_file() {
    src=$1 dest=$2 mode=$3
    if present "$dest"; then
        [ -f "$dest" ] || fail 'An expected team file is occupied by another kind of entry.'
        if [ "$mode" = preserve ]; then return; fi
        [ ! -L "$dest" ] || fail 'A team program is a symbolic link. Check the mailbox installation.'
        if cmp -s "$src" "$dest" && { [ ! -x "$src" ] || [ -x "$dest" ]; }; then return; fi
    fi
    temp=$(mktemp "${dest%/*}/.team-setup.XXXXXX")
    cp -p "$src" "$temp"
    if [ "$mode" = preserve ]; then
        ln "$temp" "$dest" 2>/dev/null || [ -f "$dest" ]
        rm -f "$temp"
    else
        mv -f "$temp" "$dest"
    fi
    temp=
}

if [ ! "$root" -ef "$app" ]; then
    if ! present "$root/dashboard"; then ln -s "$app" "$root/dashboard"; fi
    [ "$root/dashboard" -ef "$app" ] || fail 'This mailbox already points to a different dashboard checkout.'
fi

# Only ship package files. The source checkout can also contain caches or local configuration.
ensure_dir copilot-mailbox/extensions/mailbox
for file in team install-team.sh copilot-mailbox/start copilot-mailbox/team copilot-mailbox/team_control.py \
    copilot-mailbox/codex_wake.py copilot-mailbox/watcher_reporter.py \
    copilot-mailbox/team_ui_data.py copilot-mailbox/install-windows-command.ps1 copilot-mailbox/plugin.json \
    copilot-mailbox/extensions/mailbox/*.mjs; do
    copy_file "$file" "$root/$file" update
done

copy_file "$app/README.md" "$root/README.md" preserve
backup_dir=
require_regular() {
    [ -f "$root/$1" ] && [ ! -L "$root/$1" ] || fail 'A managed mailbox runtime file is not a regular file.'
}
back_up() {
    if [ -z "$backup_dir" ]; then
        ensure_dir .team-runtime-backups
        backup_dir=$(mktemp -d "$root/.team-runtime-backups/upgrade.XXXXXX" 2>/dev/null) ||
            fail 'Cannot create a private mailbox runtime backup directory.'
    fi
    backup="$backup_dir/${1##*/}"
    if present "$backup"; then
        mkdir -p "$backup_dir/${1%/*}" 2>/dev/null || fail 'Cannot create the mailbox runtime backup directory.'
        backup="$backup_dir/$1"
    fi
    cp -p "$root/$1" "$backup" 2>/dev/null || fail 'Cannot back up an existing mailbox runtime file.'
}
# Carry local edits of an installed document over the new template; on a conflict the template wins.
merge_document() {
    file=$1
    if ! present "$root/$file"; then copy_file "$file" "$root/$file" preserve; return; fi
    require_regular "$file"
    temp=$(mktemp "$root/${file%/*}/.team-setup.XXXXXX" 2>/dev/null) || fail "Cannot update $file."
    cp -p "$root/$file" "$temp" 2>/dev/null || fail "Cannot update $file."
    merged=0
    python3 "$app/scripts/merge_installed_doc.py" --app "$app" --template "$file" --installed "$root/$file" \
        --output "$temp" >/dev/null 2>&1 || merged=$?
    case "$merged" in 0|3) ;; *) fail "Cannot update $file." ;; esac
    if cmp -s "$temp" "$root/$file"; then
        rm -f "$temp"
        temp=
        return
    fi
    back_up "$file"
    mv -f "$temp" "$root/$file" 2>/dev/null || fail "Cannot update $file."
    temp=
    [ "$merged" -eq 0 ] || printf 'NOTE: Local edits in %s could not all be kept; review the backup in %s.\n' \
        "$file" "${backup_dir#"$root"/}"
}
for file in AGENTS.md CLAUDE.md templates/*.json .github/agents/*.agent.md \
    .agents/skills/mailbox-*/SKILL.md .agents/skills/mailbox-*/references/*.md .agents/skills/mailbox-*/scripts/*.py; do
    ensure_dir "$(dirname "$file")"
    case "$file" in
        .agents/skills/mailbox-*/scripts/*.py)
            # Every mailbox script comes from this checkout, so the runner and its siblings always match.
            if present "$root/$file"; then
                require_regular "$file"
                cmp -s "$file" "$root/$file" || back_up "$file"
            fi
            copy_file "$file" "$root/$file" update
            ;;
        .agents/skills/mailbox-orchestrator/SKILL.md|.agents/skills/mailbox-orchestrator/references/*.md|\
        .agents/skills/mailbox-watcher/SKILL.md|.agents/skills/mailbox-register-sessions/SKILL.md)
            merge_document "$file"
            ;;
        *) copy_file "$file" "$root/$file" preserve ;;
    esac
done
for host in .claude .github; do
    ensure_dir "$host/skills"
    for skill in mailbox-orchestrator mailbox-register-sessions mailbox-watcher; do
        link="$root/$host/skills/$skill"
        if ! present "$link"; then ln -s "../../.agents/skills/$skill" "$link"; fi
    done
done
