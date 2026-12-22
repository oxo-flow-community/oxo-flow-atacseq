#!/usr/bin/env bash
# Safety tests for test/lib_preserve.sh and its wiring in test/run.sh.
# Runs entirely in private mktemp sandboxes; never touches the real tree.
# Hermetic: uses TMPDIR and deterministic shims, no network, no host state.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LIB="$ROOT/test/lib_preserve.sh"
RUN="$ROOT/test/run.sh"
if ! SANDBOX="$(mktemp -d "${TMPDIR:-/tmp}/oxo-preserve-test.XXXXXX")"; then
    echo "FAIL: could not create preserve test sandbox" >&2
    exit 1
fi
REAL_MKTEMP="$(command -v mktemp)"
REAL_RM="$(command -v rm)"
REAL_MV="$(command -v mv)"
REAL_CP="$(command -v cp)"
trap 'chmod -R u+rwX "$SANDBOX" 2>/dev/null || true; rm -rf "$SANDBOX"' EXIT

fail() { echo "FAIL: $*" >&2; exit 1; }
note() { echo "note: $*" >&2; }

# 1. Static wiring: run.sh sources the helper, arms the EXIT trap before
#    preserve_outputs, preserves before its first cleanup, restores from that
#    trap, and does not mask restore failures.
grep -qE '^[[:space:]]*source[[:space:]]+test/lib_preserve\.sh|^[[:space:]]*\.[[:space:]]+test/lib_preserve\.sh' "$RUN" \
    || fail "test/run.sh does not source test/lib_preserve.sh"
preserve_line=$(grep -nE '^[[:space:]]*preserve_outputs[[:space:]]' "$RUN" | head -1 | cut -d: -f1 || true)
[ -n "$preserve_line" ] || fail "test/run.sh does not call preserve_outputs"
preserve_cmd=$(sed -n "${preserve_line}p" "$RUN")
for path in results .oxo-flow logs; do
    case " $preserve_cmd " in
        *" $path "*) ;;
        *) fail "preserve_outputs does not include $path" ;;
    esac
done
trap_line=$(grep -nE '^[[:space:]]*trap[[:space:]]+[^#]*EXIT' "$RUN" | head -1 | cut -d: -f1 || true)
[ -n "$trap_line" ] || fail "test/run.sh has no EXIT trap restoring outputs"
rm_line=$(grep -nE '^[[:space:]]*rm[[:space:]]+-rf[[:space:]].*(results|\.oxo-flow|logs)' "$RUN" | head -1 | cut -d: -f1 || true)
[ -n "$rm_line" ] || fail "expected destructive cleanup line not found in test/run.sh"
[ "$trap_line" -lt "$preserve_line" ] \
    || fail "EXIT trap (line $trap_line) must be armed before preserve_outputs (line $preserve_line)"
[ "$preserve_line" -lt "$rm_line" ] \
    || fail "preserve_outputs (line $preserve_line) must precede rm -rf (line $rm_line)"
grep -qE 'restore_outputs' "$RUN" || fail "test/run.sh does not call restore_outputs"
if grep -qE 'restore_outputs[[:space:]]*\|\|[[:space:]]*(true|:)' "$RUN"; then
    fail "test/run.sh masks restore_outputs failures with '|| true'"
fi
grep -qE 'restore_rc|restore_status' "$RUN" \
    || fail "test/run.sh does not capture restore_outputs failure status"

# 2. Unit: preserve moves all three dirs out; restore brings originals back,
#    removes test-generated files, and leaves no backup/staging directory.
mkdir -p "$SANDBOX/repo/results/sub" "$SANDBOX/repo/.oxo-flow" "$SANDBOX/repo/logs"
printf 'keep-a\n' > "$SANDBOX/repo/results/sub/out.txt"
printf 'keep-b\n' > "$SANDBOX/repo/.oxo-flow/state"
printf 'keep-c\n' > "$SANDBOX/repo/logs/run.log"
(
    cd "$SANDBOX/repo"
    # shellcheck disable=SC1090
    source "$LIB"
    preserve_outputs results .oxo-flow logs
    [ ! -e results ] && [ ! -e .oxo-flow ] && [ ! -e logs ] \
        || { echo "preserve did not move dirs aside" >&2; exit 1; }
    mkdir -p results .oxo-flow logs
    printf 'test\n' > results/new.txt
    restore_outputs
    [ "$(cat results/sub/out.txt)" = "keep-a" ] || { echo "results not restored" >&2; exit 1; }
    [ "$(cat .oxo-flow/state)" = "keep-b" ] || { echo ".oxo-flow not restored" >&2; exit 1; }
    [ "$(cat logs/run.log)" = "keep-c" ] || { echo "logs not restored" >&2; exit 1; }
    [ ! -e results/new.txt ] || { echo "test-generated output not removed" >&2; exit 1; }
    [ -z "$OXO_PRESERVE_BACKUP" ] || { echo "backup path not cleared" >&2; exit 1; }
)
if find "$SANDBOX" -maxdepth 1 -name '.oxo-test-backup.*' | grep -q .; then
    fail "backup directory left behind"
fi
if find "$SANDBOX/repo" -name '.oxo-restore.*' | grep -q .; then
    fail "restore staging directory left behind"
fi

# 2b. Nested preserve paths are stored/restored by their relative path, never
#     collapsed to a basename that could delete or shadow unrelated data.
mkdir -p "$SANDBOX/nested/repo/sub/results" "$SANDBOX/nested/repo/results"
printf 'nested-orig\n' > "$SANDBOX/nested/repo/sub/results/orig.txt"
printf 'unrelated\n' > "$SANDBOX/nested/repo/results/other.txt"
(
    cd "$SANDBOX/nested/repo"
    # shellcheck disable=SC1090
    source "$LIB"
    preserve_outputs ./sub/results/
    [ ! -e sub/results ] || { echo "nested path not moved" >&2; exit 1; }
    mkdir -p sub/results
    printf 'test-generated\n' > sub/results/new.txt
    restore_outputs
    [ "$(cat sub/results/orig.txt)" = "nested-orig" ] \
        || { echo "nested path not restored to original location" >&2; exit 1; }
    [ ! -e sub/results/new.txt ] || { echo "nested test output not removed" >&2; exit 1; }
    [ "$(cat results/other.txt)" = "unrelated" ] \
        || { echo "unrelated top-level results/ was deleted or modified" >&2; exit 1; }
    [ ! -e results/orig.txt ] || { echo "nested original restored to wrong basename path" >&2; exit 1; }
    [ -z "$OXO_PRESERVE_BACKUP" ] || { echo "nested backup path not cleared" >&2; exit 1; }
)
if find "$SANDBOX/nested" -maxdepth 2 -name '.oxo-test-backup.*' | grep -q .; then
    fail "nested backup directory left behind"
