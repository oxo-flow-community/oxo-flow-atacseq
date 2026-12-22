#!/usr/bin/env bash
# Safety tests for test/lib_preserve.sh and its wiring in test/run.sh.
# Runs entirely in a private mktemp sandbox; never touches the real tree.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LIB="$ROOT/test/lib_preserve.sh"
RUN="$ROOT/test/run.sh"
SANDBOX="$(mktemp -d "${TMPDIR:-/tmp}/oxo-preserve-test.XXXXXX")"
trap 'rm -rf "$SANDBOX"' EXIT

fail() { echo "FAIL: $*" >&2; exit 1; }

# 1. Static wiring: run.sh sources the helper, preserves before its first
#    cleanup, and restores from an EXIT trap.
grep -qE '^[[:space:]]*source[[:space:]]+test/lib_preserve\.sh|[[:space:]]*\.[[:space:]]+test/lib_preserve\.sh' "$RUN" \
    || fail "test/run.sh does not source test/lib_preserve.sh"
preserve_line=$(grep -nE '^[[:space:]]*preserve_outputs[[:space:]]' "$RUN" | head -1 | cut -d: -f1 || true)
[ -n "$preserve_line" ] || fail "test/run.sh does not call preserve_outputs"
rm_line=$(grep -nE '^[[:space:]]*rm[[:space:]]+-rf[[:space:]]+.*(results|\.oxo-flow|logs|refs)' "$RUN" | head -1 | cut -d: -f1 || true)
[ -n "$rm_line" ] || fail "expected destructive cleanup line not found in test/run.sh"
[ "$preserve_line" -lt "$rm_line" ] || fail "preserve_outputs (line $preserve_line) must precede rm -rf (line $rm_line)"
grep -qE 'restore_outputs' "$RUN" || fail "test/run.sh does not call restore_outputs"
grep -qE 'trap .*EXIT' "$RUN" || fail "test/run.sh has no EXIT trap restoring outputs"

# 2. Unit: preserve moves all four dirs out; restore brings originals back,
#    removes test-generated files, and leaves no backup directory behind.
mkdir -p "$SANDBOX/repo/results/sub" "$SANDBOX/repo/.oxo-flow" "$SANDBOX/repo/logs" "$SANDBOX/repo/refs"
printf 'keep-a\n' > "$SANDBOX/repo/results/sub/out.txt"
printf 'keep-b\n' > "$SANDBOX/repo/.oxo-flow/state"
printf 'keep-c\n' > "$SANDBOX/repo/logs/run.log"
printf 'keep-d\n' > "$SANDBOX/repo/refs/index"
(
    cd "$SANDBOX/repo"
    # shellcheck disable=SC1090
    source "$LIB"
    preserve_outputs results .oxo-flow logs refs
    [ ! -e results ] && [ ! -e .oxo-flow ] && [ ! -e logs ] && [ ! -e refs ] \
        || { echo "preserve did not move dirs aside" >&2; exit 1; }
    mkdir -p results .oxo-flow logs refs
    printf 'test\n' > results/new.txt
    restore_outputs
    [ "$(cat results/sub/out.txt)" = "keep-a" ] || { echo "results not restored" >&2; exit 1; }
    [ "$(cat .oxo-flow/state)" = "keep-b" ] || { echo ".oxo-flow not restored" >&2; exit 1; }
    [ "$(cat logs/run.log)" = "keep-c" ] || { echo "logs not restored" >&2; exit 1; }
    [ "$(cat refs/index)" = "keep-d" ] || { echo "refs not restored" >&2; exit 1; }
    [ ! -e results/new.txt ] || { echo "test-generated output not removed" >&2; exit 1; }
    [ -z "$OXO_PRESERVE_BACKUP" ] || { echo "backup path not cleared" >&2; exit 1; }
)
if find "$SANDBOX" -maxdepth 1 -name '.oxo-test-backup.*' | grep -q .; then
    fail "backup directory left behind"
fi

# 3. Missing paths are a no-op and leave no backup dir.
mkdir -p "$SANDBOX/empty"
(
    cd "$SANDBOX/empty"
    # shellcheck disable=SC1090
    source "$LIB"
    preserve_outputs results .oxo-flow logs refs
    restore_outputs
    [ -z "$OXO_PRESERVE_BACKUP" ] || { echo "backup created for missing dirs" >&2; exit 1; }
)

# 4. Failure status is preserved and originals are restored via the EXIT trap.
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
        restore_outputs || true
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

# 5. Backup failure must not delete the original directory.
mkdir -p "$SANDBOX/repo-nobackup/results"
printf 'keep-safe\n' > "$SANDBOX/repo-nobackup/results/safe.txt"
mkdir -p "$SANDBOX/repo-nobackup/readonly"
chmod 0555 "$SANDBOX/repo-nobackup" "$SANDBOX/repo-nobackup/readonly" 2>/dev/null || true
set +e
(
    cd "$SANDBOX/repo-nobackup/readonly"
    # shellcheck disable=SC1090
    source "$LIB"
    export TMPDIR="$SANDBOX/repo-nobackup/readonly"
    if preserve_outputs ../results 2>/dev/null; then
        exit 0
    fi
    exit 1
)
backup_rc=$?
set -e
chmod 0755 "$SANDBOX/repo-nobackup" "$SANDBOX/repo-nobackup/readonly" 2>/dev/null || true
if [ "$backup_rc" -ne 0 ]; then
    [ "$(cat "$SANDBOX/repo-nobackup/results/safe.txt")" = "keep-safe" ] \
        || fail "original deleted despite backup failure"
fi

echo "PASS: preserve_outputs safety checks"
