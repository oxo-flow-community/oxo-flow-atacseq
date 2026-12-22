#!/usr/bin/env bash
# Preserve pre-existing workflow outputs around an acceptance test that must
# start from a clean tree. Source this file, call preserve_outputs <paths...>
# before any cleanup, and call restore_outputs from an EXIT trap.
#
# Directories are moved to a hidden sibling backup directory on the same
# filesystem (falling back to a copy when the parent is not writable), so
# user results are never destroyed by the acceptance suite.

OXO_PRESERVE_BACKUP=""
OXO_PRESERVE_PATHS=()

preserve_outputs() {
    local p base dest parent backup
    for p in "$@"; do
        if [ ! -e "$p" ] && [ ! -L "$p" ]; then continue; fi
        base=$(basename "$p")
        if [ -z "$OXO_PRESERVE_BACKUP" ]; then
            parent=$(cd .. && pwd)
            if backup=$(mktemp -d "$parent/.oxo-test-backup.XXXXXX" 2>/dev/null); then
                OXO_PRESERVE_BACKUP="$backup"
            else
                OXO_PRESERVE_BACKUP=$(mktemp -d "${TMPDIR:-/tmp}/oxo-test-backup.XXXXXX")
            fi
        fi
        dest="$OXO_PRESERVE_BACKUP/$base"
        if mv -- "$p" "$dest" 2>/dev/null; then
            :
        elif cp -a -- "$p" "$dest" 2>/dev/null; then
            rm -rf -- "$p"
        else
            echo "ERROR: could not back up existing '$p' before test cleanup; aborting without deleting it" >&2
            return 1
        fi
        OXO_PRESERVE_PATHS+=("$base")
    done
}

restore_outputs() {
    [ -n "$OXO_PRESERVE_BACKUP" ] || return 0
    local base
    for base in "${OXO_PRESERVE_PATHS[@]}"; do
        rm -rf -- "./$base"
        if [ -e "$OXO_PRESERVE_BACKUP/$base" ] || [ -L "$OXO_PRESERVE_BACKUP/$base" ]; then
            mv -- "$OXO_PRESERVE_BACKUP/$base" "./$base" 2>/dev/null \
                || cp -a -- "$OXO_PRESERVE_BACKUP/$base" "./$base"
        fi
    done
    rm -rf -- "$OXO_PRESERVE_BACKUP"
    OXO_PRESERVE_BACKUP=""
    OXO_PRESERVE_PATHS=()
}