fi
if find "$SANDBOX/nested/repo" -name '.oxo-restore.*' | grep -q .; then
    fail "nested restore staging directory left behind"
fi

# 3. Missing paths are a no-op and leave no backup dir.
mkdir -p "$SANDBOX/empty"
(
    cd "$SANDBOX/empty"
    # shellcheck disable=SC1090
    source "$LIB"
    preserve_outputs results .oxo-flow logs
    restore_outputs
    [ -z "$OXO_PRESERVE_BACKUP" ] || { echo "backup created for missing dirs" >&2; exit 1; }
)
if find "$SANDBOX" -maxdepth 1 -name '.oxo-test-backup.*' | grep -q .; then
    fail "backup directory created for missing paths"
fi

# 4. Unsupported paths (absolute, traversal, dot components, empty) fail
#    closed before anything is moved; a valid path earlier in the same call
#    is also left untouched.
mkdir -p "$SANDBOX/invalid/repo/results" "$SANDBOX/invalid/repo/sub"
printf 'safe\n' > "$SANDBOX/invalid/repo/results/orig.txt"
printf 'safe-sub\n' > "$SANDBOX/invalid/repo/sub/keep.txt"
for bad in "../outside" "$SANDBOX/invalid/abs" "sub/../results" "." "./" "a//b" "" "sub/./results"; do
    set +e
    (
        cd "$SANDBOX/invalid/repo"
        # shellcheck disable=SC1090
        source "$LIB"
        preserve_outputs "$bad"
    ) >/dev/null 2>&1
    rc=$?
    set -e
    [ "$rc" -ne 0 ] || fail "unsupported preserve path accepted: '$bad'"
    [ "$(cat "$SANDBOX/invalid/repo/results/orig.txt")" = "safe" ] \
        || fail "unsupported path damaged results/ (bad='$bad')"
    [ ! -e "$SANDBOX/invalid/repo/results.orig" ] || fail "unexpected backup artifact"
done
set +e
(
    cd "$SANDBOX/invalid/repo"
    # shellcheck disable=SC1090
    source "$LIB"
    preserve_outputs results ../outside
) >/dev/null 2>&1
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "mixed valid+traversal call accepted"
[ "$(cat "$SANDBOX/invalid/repo/results/orig.txt")" = "safe" ] \
    || fail "mixed valid+traversal call moved results/ before validation"
for pair in "results results" "sub sub/results" "sub/results sub"; do
    set -- $pair
    set +e
    (
        cd "$SANDBOX/invalid/repo"
        # shellcheck disable=SC1090
        source "$LIB"
        preserve_outputs "$1" "$2"
    ) >/dev/null 2>&1
    rc=$?
    set -e
    [ "$rc" -ne 0 ] || fail "overlapping preserve paths accepted: $pair"
    [ "$(cat "$SANDBOX/invalid/repo/results/orig.txt")" = "safe" ] \
        || fail "overlapping paths moved results/ before validation: $pair"
done
if find "$SANDBOX/invalid" -maxdepth 2 -name '.oxo-test-backup.*' | grep -q .; then
    fail "backup directory created for invalid paths"
fi

# 5. Failure status is preserved and originals are restored via the EXIT trap.
mkdir -p "$SANDBOX/repo-fail/results"
printf 'keep-fail\n' > "$SANDBOX/repo-fail/results/orig.txt"
set +e
(
    cd "$SANDBOX/repo-fail"
    # shellcheck disable=SC1090
    source "$LIB"
    preserve_outputs results
    cleanup_on_exit() {
        local rc=$?
        local restore_rc=0
        restore_outputs || restore_rc=$?
        if [ "$restore_rc" -ne 0 ]; then
            echo "ERROR: failed to restore preserved outputs (restore rc=$restore_rc)" >&2
            if [ "$rc" -eq 0 ]; then rc=$restore_rc; fi
        fi
        exit "$rc"
    }
    trap cleanup_on_exit EXIT
    rm -rf results
    mkdir -p results
    printf 'partial\n' > results/partial.txt
    exit 7
)
rc=$?
set -e
[ "$rc" -eq 7 ] || fail "failure exit status was not preserved (got $rc)"
[ "$(cat "$SANDBOX/repo-fail/results/orig.txt")" = "keep-fail" ] \
    || fail "originals not restored on non-zero exit"
[ ! -e "$SANDBOX/repo-fail/results/partial.txt" ] \
    || fail "partial test output leaked after failure restore"

# 6. Backup failure must not delete the original directory. Deterministic,
#    root-safe: a failing mktemp makes backup creation fail everywhere.
mkdir -p "$SANDBOX/nobackup/repo/results" "$SANDBOX/nobackup/bin" "$SANDBOX/nobackup/tmp"
printf 'keep-safe\n' > "$SANDBOX/nobackup/repo/results/safe.txt"
cat > "$SANDBOX/nobackup/bin/mktemp" <<'EOF'
#!/bin/sh
echo "injected mktemp failure" >&2
exit 1
EOF
chmod +x "$SANDBOX/nobackup/bin/mktemp"
set +e
(
    cd "$SANDBOX/nobackup/repo"
    export PATH="$SANDBOX/nobackup/bin:$PATH"
    hash -r
    export TMPDIR="$SANDBOX/nobackup/tmp"
    # shellcheck disable=SC1090
    source "$LIB"
    preserve_outputs results
) 2>"$SANDBOX/nobackup/err.txt"
backup_rc=$?
set -e
[ "$backup_rc" -ne 0 ] || fail "preserve_outputs succeeded despite backup failure"
grep -q "could not create a backup directory" "$SANDBOX/nobackup/err.txt" \
    || fail "backup failure diagnostic missing"
[ "$(cat "$SANDBOX/nobackup/repo/results/safe.txt")" = "keep-safe" ] \
    || fail "original deleted despite backup failure"
if find "$SANDBOX/nobackup" -maxdepth 2 -name '.oxo-test-backup.*' | grep -q .; then
    fail "backup directory left behind after backup failure"
fi

