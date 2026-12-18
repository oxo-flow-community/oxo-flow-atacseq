#!/usr/bin/env bash
# Atomically stage a workdir-relative symlink to a rule's current input.
#
# fastqc and trimgalore (and their paired-end twins) run concurrently in the
# shared workdir and both need <sample>.fastq.gz to point at the configured
# raw input.  The old `[ ! -f link ] && ln -s ...` idiom kept a stale link
# after config.raw_dir changed (or left a dangling link).  This helper:
#   * keeps a link that already points at the exact current target;
#   * replaces a stale or dangling symlink atomically (temp link + mv -f) so
#     concurrent callers never observe a missing link;
#   * refuses to clobber a foreign regular file/directory;
#   * fails closed when the staged target does not resolve to a file.
stage_input_link() {
    link="$1"
    target="$2"
    label="$3"
    if [ -L "$link" ]; then
        if [ "$(readlink "$link")" = "$target" ] && [ -f "$link" ]; then
            return 0
        fi
    elif [ -e "$link" ]; then
        echo "$label: refusing to replace non-symlink workdir path $link" >&2
        return 1
    fi
    tmp="${link}.tmp.$$"
    rm -f "$tmp"
    ln -s "$target" "$tmp"
    mv -f "$tmp" "$link"
    [ "$(readlink "$link")" = "$target" ] || {
        echo "$label: staging link $link does not point at $target" >&2
        return 1
    }
    [ -f "$link" ] || {
        echo "$label: staging link $link does not resolve to a file" >&2
        return 1
    }
}
