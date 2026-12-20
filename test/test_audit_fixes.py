#!/usr/bin/env python3
"""Executed tests + old-logic mutation checks for the G1 audit findings.

Each test runs the real workflow through oxo-flow in a disposable sandbox with
the deterministic boundary stubs from test/run_branches.py. The mutation cases
temporarily restore the pre-fix shell logic in the sandbox copy and assert that
the old behavior is observable (and therefore fails the new contract checks).
"""

import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import run_branches as R

check = R.check


def mutate_file(sb, rel, replacements):
    path = sb.repo / rel
    text = path.read_text()
    for old, new in replacements:
        check(old in text, "mutation target missing in %s: %r" % (rel, old[:100]))
        text = text.replace(old, new)
    path.write_text(text)


def make_readonly_reference(sb):
    ro = sb.dir / "readonly_ref"
    ro.mkdir()
    shutil.copyfile(ROOT / "test" / "fixtures" / "genome" / "genome.fa", ro / "genome.fa")
    out = sb.repo / "refs" / "audit"
    out.mkdir(parents=True, exist_ok=True)
    os.chmod(ro / "genome.fa", 0o444)
    os.chmod(ro, 0o555)
    return ro, out


def restore_readonly(ro):
    if ro is not None and ro.exists():
        try:
            os.chmod(ro, 0o755)
        except OSError:
            pass
        try:
            os.chmod(ro / "genome.fa", 0o644)
        except OSError:
            pass


def ref_args(ro, out):
    values = [
        "prepare_reference=true",
        "reference=%s" % (ro / "genome.fa"),
        "fai=%s" % (out / "genome.fa.fai"),
        "chrom_sizes=%s" % (out / "genome.fa.sizes"),
        "bwa_index=refs/audit/bwa",
    ]
    return [x for v in values for x in ("--arg", v)]


def test_reference_readonly_and_old_mutation():
    sb = R.Sandbox("audit-readonly-ref")
    ro = None
    try:
        ro, out = make_readonly_reference(sb)
        p = sb.run(*ref_args(ro, out), "--rerun")
        check(p.returncode == 0, "read-only reference prepare_reference run failed")
        fai = out / "genome.fa.fai"
        sizes = out / "genome.fa.sizes"
        check(fai.exists() and fai.stat().st_size > 0,
              "custom_getchromsizes did not publish config.fai")
        check(sizes.exists() and sizes.read_text().splitlines()[0] == "chr1\t200000",
              "custom_getchromsizes chrom sizes wrong")
        check(sorted(x.name for x in ro.iterdir()) == ["genome.fa"],
              "read-only reference directory was mutated: %r" % list(ro.iterdir()))
        check(not (ro / "genome.fa.fai").exists(),
              "samtools faidx wrote beside the reference FASTA")
        faidx = [c for c in sb.calls() if c["tool"] == "samtools" and "sub=faidx" in c["extra"]]
        check(len(faidx) == 1 and "custom_getchromsizes" in faidx[0]["extra"],
              "samtools faidx did not run on a scratch symlink: %r" % faidx)
        pic = [c for c in sb.calls() if c["tool"] == "picard" and "MarkDuplicates" in c["extra"]]
        check(len(pic) == 2 and sb.out("bwa", "merged_library",
                                       "S1.mLb.mkD.sorted.bam").exists(),
              "consumers did not use generated config.fai / complete MarkDuplicates: %r" % pic)
    finally:
        restore_readonly(ro)
        sb.cleanup()

    # Mutation: restore old direct `samtools faidx {config.reference}` logic.
    sb = R.Sandbox("audit-readonly-old")
    ro = None
    try:
        ro, out = make_readonly_reference(sb)
        mutate_file(sb, "modules/reference.oxoflow", [
            ('samtools faidx "$SCRATCH/genome.fa"', 'samtools faidx {config.reference}'),
        ])
        p = sb.run(*ref_args(ro, out), "--rerun", expect=None)
        mutated = (ro / "genome.fa.fai").exists()
        check(p.returncode != 0 or mutated,
              "old direct faidx mutation did not fail/mutate on a read-only reference")
        check(not (out / "genome.fa.fai").exists(),
              "old direct faidx mutation unexpectedly published config.fai")
        check(p.returncode != 0,
              "old direct faidx should fail closed when writing beside a read-only reference")
    finally:
        restore_readonly(ro)
        sb.cleanup()