# 6b. Copy-fallback failure to remove the original must fail closed: keep the
#     original and the complete backup, register the path, and report the
#     backup location accurately (deterministic mv/rm failure wrappers).
mkdir -p "$SANDBOX/copyfail/repo/results" "$SANDBOX/copyfail/bin"
printf 'keep-copyfail\n' > "$SANDBOX/copyfail/repo/results/orig.txt"
cat > "$SANDBOX/copyfail/bin/mv" <<'EOF'
#!/bin/sh
echo "injected mv failure" >&2
exit 1
EOF
cat > "$SANDBOX/copyfail/bin/rm" <<'EOF'
#!/bin/sh
echo "injected rm failure" >&2
exit 1
EOF
chmod +x "$SANDBOX/copyfail/bin/mv" "$SANDBOX/copyfail/bin/rm"
set +e
(
    cd "$SANDBOX/copyfail/repo"
    export PATH="$SANDBOX/copyfail/bin:$PATH"
    hash -r
    # shellcheck disable=SC1090
    source "$LIB"
    preserve_outputs results
) 2>"$SANDBOX/copyfail/err.txt"
copyfail_rc=$?
set -e
[ "$copyfail_rc" -ne 0 ] || fail "preserve_outputs succeeded despite copy-fallback rm failure"
[ "$(cat "$SANDBOX/copyfail/repo/results/orig.txt")" = "keep-copyfail" ] \
    || fail "copy-fallback rm failure deleted/changed original"
grep -q "could not remove the original" "$SANDBOX/copyfail/err.txt" \
    || fail "copy-fallback rm failure diagnostic missing"
grep -q "complete backup is retained at" "$SANDBOX/copyfail/err.txt" \
    || fail "copy-fallback rm failure must report the complete retained backup"
if grep -q "original left intact" "$SANDBOX/copyfail/err.txt"; then
    fail "copy-fallback rm failure still claims the original was left intact"
fi
copyfail_backup=$(find "$SANDBOX/copyfail" -maxdepth 1 -name '.oxo-test-backup.*' | head -1)
[ -n "$copyfail_backup" ] && [ -d "$copyfail_backup" ] \
    || fail "copy-fallback rm failure discarded the complete backup"
[ "$(cat "$copyfail_backup/results/orig.txt")" = "keep-copyfail" ] \
    || fail "copy-fallback rm failure backup is incomplete"

# 6c. A failure on a later preserve path leaves earlier moved paths restorable:
#     the caller restores them, the failing path stays untouched, and the
#     backup is removed only after restoration succeeds.
mkdir -p "$SANDBOX/partial-preserve/repo/results" \
    "$SANDBOX/partial-preserve/repo/logs" "$SANDBOX/partial-preserve/bin"
printf 'pp-results\n' > "$SANDBOX/partial-preserve/repo/results/orig.txt"
printf 'pp-logs\n' > "$SANDBOX/partial-preserve/repo/logs/orig.log"
cat > "$SANDBOX/partial-preserve/bin/mv" <<EOF
#!/bin/sh
case "\$*" in
    *" logs "*) echo "injected mv failure for logs" >&2; exit 1 ;;
esac
exec "$(command -v mv)" "\$@"
EOF
cat > "$SANDBOX/partial-preserve/bin/cp" <<EOF
#!/bin/sh
case "\$*" in
    *" logs "*) echo "injected cp failure for logs" >&2; exit 1 ;;
esac
exec "$(command -v cp)" "\$@"
EOF
chmod +x "$SANDBOX/partial-preserve/bin/mv" "$SANDBOX/partial-preserve/bin/cp"
set +e
(
    cd "$SANDBOX/partial-preserve/repo"
    export PATH="$SANDBOX/partial-preserve/bin:$PATH"
    hash -r
    # shellcheck disable=SC1090
    source "$LIB"
    preserve_outputs results logs 2>"$SANDBOX/partial-preserve/preserve.err"
    preserve_rc=$?
    [ "$preserve_rc" -ne 0 ] || exit 2
    [ ! -e results ] || exit 3
    [ "$(cat logs/orig.log)" = "pp-logs" ] || exit 4
    [ -n "$OXO_PRESERVE_BACKUP" ] && [ -d "$OXO_PRESERVE_BACKUP" ] || exit 5
    restore_outputs 2>"$SANDBOX/partial-preserve/restore.err"
    [ "$(cat results/orig.txt)" = "pp-results" ] || exit 6
    [ "$(cat logs/orig.log)" = "pp-logs" ] || exit 7
    [ -z "$OXO_PRESERVE_BACKUP" ] || exit 8
)
partial_preserve_rc=$?
set -e
[ "$partial_preserve_rc" -eq 0 ] || fail "partial preserve failure recovery failed (stage rc=$partial_preserve_rc)"
grep -q "could not back up existing 'logs'" "$SANDBOX/partial-preserve/preserve.err" \
    || fail "partial preserve failure diagnostic missing"
if find "$SANDBOX/partial-preserve" -maxdepth 2 -name '.oxo-test-backup.*' | grep -q .; then
    fail "backup left behind after partial preserve recovery"
fi

# 6d. Partial rm -rf failure after copy fallback (some entries deleted, then
#     failure): the complete backup must be retained and registered, the
#     diagnostic must be accurate, and restore must recover every entry.
mkdir -p "$SANDBOX/partial-rm/repo/results/locked" "$SANDBOX/partial-rm/bin"
printf 'victim\n' > "$SANDBOX/partial-rm/repo/results/victim.txt"
printf 'extra\n' > "$SANDBOX/partial-rm/repo/results/extra.txt"
printf 'secret\n' > "$SANDBOX/partial-rm/repo/results/locked/secret.txt"
chmod 0555 "$SANDBOX/partial-rm/repo/results/locked"
cat > "$SANDBOX/partial-rm/bin/mv" <<EOF
#!/bin/sh
case "\$*" in
    *".oxo-test-backup."*) echo "injected mv backup failure" >&2; exit 1 ;;
esac
exec "$REAL_MV" "\$@"
EOF
cat > "$SANDBOX/partial-rm/bin/rm" <<EOF
#!/bin/sh
case "\$*" in
    *".oxo-test-backup."*|*".oxo-restore."*|*"replaced"*)
        exec "$REAL_RM" "\$@"
        ;;
    *" results"|results)
        "$REAL_RM" -f -- "results/victim.txt"
        echo "injected partial rm failure" >&2
        exit 1
        ;;
