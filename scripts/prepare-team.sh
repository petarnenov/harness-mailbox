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
    copilot-mailbox/codex_wake.py \
    copilot-mailbox/team_ui_data.py copilot-mailbox/install-windows-command.ps1 copilot-mailbox/plugin.json \
    copilot-mailbox/extensions/mailbox/*.mjs; do
    copy_file "$file" "$root/$file" update
done

copy_file "$app/README.md" "$root/README.md" preserve
runtime=.agents/skills/mailbox-orchestrator/scripts
backup_dir=
for file in AGENTS.md CLAUDE.md templates/*.json .github/agents/*.agent.md \
    .agents/skills/mailbox-*/SKILL.md .agents/skills/mailbox-*/references/*.md .agents/skills/mailbox-*/scripts/*.py; do
    ensure_dir "$(dirname "$file")"
    case "$file" in
        "$runtime"/status_round*.py|"$runtime"/receive.py|"$runtime"/pending_wake_work.py|\
        "$runtime"/work_wake.py|"$runtime"/next_work*.py|"$runtime"/context_pack.py|\
        "$runtime"/mailbox_layout.py|"$runtime"/dispatch_task.py|"$runtime"/new_task.py|"$runtime"/issue_snapshots.py)
            # The runner, its imported siblings and the dispatch client must come from one checkout.
            if present "$root/$file"; then
                [ -f "$root/$file" ] && [ ! -L "$root/$file" ] ||
                    fail 'A managed mailbox runtime file is not a regular file.'
                if ! cmp -s "$file" "$root/$file"; then
                    if [ -z "$backup_dir" ]; then
                        ensure_dir .team-runtime-backups
                        backup_dir=$(mktemp -d "$root/.team-runtime-backups/upgrade.XXXXXX" 2>/dev/null) ||
                            fail 'Cannot create a private mailbox runtime backup directory.'
                    fi
                    cp -p "$root/$file" "$backup_dir/${file##*/}" 2>/dev/null ||
                        fail 'Cannot back up an existing mailbox runtime file.'
                fi
            fi
            copy_file "$file" "$root/$file" update
            ;;
        *) copy_file "$file" "$root/$file" preserve ;;
    esac
done
for host in .claude .github; do
    ensure_dir "$host/skills"
    for skill in mailbox-orchestrator mailbox-register-sessions; do
        link="$root/$host/skills/$skill"
        if ! present "$link"; then ln -s "../../.agents/skills/$skill" "$link"; fi
    done
done