def test_macs2_filter_sort_old_mutations():
    # SE mutation: pre-fix hardcoded keep flags + shared sort -T prefix.
    sb = R.Sandbox("audit-mut-se")
    try:
        mutate_file(sb, "main.oxoflow", [
            ('FILTER_ARGS="-F 0x004"\n'
             '[ "{config.keep_dups}" = "true" ] || FILTER_ARGS="$FILTER_ARGS -F 0x0400"\n'
             '[ "{config.keep_multi_map}" = "true" ] || FILTER_ARGS="$FILTER_ARGS -q 1"',
             'FILTER_ARGS="-F 0x004 -F 0x0400 -q 1"'),
            ('    -T "$SCRATCH/sort" \\\\', '    -T {sample}.Lb.sorted \\\\'),
        ])
        p = sb.run("--arg", "keep_dups=true", "--arg", "keep_multi_map=true", "--rerun")
        check(p.returncode == 0, "SE mutation run failed")
        calls = sb.calls()
        views = [c for c in calls if c["tool"] == "samtools" and "sub=view" in c["extra"]
                 and "mLb.mkD.sorted.bam" in c["extra"]]
        check(len(views) == 2 and all(
            "-F 0x0400" in " ".join(c["args"]) and "-q 1" in " ".join(c["args"])
            for c in views),
            "old SE mutation did not reproduce hardcoded keep flags: %r" % views)
        sorts = [c for c in calls if c["tool"] == "samtools" and "sub=sort" in c["extra"]]
        check(any("-T" in c["args"] and
                  c["args"][c["args"].index("-T") + 1] in ("S1.Lb.sorted", "S2.Lb.sorted")
                  for c in sorts),
              "old SE mutation did not reproduce shared -T prefix: %r" % sorts)
    finally:
        sb.cleanup()

    # Paired mutation: pre-fix hardcoded BAM format/filter flags and shared-cwd
    # name-sort/orphan intermediates.
    sb = R.Sandbox("audit-mut-pe")
    try:
        mutate_file(sb, "main.oxoflow", [
            ('FORMAT="BAM"\n[ "{config.paired}" = "true" ] && FORMAT="BAMPE"',
             'FORMAT="BAM"'),
        ])
        mutate_file(sb, "modules/paired.oxoflow", [
            ('FILTER_ARGS="-F 0x004 -F 0x0008 -f 0x001"\n'
             '[ "{config.keep_dups}" = "true" ] || FILTER_ARGS="$FILTER_ARGS -F 0x0400"\n'
             '[ "{config.keep_multi_map}" = "true" ] || FILTER_ARGS="$FILTER_ARGS -q 1"',
             'FILTER_ARGS="-F 0x004 -F 0x0008 -f 0x001 -F 0x0400 -q 1"'),
            ('"$SCRATCH/{sample}.mLb.flT.name_sorted.bam"',
             '{sample}.mLb.flT.name_sorted.bam'),
            ('"$SCRATCH/{sample}.mLb.clN.orphan_removed.bam"',
             '{sample}.mLb.clN.orphan_removed.bam'),
            ('-T "$SCRATCH/name_sort"', '-T {sample}.mLb.flT.name_sorted'),
            ('-T "$SCRATCH/coord_sort"', '-T {sample}.mLb.clN.sorted'),
        ])
        p = sb.run("--arg", "paired=true", "--arg", "keep_dups=true",
                   "--arg", "keep_multi_map=true", "--rerun")
        check(p.returncode == 0, "paired mutation run failed")
        calls = sb.calls()
        macs = [c for c in calls if c["tool"] == "macs2"]
        check(len(macs) == 2 and all("format=BAM" in c["extra"] for c in macs) and
              not any("format=BAMPE" in c["extra"] for c in macs),
              "old paired mutation did not reproduce BAM format: %r" % macs)
        views = [c for c in calls if c["tool"] == "samtools" and "sub=view" in c["extra"]
                 and "mLb.mkD.sorted.bam" in c["extra"]]
        check(len(views) == 2 and all(
            "-F 0x0400" in " ".join(c["args"]) and "-q 1" in " ".join(c["args"])
            for c in views),
            "old paired mutation did not reproduce hardcoded keep flags: %r" % views)
        check((sb.repo / "S1.mLb.flT.name_sorted.bam").exists() and
              (sb.repo / "S1.mLb.clN.orphan_removed.bam").exists(),
              "old paired mutation did not leak shared-cwd intermediates")
    finally:
        sb.cleanup()


def test_chromap_declared_index_and_old_mutation():
    # Mutation: restore the pre-fix inline index build and shared-cwd SAM.
    sb = R.Sandbox("audit-mut-chromap")
    try:
        mutate_file(sb, "modules/aligners.oxoflow", [
            ('when = "!config.paired && config.aligner == \'chromap\' && config.chromap_index != \'\'"',
             'when = "false"'),
            ('depends_on = ["alt::chromap_index"]',
             '# depends_on = ["alt::chromap_index"]'),
            ('    "{config.chromap_index}",\n', ''),
            ('[ -s "{config.chromap_index}" ] || { echo "chromap_align: chromap index missing/empty (run alt::chromap_index): {config.chromap_index}" >&2; exit 1; }',
             '[ -f {config.chromap_index} ] || chromap -i -r {config.reference} -o {config.chromap_index}\n'
             '[ -s "{config.chromap_index}" ] || { echo "chromap_align: chromap index not produced: {config.chromap_index}" >&2; exit 1; }'),
            ('-o "$SCRATCH/{sample}.sam"', '-o {sample}.sam'),
            ('"$SCRATCH/{sample}.sam"', '{sample}.sam'),
        ])
        p = sb.run("--arg", "aligner=chromap",
                   "--arg", "chromap_index=refs/chromap/idx", "--rerun")
        check(p.returncode == 0, "old chromap mutation run failed")
        check((sb.repo / "S1.sam").exists() or (sb.repo / "S2.sam").exists(),
              "old chromap mutation did not reproduce shared-cwd SAM output")
        cp = [c for c in sb.calls() if c["tool"] == "chromap"]
        check(any("sub=index" in c["extra"] for c in cp),
              "old chromap mutation did not reproduce inline index build: %r" % cp)
    finally:
        sb.cleanup()


def main():
    R.failures.clear()
    for fn in (test_reference_readonly_and_old_mutation,
               test_macs2_filter_sort_old_mutations,
               test_chromap_declared_index_and_old_mutation):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            check(False, "%s raised %s: %s" % (fn.__name__, type(exc).__name__, exc))
    if R.failures:
        print("\n%d AUDIT-FIX FAILURE(S)" % len(R.failures))
        for failure in R.failures:
            print(" - %s" % failure)
        return 1
    print("audit fixes: all executed checks and old-logic mutations passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