esac
exec "$REAL_RM" "\$@"
EOF
chmod +x "$SANDBOX/partial-rm/bin/mv" "$SANDBOX/partial-rm/bin/rm"
set +e
(
    cd "$SANDBOX/partial-rm/repo"
    export PATH="$SANDBOX/partial-rm/bin:$PATH"
    hash -r
    # shellcheck disable=SC1090
    source "$LIB"
    set +e
    preserve_outputs results 2>"$SANDBOX/partial-rm/preserve.err"
    preserve_rc=$?
    set -e
    [ "$preserve_rc" -ne 0 ] || exit 10
    [ "${#OXO_PRESERVE_PATHS[@]}" -eq 1 ] || exit 11
    [ "${OXO_PRESERVE_PATHS[0]}" = "results" ] || exit 12
    [ -n "$OXO_PRESERVE_BACKUP" ] && [ -d "$OXO_PRESERVE_BACKUP" ] || exit 13
    [ "$(cat "$OXO_PRESERVE_BACKUP/results/victim.txt")" = "victim" ] || exit 14
    [ "$(cat "$OXO_PRESERVE_BACKUP/results/extra.txt")" = "extra" ] || exit 15
    [ "$(cat "$OXO_PRESERVE_BACKUP/results/locked/secret.txt")" = "secret" ] || exit 16
    [ ! -e results/victim.txt ] || exit 17
    restore_rc=0
    restore_outputs 2>"$SANDBOX/partial-rm/restore.err" || restore_rc=$?
    [ "$restore_rc" -eq 0 ] || exit 18
    [ "$(cat results/victim.txt)" = "victim" ] || exit 19
    [ "$(cat results/extra.txt)" = "extra" ] || exit 20
    [ "$(cat results/locked/secret.txt)" = "secret" ] || exit 21
    [ -z "$OXO_PRESERVE_BACKUP" ] || exit 22
)
partial_rm_rc=$?
set -e
[ "$partial_rm_rc" -eq 0 ] || fail "partial-rm copy-fallback recovery failed (stage rc=$partial_rm_rc)"
grep -q "could not remove the original" "$SANDBOX/partial-rm/preserve.err" \
    || fail "partial-rm copy-fallback failure diagnostic missing"
grep -q "complete backup is retained at" "$SANDBOX/partial-rm/preserve.err" \
    || fail "partial-rm failure must report the complete retained backup"
if grep -q "original left intact" "$SANDBOX/partial-rm/preserve.err"; then
    fail "partial-rm failure falsely claims the original was left intact"
fi
if find "$SANDBOX/partial-rm" \( -name '.oxo-test-backup.*' -o -name '.oxo-restore.*' \) | grep -q .; then
    fail "backup or staging directory left behind after partial-rm recovery"
fi

# 6e. Read-only directory inside a preserved output tree must not make backup
#     cleanup fail after a successful restore (no false nonzero, no leftovers).
mkdir -p "$SANDBOX/readonly/repo/results/locked"
printf 'ro-top\n' > "$SANDBOX/readonly/repo/results/top.txt"
printf 'ro-secret\n' > "$SANDBOX/readonly/repo/results/locked/secret.txt"
chmod 0555 "$SANDBOX/readonly/repo/results/locked"
set +e
(
    cd "$SANDBOX/readonly/repo"
    # shellcheck disable=SC1090
    source "$LIB"
    preserve_outputs results
    [ ! -e results ] || exit 10
    mkdir -p results
    printf 'test\n' > results/new.txt
    restore_rc=0
    restore_outputs >"$SANDBOX/readonly/out.txt" 2>&1 || restore_rc=$?
    [ "$restore_rc" -eq 0 ] || { cat "$SANDBOX/readonly/out.txt" >&2; exit 11; }
    [ "$(cat results/top.txt)" = "ro-top" ] || exit 12
    [ "$(cat results/locked/secret.txt)" = "ro-secret" ] || exit 13
    [ ! -e results/new.txt ] || exit 14
    [ -z "$OXO_PRESERVE_BACKUP" ] || exit 15
)
readonly_rc=$?
set -e
[ "$readonly_rc" -eq 0 ] || fail "read-only output tree restore failed (stage rc=$readonly_rc)"
if find "$SANDBOX/readonly" \( -name '.oxo-test-backup.*' -o -name '.oxo-restore.*' \) | grep -q .; then
    fail "read-only restore left backup/staging directory behind"
fi
if ( touch "$SANDBOX/readonly/repo/results/locked/probe" ) 2>/dev/null; then
    note "read-only mode not enforced on this host; skipping restored-mode assertion"
    rm -f "$SANDBOX/readonly/repo/results/locked/probe"
else
    [ ! -e "$SANDBOX/readonly/repo/results/locked/probe" ] \
        || fail "read-only probe unexpectedly exists"
fi

# 6f. Recreated test target containing a read-only directory must be removed
#     safely (displaced-target cleanup) while the original is restored.
mkdir -p "$SANDBOX/readonly-old/repo/results/locked"
printf 'old-top\n' > "$SANDBOX/readonly-old/repo/results/top.txt"
printf 'old-secret\n' > "$SANDBOX/readonly-old/repo/results/locked/secret.txt"
chmod 0555 "$SANDBOX/readonly-old/repo/results/locked"
set +e
(
    cd "$SANDBOX/readonly-old/repo"
    # shellcheck disable=SC1090
    source "$LIB"
    preserve_outputs results
    mkdir -p results/locked
    printf 'new-top\n' > results/new.txt
    printf 'new-locked\n' > results/locked/new.txt
    chmod 0555 results/locked
    restore_rc=0
    restore_outputs >"$SANDBOX/readonly-old/out.txt" 2>&1 || restore_rc=$?
    [ "$restore_rc" -eq 0 ] || { cat "$SANDBOX/readonly-old/out.txt" >&2; exit 10; }
    [ "$(cat results/top.txt)" = "old-top" ] || exit 11
    [ "$(cat results/locked/secret.txt)" = "old-secret" ] || exit 12
    [ ! -e results/new.txt ] || exit 13
    [ ! -e results/locked/new.txt ] || exit 14
    [ -z "$OXO_PRESERVE_BACKUP" ] || exit 15
)
readonly_old_rc=$?
set -e
[ "$readonly_old_rc" -eq 0 ] || fail "recreated read-only target restore failed (stage rc=$readonly_old_rc)"
if find "$SANDBOX/readonly-old" \( -name '.oxo-test-backup.*' -o -name '.oxo-restore.*' \) | grep -q .; then
    fail "recreated read-only target left backup/staging directory behind"
fi

# 6g. Nested path whose first component starts with '-' must restore (mktemp
#     template must not be parsed as an option).
mkdir -p "$SANDBOX/hyphen/repo/-weird/results"
printf 'hyphen-orig\n' > "$SANDBOX/hyphen/repo/-weird/results/orig.txt"
set +e
(
    cd "$SANDBOX/hyphen/repo"
    # shellcheck disable=SC1090
    source "$LIB"
    preserve_outputs '-weird/results'
    [ ! -e ./-weird/results ] || exit 10
    restore_rc=0
    restore_outputs >"$SANDBOX/hyphen/out.txt" 2>&1 || restore_rc=$?
    [ "$restore_rc" -eq 0 ] || { cat "$SANDBOX/hyphen/out.txt" >&2; exit 11; }
    [ "$(cat ./-weird/results/orig.txt)" = "hyphen-orig" ] || exit 12
    [ -z "$OXO_PRESERVE_BACKUP" ] || exit 13
)
hyphen_rc=$?
set -e
[ "$hyphen_rc" -eq 0 ] || fail "leading-hyphen nested path restore failed (stage rc=$hyphen_rc)"
if find "$SANDBOX/hyphen" \( -name '.oxo-test-backup.*' -o -name '.oxo-restore.*' \) | grep -q .; then
    fail "leading-hyphen path restore left backup/staging directory behind"
