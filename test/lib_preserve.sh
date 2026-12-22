#!/usr/bin/env bash
# Preserve pre-existing workflow outputs around an acceptance test that must
# start from a clean tree. Source this file, call preserve_outputs <paths...>
# before any cleanup, and call restore_outputs from an EXIT trap.
#
# Paths must be non-empty relative paths without '.'/'..' components (nested
# paths such as sub/results are supported and restored to their original
# location). Entries are moved to a hidden sibling backup directory on the same
# filesystem (falling back to a copy, then a TMPDIR backup directory when the
# parent is not writable), so user results are never destroyed by the
# acceptance suite. Restoration stages each backup beside its target and
# commits it atomically; any failure leaves the backup intact, prints its
# location and returns nonzero.

OXO_PRESERVE_BACKUP=""
OXO_PRESERVE_PATHS=()

# Print a normalized relative path, or return 1 for unsupported paths.
_oxo_preserve_normalize_path() {
    local s="$1"
    while :; do
        case "$s" in
            ./*) s="${s#./}" ;;
            *) break ;;
        esac
    done
    while [ "${s%/}" != "$s" ]; do
        s="${s%/}"
    done
    [ -n "$s" ] || return 1
    case "$s" in
        /*) return 1 ;;
    esac
    case "/$s/" in
        *"/../"*|*"/./"*|*"//"*) return 1 ;;
    esac
    printf '%s\n' "$s"
}

# Remove a helper-owned tree (backup, staging, or displaced target copy),
# making directories writable first so read-only modes preserved from user
# outputs cannot block cleanup. Never pass the user's live target to this.
_oxo_preserve_remove_tree() {
    local path="$1"
    [ -n "$path" ] || return 0
    if [ ! -e "$path" ] && [ ! -L "$path" ]; then
        return 0
    fi
    if [ -d "$path" ] && [ ! -L "$path" ]; then
        # Paths are absolute or './'-prefixed; no leading dash option ambiguity.
        chmod u+rwx "$path" 2>/dev/null || true
        find "$path" -type d -exec chmod u+rwx {} \; 2>/dev/null || true
    fi
    rm -rf -- "$path"
}

preserve_outputs() {
    local p rel dest backup parent
    local -a normalized

    [ "$#" -gt 0 ] || return 0
    normalized=()
    # Validate every path before creating a backup or moving anything.
    for p in "$@"; do
        if ! rel=$(_oxo_preserve_normalize_path "$p"); then
            echo "ERROR: unsupported preserve path '$p': must be a non-empty relative path without '.' or '..' components" >&2
            return 1
        fi
        normalized+=("$rel")
    done
    # Reject duplicate or nested paths: moving a parent and a child into the
    # same backup tree would make restore ambiguous.
    local i=0 j a b
    while [ "$i" -lt "${#normalized[@]}" ]; do
        a="${normalized[$i]}"
        j=$((i + 1))
        while [ "$j" -lt "${#normalized[@]}" ]; do
            b="${normalized[$j]}"
            case "$a/" in "$b"/*) echo "ERROR: overlapping preserve paths '$a' and '$b'" >&2; return 1 ;; esac
            case "$b/" in "$a"/*) echo "ERROR: overlapping preserve paths '$a' and '$b'" >&2; return 1 ;; esac
            j=$((j + 1))
        done
        i=$((i + 1))
    done

    for rel in "${normalized[@]}"; do
        p="$rel"
        if [ ! -e "$p" ] && [ ! -L "$p" ]; then continue; fi
        if [ -z "$OXO_PRESERVE_BACKUP" ]; then
            parent=$(cd .. && pwd) || {
                echo "ERROR: could not resolve the parent directory for a backup of '$p'; aborting without deleting it" >&2
                return 1
            }
            backup=""
            if backup=$(mktemp -d "$parent/.oxo-test-backup.XXXXXX" 2>/dev/null) \
                && [ -n "$backup" ] && [ -d "$backup" ]; then
                :
            elif backup=$(mktemp -d "${TMPDIR:-/tmp}/oxo-test-backup.XXXXXX" 2>/dev/null) \
                && [ -n "$backup" ] && [ -d "$backup" ]; then
                :
            else
                backup=""
                echo "ERROR: could not create a backup directory for existing outputs; aborting without deleting them" >&2
                return 1
            fi
            OXO_PRESERVE_BACKUP="$backup"
        fi
        dest="$OXO_PRESERVE_BACKUP/$rel"
        if ! mkdir -p -- "$(dirname -- "$dest")"; then
            echo "ERROR: could not create backup directory for '$rel'; aborting without deleting it" >&2
            return 1
        fi
        if mv -- "$p" "$dest" 2>/dev/null; then
            :
        elif cp -a -- "$p" "$dest" 2>/dev/null; then
            if ! rm -rf -- "$p"; then
                # Never delete the backup copy here: rm may have partially
                # deleted the original before failing, so the backup is the
                # only complete copy. Register the path so restore_outputs can
                # recover it (and fail closed if restoration also fails).
                OXO_PRESERVE_PATHS+=("$rel")
                echo "ERROR: backed up existing '$p' to '$dest' but could not remove the original; the original may be partially modified. The complete backup is retained at: $OXO_PRESERVE_BACKUP" >&2
                return 1
            fi
        else
            echo "ERROR: could not back up existing '$p' before test cleanup; aborting without deleting it" >&2
            return 1
        fi
        OXO_PRESERVE_PATHS+=("$rel")
    done
    return 0
}

restore_outputs() {
    [ -n "$OXO_PRESERVE_BACKUP" ] || return 0
    local rc=0 rel backup_entry target parent stage_template stage_parent stage_item old

    # Bash 3.2 under `set -u` errors on "${arr[@]}" for an empty array.
    if [ "${#OXO_PRESERVE_PATHS[@]}" -eq 0 ]; then
        if [ -d "$OXO_PRESERVE_BACKUP" ]; then
            if ! rmdir -- "$OXO_PRESERVE_BACKUP" 2>/dev/null; then
                echo "ERROR: no outputs were preserved but backup directory is not empty; keeping it: $OXO_PRESERVE_BACKUP" >&2
                return 1
            fi
        elif [ -e "$OXO_PRESERVE_BACKUP" ] || [ -L "$OXO_PRESERVE_BACKUP" ]; then
            echo "ERROR: no outputs were preserved but backup path is not a directory; keeping it: $OXO_PRESERVE_BACKUP" >&2
            return 1
        fi
        OXO_PRESERVE_BACKUP=""
        return 0
    fi

    for rel in "${OXO_PRESERVE_PATHS[@]}"; do
        case "$rel" in
            ""|"."|".."|/*|*"/../"*|*"/./"*|*"//"*)
                echo "ERROR: refusing invalid restore path entry '$rel'; backup kept at '$OXO_PRESERVE_BACKUP'" >&2
                rc=1
                continue
                ;;
        esac
        backup_entry="$OXO_PRESERVE_BACKUP/$rel"
        target="./$rel"
        parent="${rel%/*}"
        if [ "$parent" = "$rel" ]; then
            parent="."
        fi
        if [ ! -e "$backup_entry" ] && [ ! -L "$backup_entry" ]; then
            echo "ERROR: backup entry missing for '$rel': $backup_entry" >&2
            rc=1
            continue
        fi
        if ! mkdir -p -- "$parent"; then
            echo "ERROR: could not recreate parent directory '$parent' for '$target'; backup kept" >&2
            rc=1
            continue
        fi
        if [ "$parent" = "." ]; then
            stage_template="./.oxo-restore.XXXXXX"
        else
            # Prefix with './' so a nested path whose first component starts
            # with '-' is not parsed as a mktemp option.
            stage_template="./$parent/.oxo-restore.XXXXXX"
        fi
        if ! stage_parent=$(mktemp -d "$stage_template" 2>/dev/null); then
            echo "ERROR: could not create a restore staging directory under '$parent' for '$target'; backup kept" >&2
            rc=1
            continue
        fi
        stage_item="$stage_parent/item"
        if ! cp -a -- "$backup_entry" "$stage_item"; then
            echo "ERROR: could not copy backup '$backup_entry' to restore '$target'; backup kept" >&2
            _oxo_preserve_remove_tree "$stage_parent" 2>/dev/null || true
            rc=1
            continue
        fi
        if [ ! -e "$stage_item" ] && [ ! -L "$stage_item" ]; then
            echo "ERROR: restore staging copy missing for '$target'; backup kept" >&2
            _oxo_preserve_remove_tree "$stage_parent" 2>/dev/null || true
            rc=1
            continue
        fi
        if [ -e "$target" ] || [ -L "$target" ]; then
            old="$stage_parent/replaced"
            if ! mv -- "$target" "$old"; then
                echo "ERROR: could not move aside existing '$target' before restore; backup kept" >&2
                _oxo_preserve_remove_tree "$stage_parent" 2>/dev/null || true
                rc=1
                continue
            fi
            if ! mv -- "$stage_item" "$target"; then
                if ! mv -- "$old" "$target" 2>/dev/null; then
                    echo "ERROR: failed to restore previous '$target' from '$old' after restore error; leaving '$stage_parent' intact" >&2
                    rc=1
                    continue
                fi
                echo "ERROR: could not restore '$target' from backup; backup kept" >&2
                _oxo_preserve_remove_tree "$stage_parent" 2>/dev/null || true
                rc=1
                continue
            fi
            _oxo_preserve_remove_tree "$old" 2>/dev/null \
                || echo "WARNING: restored '$target' but could not remove previous copy at '$old'" >&2
        else
            if ! mv -- "$stage_item" "$target"; then
                echo "ERROR: could not restore '$target' from backup; backup kept" >&2
                _oxo_preserve_remove_tree "$stage_parent" 2>/dev/null || true
                rc=1
                continue
            fi
        fi
        _oxo_preserve_remove_tree "$stage_parent" 2>/dev/null || true
    done

    if [ "$rc" -ne 0 ]; then
        echo "ERROR: restore_outputs failed; original outputs are preserved at: $OXO_PRESERVE_BACKUP" >&2
        return 1
    fi
    if ! _oxo_preserve_remove_tree "$OXO_PRESERVE_BACKUP"; then
        echo "ERROR: outputs restored but backup cleanup failed (could not remove backup directory); backup retained at: $OXO_PRESERVE_BACKUP" >&2
        return 1
    fi
    OXO_PRESERVE_BACKUP=""
    OXO_PRESERVE_PATHS=()
    return 0
}
