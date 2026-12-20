#!/usr/bin/env python3
"""Fail-closed canonical path collision guard for atacseq outputs.

Runs as a preflight rule before oxo-flow can declare/roll back a destructive
output path. Resolves relative/absolute paths and existing symlink components
with os.path.realpath and also checks os.path.samefile (hard links/case
variants) where both paths exist.

Fails if any requested output resolves to the reference FASTA or if two output
paths resolve to the same location.
"""

import argparse
import os
import sys


def canonical(path):
    return os.path.realpath(os.path.abspath(os.path.expanduser(path)))


def same_location(left, right):
    if canonical(left) == canonical(right):
        return True
    try:
        if os.path.exists(left) and os.path.exists(right) and os.path.samefile(left, right):
            return True
    except OSError:
        pass
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--chromap-index")
    parser.add_argument("--fai")
    parser.add_argument("--chrom-sizes")
    args = parser.parse_args()

    reference = args.reference
    if not reference or not os.path.isfile(reference):
        sys.stderr.write(
            "config_path_guard: reference FASTA missing/not a file: %r\n" % reference
        )
        return 1

    outputs = []
    if args.chromap_index:
        outputs.append(("chromap_index", args.chromap_index))
    if args.fai:
        outputs.append(("fai", args.fai))
    if args.chrom_sizes:
        outputs.append(("chrom_sizes", args.chrom_sizes))

    for label, path in outputs:
        if not path:
            sys.stderr.write("config_path_guard: %s is empty\n" % label)
            return 1
        if same_location(path, reference):
            sys.stderr.write(
                "config_path_guard: %s resolves to the reference FASTA: "
                "%s -> %s (reference %s)\n"
                % (label, path, canonical(path), canonical(reference))
            )
            return 1

    for index, (left_label, left_path) in enumerate(outputs):
        for right_label, right_path in outputs[index + 1:]:
            if same_location(left_path, right_path):
                sys.stderr.write(
                    "config_path_guard: %s and %s resolve to the same output path: "
                    "%s -> %s and %s -> %s\n"
                    % (
                        left_label, right_label,
                        left_path, canonical(left_path),
                        right_path, canonical(right_path),
                    )
                )
                return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