fi

# 7a. Restore failure is fail-closed: return nonzero, keep backup intact, do
#     not delete the current target, and report where the backup lives. A
#     deterministic mktemp wrapper fails restore staging (root-safe).
mkdir -p "$SANDBOX/restore-fail/repo/results" "$SANDBOX/restore-fail/bin"
printf 'restore-orig\n' > "$SANDBOX/restore-fail/repo/results/orig.txt"
cat > "$SANDBOX/restore-fail/bin/mktemp" <<EOF
#!/bin/sh
case "\$*" in
    *.oxo-restore.*) echo "injected restore mktemp failure" >&2; exit 1 ;;
esac
exec "$REAL_MKTEMP" "\$@"
EOF
chmod +x "$SANDBOX/restore-fail/bin/mktemp"
(
    cd "$SANDBOX/restore-fail/repo"
    # shellcheck disable=SC1090
    source "$LIB"
    preserve_outputs results
    mkdir -p results
    printf 'partial\n' > results/partial.txt
    SAVED_PATH="$PATH"
    export PATH="$SANDBOX/restore-fail/bin:$PATH"
    hash -r
    set +e
    restore_outputs >"$SANDBOX/restore-fail/out.txt" 2>&1
    rc=$?
    set -e
    [ "$rc" -ne 0 ] || { echo "restore failure returned 0" >&2; cat "$SANDBOX/restore-fail/out.txt" >&2; exit 1; }
    [ -n "$OXO_PRESERVE_BACKUP" ] || { echo "backup path cleared on failure" >&2; exit 1; }
    [ -d "$OXO_PRESERVE_BACKUP" ] || { echo "backup directory deleted on failure" >&2; exit 1; }
    [ "$(cat "$OXO_PRESERVE_BACKUP/results/orig.txt")" = "restore-orig" ] \
        || { echo "backup content lost on failure" >&2; exit 1; }
    [ "$(cat results/partial.txt)" = "partial" ] \
        || { echo "current target was modified despite restore failure" >&2; exit 1; }
    grep -q "restore_outputs failed" "$SANDBOX/restore-fail/out.txt" \
        || { echo "restore failure summary missing" >&2; exit 1; }
    grep -qF "$OXO_PRESERVE_BACKUP" "$SANDBOX/restore-fail/out.txt" \
        || { echo "backup path not reported on restore failure" >&2; exit 1; }
    export PATH="$SAVED_PATH"
    hash -r
    restore_outputs
    [ "$(cat results/orig.txt)" = "restore-orig" ] \
        || { echo "retry restore did not restore originals" >&2; exit 1; }
    [ ! -e results/partial.txt ] || { echo "retry restore kept partial output" >&2; exit 1; }
    [ -z "$OXO_PRESERVE_BACKUP" ] || { echo "backup path not cleared after retry" >&2; exit 1; }
)
if find "$SANDBOX/restore-fail" -maxdepth 2 -name '.oxo-test-backup.*' | grep -q .; then
    fail "backup directory left behind after successful retry restore"
fi

# 7b. Permission-based restore failure (skipped explicitly when the filesystem
#     ignores mode bits, e.g. root); verifies fail-closed and retry recovery.
mkdir -p "$SANDBOX/perm/probe"
chmod 0555 "$SANDBOX/perm/probe"
if ( touch "$SANDBOX/perm/probe/probe" ) 2>/dev/null; then
    chmod 0755 "$SANDBOX/perm/probe"
    note "running as root or mode bits ignored; permission-based restore test skipped (deterministic tests still ran)"
else
    chmod 0755 "$SANDBOX/perm/probe"
    mkdir -p "$SANDBOX/perm/repo/results"
    printf 'perm-orig\n' > "$SANDBOX/perm/repo/results/orig.txt"
    (
        cd "$SANDBOX/perm/repo"
        # shellcheck disable=SC1090
        source "$LIB"
        preserve_outputs results
        mkdir -p results
        printf 'partial\n' > results/partial.txt
        chmod 0555 "$SANDBOX/perm/repo"
        set +e
        restore_outputs >"$SANDBOX/perm/out.txt" 2>&1
        rc=$?
        set -e
        chmod 0755 "$SANDBOX/perm/repo"
        [ "$rc" -ne 0 ] || { echo "unwritable-target restore returned 0" >&2; exit 1; }
        [ -n "$OXO_PRESERVE_BACKUP" ] && [ -d "$OXO_PRESERVE_BACKUP" ] \
            || { echo "backup not retained after permission failure" >&2; exit 1; }
        [ "$(cat "$OXO_PRESERVE_BACKUP/results/orig.txt")" = "perm-orig" ] \
            || { echo "backup content lost after permission failure" >&2; exit 1; }
        restore_outputs
        [ "$(cat results/orig.txt)" = "perm-orig" ] \
            || { echo "restore retry after chmod did not restore originals" >&2; exit 1; }
        [ -z "$OXO_PRESERVE_BACKUP" ] || { echo "backup path not cleared after retry" >&2; exit 1; }
    )
fi

# 7c. Partial multi-path restore failure: entries restored before the failing
#     one are restored, the failing target is left untouched, and the ENTIRE
#     backup (including entries already restored) is retained; unblocking and
#     retrying restores everything.
mkdir -p "$SANDBOX/partial/repo/a/results" "$SANDBOX/partial/repo/b/logs" \
    "$SANDBOX/partial/repo/.oxo-flow" "$SANDBOX/partial/bin"
printf 'partial-a\n' > "$SANDBOX/partial/repo/a/results/orig.txt"
printf 'partial-b\n' > "$SANDBOX/partial/repo/b/logs/orig.log"
printf 'partial-c\n' > "$SANDBOX/partial/repo/.oxo-flow/state"
cat > "$SANDBOX/partial/bin/mktemp" <<EOF
#!/bin/sh
case "\$*" in
    *b/.oxo-restore.*) echo "injected mktemp failure for b" >&2; exit 1 ;;
esac
exec "$REAL_MKTEMP" "\$@"
EOF
chmod +x "$SANDBOX/partial/bin/mktemp"
(
    cd "$SANDBOX/partial/repo"
    # shellcheck disable=SC1090
    source "$LIB"
    preserve_outputs a/results b/logs .oxo-flow
    mkdir -p a/results b/logs .oxo-flow
    printf 'test\n' > a/results/new.txt
    printf 'test\n' > b/logs/new.log
    printf 'test\n' > .oxo-flow/new.json
    SAVED_PATH="$PATH"
    export PATH="$SANDBOX/partial/bin:$PATH"
    hash -r
    set +e
    restore_outputs >"$SANDBOX/partial/out.txt" 2>&1
    rc=$?
    set -e
    [ "$rc" -ne 0 ] || { echo "partial restore failure returned 0" >&2; cat "$SANDBOX/partial/out.txt" >&2; exit 1; }
    [ -n "$OXO_PRESERVE_BACKUP" ] && [ -d "$OXO_PRESERVE_BACKUP" ] \
        || { echo "backup deleted despite partial restore failure" >&2; exit 1; }
    [ -d "$OXO_PRESERVE_BACKUP/a/results" ] && [ -d "$OXO_PRESERVE_BACKUP/b/logs" ] \
        && [ -d "$OXO_PRESERVE_BACKUP/.oxo-flow" ] \
        || { echo "backup entries removed before all restores succeeded" >&2; exit 1; }
    [ "$(cat a/results/orig.txt)" = "partial-a" ] && [ ! -e a/results/new.txt ] \
        || { echo "earlier path was not restored on partial failure" >&2; exit 1; }
    [ "$(cat .oxo-flow/state)" = "partial-c" ] && [ ! -e .oxo-flow/new.json ] \
        || { echo "later path was not attempted after partial failure" >&2; exit 1; }
    [ ! -e b/logs/orig.log ] && [ "$(cat b/logs/new.log)" = "test" ] \
        || { echo "failing target was modified despite restore failure" >&2; exit 1; }
    grep -q "restore_outputs failed" "$SANDBOX/partial/out.txt" \
        || { echo "partial restore failure summary missing" >&2; exit 1; }
    grep -qF "$OXO_PRESERVE_BACKUP" "$SANDBOX/partial/out.txt" \
        || { echo "partial restore backup path not reported" >&2; exit 1; }
    export PATH="$SAVED_PATH"
    hash -r
    restore_outputs
    [ "$(cat a/results/orig.txt)" = "partial-a" ] && [ "$(cat b/logs/orig.log)" = "partial-b" ] \
        && [ "$(cat .oxo-flow/state)" = "partial-c" ] \
        || { echo "retry did not restore all outputs after partial failure" >&2; exit 1; }
    [ ! -e a/results/new.txt ] && [ ! -e b/logs/new.log ] && [ ! -e .oxo-flow/new.json ] \
        || { echo "retry left test-generated outputs behind" >&2; exit 1; }
    [ -z "$OXO_PRESERVE_BACKUP" ] || { echo "backup path not cleared after retry" >&2; exit 1; }
)
if find "$SANDBOX/partial" -maxdepth 2 -name '.oxo-test-backup.*' | grep -q .; then
    fail "backup directory left behind after partial retry restore"
fi
if find "$SANDBOX/partial/repo" -name '.oxo-restore.*' | grep -q .; then
    fail "restore staging directory left behind after partial retry"
fi

# 7d. A missing backup entry is reported as a restore failure and retains the
#     backup directory instead of silently succeeding.
mkdir -p "$SANDBOX/missing/repo/results"
printf 'missing-orig\n' > "$SANDBOX/missing/repo/results/orig.txt"
set +e
(
    cd "$SANDBOX/missing/repo"
    # shellcheck disable=SC1090
    source "$LIB"
    preserve_outputs results
    rm -rf -- "$OXO_PRESERVE_BACKUP/results"
    mkdir -p results
    printf 'partial\n' > results/partial.txt
    restore_outputs >"$SANDBOX/missing/out.txt" 2>&1
    rc=$?
    [ "$rc" -ne 0 ] || exit 1
    [ -n "$OXO_PRESERVE_BACKUP" ] && [ -d "$OXO_PRESERVE_BACKUP" ] || exit 2
    grep -q "backup entry missing" "$SANDBOX/missing/out.txt" || exit 3
)
missing_rc=$?
set -e
[ "$missing_rc" -eq 0 ] || fail "missing backup entry was not handled fail-closed (stage rc=$missing_rc)"

# 8. Bash 3.2 + `set -u`: an empty OXO_PRESERVE_PATHS array must not abort
#    cleanup, and an empty backup directory must be removed on restore.
(
    cd "$SANDBOX"
    # shellcheck disable=SC1090
    source "$LIB"
    mkdir -p "$SANDBOX/empty-backup"
    OXO_PRESERVE_BACKUP="$SANDBOX/empty-backup"
    OXO_PRESERVE_PATHS=()
    restore_outputs
    [ -z "$OXO_PRESERVE_BACKUP" ] || { echo "empty backup state not cleared" >&2; exit 1; }
    [ ! -e "$SANDBOX/empty-backup" ] || { echo "empty backup directory not removed" >&2; exit 1; }
)
mkdir -p "$SANDBOX/empty-paths/repo/results" "$SANDBOX/empty-paths/bin"
printf 'keep-empty\n' > "$SANDBOX/empty-paths/repo/results/orig.txt"
cat > "$SANDBOX/empty-paths/bin/mv" <<'EOF'
#!/bin/sh
exit 1
EOF
cat > "$SANDBOX/empty-paths/bin/cp" <<'EOF'
#!/bin/sh
exit 1
EOF
chmod +x "$SANDBOX/empty-paths/bin/mv" "$SANDBOX/empty-paths/bin/cp"
set +e
(
    cd "$SANDBOX/empty-paths/repo"
    export PATH="$SANDBOX/empty-paths/bin:$PATH"
    hash -r
    # shellcheck disable=SC1090
    source "$LIB"
    preserve_outputs results 2>"$SANDBOX/empty-paths/err.txt"
    preserve_rc=$?
    [ "$preserve_rc" -ne 0 ] || exit 2
    [ "${#OXO_PRESERVE_PATHS[@]}" -eq 0 ] || exit 3
    [ -n "$OXO_PRESERVE_BACKUP" ] && [ -d "$OXO_PRESERVE_BACKUP" ] || exit 4
    restore_outputs 2>>"$SANDBOX/empty-paths/err.txt"
)
empty_rc=$?
set -e
[ "$empty_rc" -eq 0 ] || fail "empty OXO_PRESERVE_PATHS restore failed (rc=$empty_rc)"
[ "$(cat "$SANDBOX/empty-paths/repo/results/orig.txt")" = "keep-empty" ] \
    || fail "empty-paths backup failure deleted original"
if grep -q "unbound variable" "$SANDBOX/empty-paths/err.txt"; then
    fail "empty OXO_PRESERVE_PATHS triggered bash unbound-variable error"
fi
if find "$SANDBOX/empty-paths" -maxdepth 2 -name '.oxo-test-backup.*' | grep -q .; then
    fail "empty backup directory leaked after failed preserve"
fi


# 9. Restore-failure injection through the actual test/run.sh (isolated stub
#    sandbox): (a) successful suite + successful restore exits 0 and restores
#    originals; (b) successful suite + failing restore exits nonzero and keeps
#    the backup; (c) failing suite + failing restore preserves the suite rc
#    while keeping the backup.
make_runsh_sandbox() {
    local sb="$1"
    mkdir -p "$sb/repo/test" "$sb/repo/results" "$sb/repo/.oxo-flow" \
        "$sb/repo/logs" "$sb/bin" "$sb/tmp"
    cp "$RUN" "$sb/repo/test/run.sh"
    cp "$LIB" "$sb/repo/test/lib_preserve.sh"
    cp "$ROOT/main.oxoflow" "$sb/repo/main.oxoflow"
    printf 'suite-preserved\n' > "$sb/repo/results/orig.txt"
    printf 'state\n' > "$sb/repo/.oxo-flow/state"
    printf 'log\n' > "$sb/repo/logs/run.log"
    cat > "$sb/repo/test/preserve_outputs_test.sh" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
    cat > "$sb/bin/python-stub" <<'EOF'
#!/bin/sh
exit 0
EOF
    cat > "$sb/bin/oxo-flow" <<'EOF'
#!/bin/sh
cmd="${1:-}"
shift || true
if [ "$cmd" = "validate" ] && [ -n "${STUB_FAIL_VALIDATE_RC:-}" ]; then
    echo "injected validate failure" >&2
    exit "$STUB_FAIL_VALIDATE_RC"
fi
case "$cmd" in
    validate|lint) exit 0 ;;
    debug)
        echo "stub debug output"
        exit 0
        ;;
    dry-run)
        wf=""
        json=0
        for a in "$@"; do
            case "$a" in
                *.oxoflow) wf="$a" ;;
                --json) json=1 ;;
            esac
        done
        if [ "$json" -eq 1 ]; then
            printf '{"name": "merge_replicates_cohort_S1_REP1"}\n'
            printf '{"name": "merge_replicates_cohort_S2_REP1"}\n'
            printf '{"name": "macs2_callpeak_cohort_S1_REP1"}\n'
            printf '{"name": "ucsc_bedgraphtobigwig_cohort_S1_REP1"}\n'
            exit 0
        fi
        case "$wf" in
            *.khmer-test-tmp.oxoflow)
                echo "  1. khmer_uniquekmers  [run: stub]"
                echo "  2. macs2_callpeak_S1  [run: stub]"
                echo 'GSIZE=$(cat results/genome/kmers.txt)'
                exit 0
                ;;
            *.refgunzip-test-tmp.oxoflow)
                echo "  1. gunzip_gtf  [run: stub]"
                echo "  2. homer_annotatepeaks_S1  [run: stub]"
                echo 'GTF="test/fixtures/genome/genes.gtf"'
                exit 0
                ;;
            *.refgffread-test-tmp.oxoflow)
                echo "  1. gffread  [run: stub]"
                echo "  2. homer_annotatepeaks_gff_S1  [run: stub]"
                echo "  3. homer_annotatepeaks_S1  [skip: when condition false]"
                exit 0
                ;;
            *.refbedgunzip-test-tmp.oxoflow)
                echo "  1. gunzip_gene_bed  [run: stub]"
                echo "  2. gunzip_tss_bed  [run: stub]"
                echo "  3. deeptools_plots_S1  [run: stub]"
                exit 0
                ;;
            *.mito-test-tmp.oxoflow)
                echo "Plan: would run: 30 | skip: 51 | completed: 0"
                echo "  1. mito::genome_blacklist_regions  [run: stub]"
                echo "  2. bamtools_filter_cohort_S1  [run: stub]"
                exit 0
                ;;
            *.refuntar-test-tmp.oxoflow)
                echo "  1. untar_bwa_index  [run: stub]"
                echo "  2. bwa_mem_cohort_S1  [run: stub]"
                exit 0
                ;;
            *.cons-gff-test-tmp.oxoflow)
                echo "Plan: would run: 33 | skip: 48 | completed: 0"
                echo "  1. cons::macs2_consensus  [run: stub]"
                echo "  2. cons::homer_annotatepeaks_consensus  [skip: when condition false]"
                echo "  3. cons::homer_annotatepeaks_consensus_gff  [run: stub]"
                exit 0
                ;;
        esac
        case "$*" in
            *"skip_consensus_peaks=false"*"skip_deseq2_qc=false"*)
                echo "Plan: would run: 33 | skip: 48 | completed: 0"
                echo "  1. cons::macs2_consensus  [run: stub]"
                echo "  2. cons::homer_annotatepeaks_consensus  [run: stub]"
                echo "  3. cons::subread_featurecounts  [run: stub]"
                echo "  4. cons::deseq2_qc  [run: stub]"
                exit 0
                ;;
            *"skip_consensus_peaks=false"*"skip_peak_annotation=true"*)
                echo "Plan: would run: 29 | skip: 52 | completed: 0"
                echo "  1. cons::macs2_consensus  [run: stub]"
                echo "  2. cons::subread_featurecounts  [run: stub]"
                echo "  3. cons::homer_annotatepeaks_consensus  [skip: when condition false]"
                echo "  4. cons::homer_annotatepeaks_consensus_gff  [skip: when condition false]"
                exit 0
                ;;
            *"skip_consensus_peaks=false"*)
                echo "Plan: would run: 32 | skip: 49 | completed: 0"
                echo "  1. cons::macs2_consensus  [run: stub]"
                echo "  2. cons::homer_annotatepeaks_consensus  [run: stub]"
                echo "  3. cons::subread_featurecounts  [run: stub]"
                echo "  4. cons::homer_annotatepeaks_consensus_gff  [skip: when condition false]"
                echo "  5. cons::deseq2_qc  [skip: when condition false]"
                exit 0
                ;;
            *"skip_merge_replicates=true"*)
                echo "Plan: would run: 57 | skip: 92 | completed: 0"
                echo "  1. merge_replicates_S1  [skip: when condition false]"
                echo "  2. merge_replicates_S2  [skip: when condition false]"
                exit 0
                ;;
            *"mito_name=chrM"*)
                echo "Plan: would run: 30 | skip: 51 | completed: 0"
                echo "  1. mito::genome_blacklist_regions  [run: stub]"
                echo "  2. bamtools_filter_cohort_S1  [run: stub]"
                exit 0
                ;;
            *"min_trimmed_reads=999999"*"save_trimmed=true"*)
                echo "Plan: would run: 29 | skip: 52 | completed: 0"
                echo "  1. trimgalore_cohort_S1  [run: stub]"
                exit 0
                ;;
        esac
        echo "To execute: 29 rules | would run: 29 | skip: 3"
        echo "  1. ref::khmer_uniquekmers  [skip: when condition false]"
        echo "  2. mito::genome_blacklist_regions  [skip: when condition false]"
        echo "  3. cons::macs2_consensus  [skip: when condition false]"
        echo "  4. qce::igv  [skip: when condition false]"
        exit 0
        ;;
esac
exit 0
EOF
    cat > "$sb/bin/mktemp" <<EOF
#!/bin/sh
case "\$*" in
    *.oxo-restore.*)
        if [ -f "$sb/repo/.inject-restore-fail" ]; then
            echo "injected mktemp failure during restore" >&2
            exit 1
        fi
        ;;
esac
exec "$REAL_MKTEMP" "\$@"
EOF
    chmod +x "$sb/repo/test/run.sh" "$sb/bin/python-stub" "$sb/bin/oxo-flow" "$sb/bin/mktemp"
}

# 9a. Control: successful suite, restore succeeds.
make_runsh_sandbox "$SANDBOX/run-ok"
set +e
(
    cd "$SANDBOX/run-ok/repo"
    export PATH="$SANDBOX/run-ok/bin:$PATH"
    export TMPDIR="$SANDBOX/run-ok/tmp"
    export OXO="$SANDBOX/run-ok/bin/oxo-flow"
    export PYTHON="$SANDBOX/run-ok/bin/python-stub"
    bash test/run.sh
) >"$SANDBOX/run-ok/out.txt" 2>&1
run_ok_rc=$?
set -e
[ "$run_ok_rc" -eq 0 ] || { cat "$SANDBOX/run-ok/out.txt" >&2; fail "stub suite with clean restore exited $run_ok_rc"; }
grep -q "PASS" "$SANDBOX/run-ok/out.txt" || fail "stub suite did not reach PASS"
[ "$(cat "$SANDBOX/run-ok/repo/results/orig.txt")" = "suite-preserved" ] \
    || fail "clean-restore run did not restore results/"
[ "$(cat "$SANDBOX/run-ok/repo/.oxo-flow/state")" = "state" ] \
    && [ "$(cat "$SANDBOX/run-ok/repo/logs/run.log")" = "log" ] \
    || fail "clean-restore run did not restore .oxo-flow/logs"
if find "$SANDBOX/run-ok/repo" -maxdepth 1 -name '.*-test-tmp.oxoflow' | grep -q .; then
    fail "run.sh left temporary workflow copies behind"
fi
if find "$SANDBOX/run-ok" -maxdepth 1 -name '.oxo-test-backup.*' | grep -q .; then
    fail "backup directory left behind after clean restore"
fi

# 9b. Successful suite + restore failure => nonzero exit, backup retained.
make_runsh_sandbox "$SANDBOX/run-inject-ok"
: > "$SANDBOX/run-inject-ok/repo/.inject-restore-fail"
set +e
(
    cd "$SANDBOX/run-inject-ok/repo"
    export PATH="$SANDBOX/run-inject-ok/bin:$PATH"
    export TMPDIR="$SANDBOX/run-inject-ok/tmp"
    export OXO="$SANDBOX/run-inject-ok/bin/oxo-flow"
    export PYTHON="$SANDBOX/run-inject-ok/bin/python-stub"
    bash test/run.sh
) >"$SANDBOX/run-inject-ok/out.txt" 2>&1
run_fail_restore_rc=$?
set -e
[ "$run_fail_restore_rc" -ne 0 ] || fail "test/run.sh returned 0 despite restore failure"
grep -q "PASS" "$SANDBOX/run-inject-ok/out.txt" \
    || fail "stub suite did not reach PASS before injected restore failure"
grep -q "restore_outputs failed" "$SANDBOX/run-inject-ok/out.txt" \
    || fail "run.sh did not surface restore failure"
grep -q "backup retained" "$SANDBOX/run-inject-ok/out.txt" \
    || fail "run.sh did not report retained backup"
backup_ok=$(find "$SANDBOX/run-inject-ok" -maxdepth 1 -name '.oxo-test-backup.*' | head -1)
[ -n "$backup_ok" ] && [ -d "$backup_ok" ] \
    || fail "backup directory not retained by run.sh on restore failure"
grep -qF "$(basename "$backup_ok")" "$SANDBOX/run-inject-ok/out.txt" \
    || fail "run.sh did not report retained backup path"
[ "$(cat "$backup_ok/results/orig.txt")" = "suite-preserved" ] \
    || fail "retained backup from run.sh lost preserved results"
[ ! -e "$SANDBOX/run-inject-ok/repo/results/orig.txt" ] \
    || fail "restore unexpectedly succeeded under injected failure"
[ "$(cat "$backup_ok/.oxo-flow/state")" = "state" ] \
    && [ "$(cat "$backup_ok/logs/run.log")" = "log" ] \
    || fail "retained backup missing other preserved directories"

# 9c. Failing suite status preserved while restore also fails.
make_runsh_sandbox "$SANDBOX/run-inject-fail"
: > "$SANDBOX/run-inject-fail/repo/.inject-restore-fail"
set +e
(
    cd "$SANDBOX/run-inject-fail/repo"
    export PATH="$SANDBOX/run-inject-fail/bin:$PATH"
    export TMPDIR="$SANDBOX/run-inject-fail/tmp"
    export OXO="$SANDBOX/run-inject-fail/bin/oxo-flow"
    export PYTHON="$SANDBOX/run-inject-fail/bin/python-stub"
    export STUB_FAIL_VALIDATE_RC=7
    bash test/run.sh
) >"$SANDBOX/run-inject-fail/out.txt" 2>&1
run_fail_rc=$?
set -e
[ "$run_fail_rc" -eq 7 ] || fail "test/run.sh did not preserve failing suite status (got $run_fail_rc)"
grep -q "restore_outputs failed" "$SANDBOX/run-inject-fail/out.txt" \
    || fail "run.sh did not report restore failure alongside suite failure"
grep -q "backup retained" "$SANDBOX/run-inject-fail/out.txt" \
    || fail "run.sh did not report retained backup alongside suite failure"
backup_fail=$(find "$SANDBOX/run-inject-fail" -maxdepth 1 -name '.oxo-test-backup.*' | head -1)
[ -n "$backup_fail" ] && [ -d "$backup_fail" ] \
    || fail "backup not retained when both suite and restore failed"
grep -qF "$(basename "$backup_fail")" "$SANDBOX/run-inject-fail/out.txt" \
    || fail "run.sh did not report retained backup path after suite failure"
[ "$(cat "$backup_fail/results/orig.txt")" = "suite-preserved" ] \
    || fail "retained backup lost results after suite+restore failure"

echo "PASS: preserve_outputs safety checks (bash ${BASH_VERSION})"
