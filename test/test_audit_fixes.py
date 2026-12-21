#!/usr/bin/env python3
"""Executed tests + old-logic mutation checks for the G1 audit findings.

Each test runs the real workflow through oxo-flow in a disposable sandbox with
the deterministic boundary stubs from test/run_branches.py. The mutation cases
temporarily restore the pre-fix shell logic in the sandbox copy and assert that
the old behavior is observable (and therefore fails the new contract checks).
"""

import json
import os
import re
import shutil
import subprocess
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


def prepare_entry(sb, entry):
    for output in entry.get("outputs_expanded", []):
        (sb.repo / output).parent.mkdir(parents=True, exist_ok=True)
    for input_path in entry.get("inputs_expanded", []):
        path = Path(input_path)
        p = path if path.is_absolute() else sb.repo / path
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("STUB_INPUT %s\n" % input_path)
    return entry


def run_rendered(sb, entry):
    """Execute the exact shell command rendered by oxo-flow dry-run."""
    prepare_entry(sb, entry)
    return subprocess.run(
        ["bash", "-c", entry["command"]], cwd=sb.repo, env=sb.env(),
        capture_output=True, text=True, timeout=60)


def set_control(sb, prefix, key, token="1"):
    (sb.dir / "control" / ("%s-%s" % (prefix, key))).write_text(token + "\n")


def clear_controls(sb):
    for path in (sb.dir / "control").iterdir():
        if path.name.startswith(("fail-", "empty-")):
            path.unlink()


def _check_reference_survived(sb, ref, before, label):
    check(ref.exists(), "%s: reference FASTA disappeared" % label)
    if ref.exists():
        check(ref.read_bytes() == before, "%s: reference FASTA bytes changed" % label)
    leftovers = sorted(p.name for p in ref.parent.glob("*.oxo-failed*"))
    check(not leftovers, "%s: engine rollback left %r" % (label, leftovers))


def _guard_collision_case(label, builder, expected):
    sb = R.Sandbox("audit-guard-" + label)
    try:
        ref = sb.repo / "test" / "fixtures" / "genome" / "genome.fa"
        aliases = sb.repo / "refs" / "aliases"
        aliases.mkdir(parents=True, exist_ok=True)
        os.symlink(os.path.relpath(ref, aliases), aliases / "ref.fa")
        os.link(ref, aliases / "hard.fa")
        before = ref.read_bytes()
        p = sb.run(*builder(sb, ref, aliases), "--rerun", expect=None)
        combined = p.stdout + p.stderr
        check(p.returncode != 0, "%s: collision guard did not fail the run" % label)
        check("config_path_guard:" in combined,
              "%s: failure did not come from config_path_guard: %s" % (label, combined[-1500:]))
        check(expected in combined,
              "%s: missing guard message %r in %s" % (label, expected, combined[-1500:]))
        _check_reference_survived(sb, ref, before, label)
        check(not (sb.repo / "refs" / "out" / "x").exists() and
              not (sb.repo / "refs" / "out" / "y").exists(),
              "%s: guard failed after creating a colliding output" % label)
    finally:
        sb.cleanup()


def test_path_collision_guard_b1_b2():
    def chromap(value):
        return lambda sb, ref, aliases: [
            "--arg", "aligner=chromap", "--arg", "chromap_index=" + value
        ]

    _guard_collision_case(
        "chromap-exact", chromap("test/fixtures/genome/genome.fa"),
        "chromap_index resolves to the reference FASTA")
    _guard_collision_case(
        "chromap-absolute", lambda sb, ref, aliases: chromap(str(ref))(sb, ref, aliases),
        "chromap_index resolves to the reference FASTA")
    _guard_collision_case(
        "chromap-dotdot", chromap("test/fixtures/genome/../genome/genome.fa"),
        "chromap_index resolves to the reference FASTA")
    _guard_collision_case(
        "chromap-symlink", chromap("refs/aliases/ref.fa"),
        "chromap_index resolves to the reference FASTA")
    _guard_collision_case(
        "chromap-hardlink", chromap("refs/aliases/hard.fa"),
        "chromap_index resolves to the reference FASTA")
    _guard_collision_case(
        "fai-reference",
        lambda sb, ref, aliases: [
            "--arg", "prepare_reference=true",
            "--arg", "fai=test/fixtures/genome/genome.fa"],
        "fai resolves to the reference FASTA")
    _guard_collision_case(
        "chromsizes-reference",
        lambda sb, ref, aliases: [
            "--arg", "prepare_reference=true",
            "--arg", "bwa_index=refs/audit/bwa",
            "--arg", "chrom_sizes=" + str(ref)],
        "chrom_sizes resolves to the reference FASTA")
    _guard_collision_case(
        "fai-symlink-reference",
        lambda sb, ref, aliases: [
            "--arg", "prepare_reference=true",
            "--arg", "bwa_index=refs/audit/bwa",
            "--arg", "fai=refs/aliases/ref.fa"],
        "fai resolves to the reference FASTA")

    def output_collision(sb, ref, aliases):
        (sb.repo / "refs" / "out").mkdir(parents=True, exist_ok=True)
        os.symlink("../out/x", aliases / "x_alias")
        return ["--arg", "prepare_reference=true",
                "--arg", "bwa_index=refs/audit/bwa",
                "--arg", "fai=refs/out/x", "--arg", "chrom_sizes=" + str(sb.repo / "refs/out/x")]

    _guard_collision_case(
        "fai-chromsizes-same", output_collision,
        "fai and chrom_sizes resolve to the same output path")

    def output_symlink_collision(sb, ref, aliases):
        (sb.repo / "refs" / "out").mkdir(parents=True, exist_ok=True)
        os.symlink("../out/y", aliases / "y_alias")
        return ["--arg", "prepare_reference=true",
                "--arg", "bwa_index=refs/audit/bwa",
                "--arg", "fai=refs/out/y", "--arg", "chrom_sizes=refs/aliases/y_alias"]

    _guard_collision_case(
        "outputs-symlink-same", output_symlink_collision,
        "fai and chrom_sizes resolve to the same output path")

    _guard_collision_case(
        "chromap-fai-same",
        lambda sb, ref, aliases: [
            "--arg", "aligner=chromap", "--arg", "chromap_index=refs/out/x",
            "--arg", "prepare_reference=true", "--arg", "bwa_index=refs/audit/bwa",
            "--arg", "fai=refs/out/x", "--arg", "chrom_sizes=refs/out/x.sizes"],
        "chromap_index and fai resolve to the same output path")


def _disable_path_guard(sb):
    mutate_file(sb, "modules/reference.oxoflow", [
        ('when = "config.prepare_reference || (!config.paired && config.aligner == \'chromap\')"',
         'when = "false"'),
        ('depends_on = ["ref::config_path_guard"]\n', ''),
    ])
    mutate_file(sb, "modules/aligners.oxoflow", [
        ('depends_on = ["ref::config_path_guard"]\n', ''),
        ('depends_on = ["ref::config_path_guard", "alt::chromap_index"]',
         'depends_on = ["alt::chromap_index"]'),
    ])


def test_path_guard_old_mutations():
    # B1 old behavior: the in-rule shell equality guard fires, but engine
    # rollback moves the declared output (the reference FASTA) aside.
    sb = R.Sandbox("audit-mut-guard-b1")
    try:
        _disable_path_guard(sb)
        ref = sb.repo / "test" / "fixtures" / "genome" / "genome.fa"
        before = ref.read_bytes()
        p = sb.run("--arg", "aligner=chromap",
                   "--arg", "chromap_index=test/fixtures/genome/genome.fa",
                   "--rerun", expect=None)
        changed = (not ref.exists()) or ref.read_bytes() != before
        leftover = sorted(p.name for p in ref.parent.glob("*.oxo-failed*"))
        check(p.returncode != 0, "old guard-disabled chromap collision unexpectedly succeeded")
        check(changed or leftover,
              "old guard-disabled chromap collision did not reproduce reference loss/rollback")
    finally:
        sb.cleanup()

    # B2 old behavior: custom_getchromsizes removes/overwrites config.fai
    # even when it resolves to config.reference.
    sb = R.Sandbox("audit-mut-guard-b2")
    try:
        _disable_path_guard(sb)
        ref = sb.repo / "test" / "fixtures" / "genome" / "genome.fa"
        before = ref.read_bytes()
        p = sb.run("--arg", "prepare_reference=true",
                   "--arg", "bwa_index=refs/audit/bwa",
                   "--arg", "fai=test/fixtures/genome/genome.fa",
                   "--rerun", expect=None)
        changed = (not ref.exists()) or ref.read_bytes() != before
        check(changed,
              "old guard-disabled prepare_reference fai=reference did not overwrite reference "
              "(rc=%d)" % p.returncode)
    finally:
        sb.cleanup()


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
            ('depends_on = ["ref::config_path_guard", "alt::chromap_index"]',
             '# depends_on = ["ref::config_path_guard", "alt::chromap_index"]'),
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


def test_chromap_index_reuse_rebuild_and_mutation():
    sb = R.Sandbox("audit-chromap-branches")
    try:
        args = ("--arg", "aligner=chromap",
                "--arg", "chromap_index=refs/chromap/idx", "--rerun")
        idx = sb.repo / "refs" / "chromap" / "idx"

        def index_calls():
            return [c for c in sb.calls()
                    if c["tool"] == "chromap" and "sub=index" in c["extra"]]

        p = sb.run(*args)
        check(p.returncode == 0, "chromap initial index build run failed")
        check(len(index_calls()) == 1 and idx.exists() and
              idx.read_text().startswith("STUB_CHROMAP_INDEX"),
              "initial chromap index build did not produce the declared index")
        check(not list(idx.parent.glob("idx.tmp.*")),
              "chromap index left a temporary publish file")

        # Reuse branch: index newer than reference => zero chromap -i calls.
        sb.clear_calls()
        p = sb.run(*args)
        check(p.returncode == 0, "chromap index reuse run failed")
        check(len(index_calls()) == 0,
              "up-to-date chromap index was rebuilt: %r" % index_calls())

        # Stale branch: index older than reference => exactly one rebuild.
        os.utime(idx, (1, 1))
        sb.clear_calls()
        p = sb.run(*args)
        check(p.returncode == 0, "chromap stale-index rebuild run failed")
        check(len(index_calls()) == 1,
              "stale chromap index was not rebuilt: %r" % index_calls())
        check(idx.stat().st_mtime > 1e9 and
              not list(idx.parent.glob("idx.tmp.*")),
              "stale chromap rebuild did not republish the index cleanly")

        # Mutation: remove the reuse condition; an up-to-date index must be
        # rebuilt, proving the reuse branch above was actually executed.
        mutate_file(sb, "modules/aligners.oxoflow", [
            ('if [ -s "{config.chromap_index}" ] && [ ! "{config.reference}" -nt "{config.chromap_index}" ]; then',
             'if false; then'),
        ])
        sb.clear_calls()
        p = sb.run(*args)
        check(p.returncode == 0, "chromap reuse-mutation run failed")
        check(len(index_calls()) == 1,
              "mutation removing index reuse did not rebuild an up-to-date index")
    finally:
        sb.cleanup()


def test_chromap_equality_shell_guards():
    sb = R.Sandbox("audit-chromap-equality")
    try:
        ref = sb.repo / "test" / "fixtures" / "genome" / "genome.fa"
        before = ref.read_bytes()
        p, d = sb.dry_run_json("--arg", "aligner=chromap",
                               "--arg", "chromap_index=test/fixtures/genome/genome.fa")
        check(p.returncode == 0, "chromap equality dry-run failed")
        plan = R.plan_by_name(d)
        expected = "chromap_index must differ from reference"
        for name in ("alt::chromap_index", "alt::chromap_align_cohort_S1"):
            sb.clear_calls()
            r = run_rendered(sb, plan[name])
            check(r.returncode != 0,
                  "%s equality shell guard did not fail closed" % name)
            check(expected in r.stderr,
                  "%s equality shell guard message missing: %s" % (name, r.stderr[-1000:]))
            cp = [c for c in sb.calls() if c["tool"] == "chromap"]
            check(not cp, "%s ran chromap despite equality guard: %r" % (name, cp))
            _check_reference_survived(sb, ref, before, name)
    finally:
        sb.cleanup()


def _keep_combo_flags(sb, paired, keep_dups, keep_multi_map):
    args = ["--arg", "keep_dups=" + keep_dups,
            "--arg", "keep_multi_map=" + keep_multi_map]
    if paired:
        args = ["--arg", "paired=true"] + args
    p, d = sb.dry_run_json(*args)
    check(p.returncode == 0, "keep-flag dry-run failed for %r" % (paired,))
    name = ("pe::bamtools_filter_pe_cohort_S1" if paired
            else "bamtools_filter_cohort_S1")
    entry = R.plan_by_name(d)[name]
    sb.clear_calls()
    r = run_rendered(sb, entry)
    check(r.returncode == 0,
          "%s keep matrix run failed: %s" % (name, r.stderr[-1000:]))
    views = [c for c in sb.calls()
             if c["tool"] == "samtools" and "sub=view" in c["extra"]
             and "mkD.sorted.bam" in " ".join(c["args"])]
    check(len(views) == 1, "%s expected one samtools view call: %r" % (name, views))
    return " ".join(views[0]["args"])


def test_keep_flag_branch_matrix_and_mutation():
    sb = R.Sandbox("audit-keep-matrix")
    try:
        for paired in (False, True):
            for keep_dups in ("false", "true"):
                for keep_multi_map in ("false", "true"):
                    joined = _keep_combo_flags(sb, paired, keep_dups, keep_multi_map)
                    check(("-F 0x0400" in joined) == (keep_dups == "false"),
                          "keep_dups=%s mapped incorrectly (paired=%s): %s"
                          % (keep_dups, paired, joined))
                    check(("-q 1" in joined) == (keep_multi_map == "false"),
                          "keep_multi_map=%s mapped incorrectly (paired=%s): %s"
                          % (keep_multi_map, paired, joined))

        # Mutation: swap the two condition variables; a mixed mapping must
        # now produce the opposite flags, proving the matrix is sensitive.
        main_path = sb.repo / "main.oxoflow"
        paired_path = sb.repo / "modules" / "paired.oxoflow"
        main_orig = main_path.read_text()
        paired_orig = paired_path.read_text()
        try:
            mutate_file(sb, "main.oxoflow", [
                ('[ "{config.keep_dups}" = "true" ] || FILTER_ARGS="$FILTER_ARGS -F 0x0400"\n'
                 '[ "{config.keep_multi_map}" = "true" ] || FILTER_ARGS="$FILTER_ARGS -q 1"',
                 '[ "{config.keep_multi_map}" = "true" ] || FILTER_ARGS="$FILTER_ARGS -F 0x0400"\n'
                 '[ "{config.keep_dups}" = "true" ] || FILTER_ARGS="$FILTER_ARGS -q 1"'),
            ])
            joined = _keep_combo_flags(sb, False, "true", "false")
            check("-F 0x0400" in joined and "-q 1" not in joined,
                  "SE swapped keep-flag mutation was not observable: %s" % joined)
        finally:
            main_path.write_text(main_orig)

        try:
            mutate_file(sb, "modules/paired.oxoflow", [
                ('[ "{config.keep_dups}" = "true" ] || FILTER_ARGS="$FILTER_ARGS -F 0x0400"\n'
                 '[ "{config.keep_multi_map}" = "true" ] || FILTER_ARGS="$FILTER_ARGS -q 1"',
                 '[ "{config.keep_multi_map}" = "true" ] || FILTER_ARGS="$FILTER_ARGS -F 0x0400"\n'
                 '[ "{config.keep_dups}" = "true" ] || FILTER_ARGS="$FILTER_ARGS -q 1"'),
            ])
            joined = _keep_combo_flags(sb, True, "true", "false")
            check("-F 0x0400" in joined and "-q 1" not in joined,
                  "PE swapped keep-flag mutation was not observable: %s" % joined)
        finally:
            paired_path.write_text(paired_orig)
    finally:
        sb.cleanup()


def _precreate_stale(paths):
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"STALE\n")


def _no_stale(paths):
    return all((not p.exists()) or b"STALE" not in p.read_bytes() for p in paths)


def test_sort_stats_stale_empty_and_mutations():
    sb = R.Sandbox("audit-sort-stats-guards")
    try:
        p, d = sb.dry_run_json()
        check(p.returncode == 0, "samtools_sort_stats dry-run failed")
        entry = R.plan_by_name(d)["samtools_sort_stats_cohort_S1"]
        outs = [sb.repo / o for o in entry["outputs_expanded"]]
        r = run_rendered(sb, entry)
        check(r.returncode == 0 and all(o.exists() and o.stat().st_size > 0 for o in outs),
              "baseline samtools_sort_stats rendered rule failed: %s" % r.stderr[-1000:])

        # Stale outputs are removed before a failing sort.
        _precreate_stale(outs)
        set_control(sb, "fail", "samtools_sort")
        r = run_rendered(sb, entry)
        clear_controls(sb)
        check(r.returncode != 0, "injected sort failure did not fail the rule")
        check(all(not o.exists() for o in outs),
              "samtools_sort_stats left stale outputs after sort failure: %r"
              % [str(o) for o in outs if o.exists()])

        # Empty-output injection for every non-empty output guard.
        for sub, index in (("sort", 0), ("index", 1), ("stats", 2),
                           ("flagstat", 3), ("idxstats", 4)):
            _precreate_stale(outs)
            set_control(sb, "empty", "samtools_" + sub)
            r = run_rendered(sb, entry)
            clear_controls(sb)
            check(r.returncode != 0,
                  "empty samtools %s output did not fail closed" % sub)
            check(_no_stale(outs),
                  "stale output survived empty %s injection: %r" % (sub, outs))
            check((not outs[index].exists()) or outs[index].stat().st_size == 0,
                  "empty %s injection left a non-empty output: %s"
                  % (sub, outs[index]))

        main_path = sb.repo / "main.oxoflow"
        original = main_path.read_text()
        try:
            mutate_file(sb, "main.oxoflow", [
                ("rm -f {output[0]} {output[1]} {output[2]} {output[3]} {output[4]}\n",
                 "# mutation: stale clearing removed\n"),
            ])
            p, d = sb.dry_run_json()
            check(p.returncode == 0, "mutated samtools_sort_stats dry-run failed")
            mut_entry = R.plan_by_name(d)["samtools_sort_stats_cohort_S1"]
            mut_outs = [sb.repo / o for o in mut_entry["outputs_expanded"]]
            _precreate_stale(mut_outs)
            set_control(sb, "fail", "samtools_sort")
            r = run_rendered(sb, mut_entry)
            clear_controls(sb)
            check(r.returncode != 0, "stale-clearing mutation run unexpectedly succeeded")
            check(all(o.exists() and o.read_bytes() == b"STALE\n" for o in mut_outs),
                  "mutation removing rm -f did not leave stale outputs: %r"
                  % [str(o) for o in mut_outs if not o.exists()])
        finally:
            main_path.write_text(original)

        try:
            guard = ('[ -s {output[2]} ] || { echo "samtools_sort_stats: empty stats for {sample}" >&2; exit 1; }\n')
            mutate_file(sb, "main.oxoflow", [
                (guard, "# mutation: stats non-empty guard removed\n"),
            ])
            p, d = sb.dry_run_json()
            check(p.returncode == 0, "mutated stats-guard dry-run failed")
            mut_entry = R.plan_by_name(d)["samtools_sort_stats_cohort_S1"]
            set_control(sb, "empty", "samtools_stats")
            r = run_rendered(sb, mut_entry)
            clear_controls(sb)
            stats_path = sb.repo / mut_entry["outputs_expanded"][2]
            check(r.returncode == 0,
                  "mutation removing stats guard did not accept empty stats (rc=%d)"
                  % r.returncode)
            check(stats_path.exists() and stats_path.stat().st_size == 0,
                  "mutation removing stats guard did not leave empty stats file")
        finally:
            main_path.write_text(original)
    finally:
        sb.cleanup()


def test_orphan_rule_stale_empty_and_mutations():
    sb = R.Sandbox("audit-orphan-guards")
    try:
        p, d = sb.dry_run_json("--arg", "paired=true")
        check(p.returncode == 0, "orphan-rule dry-run failed")
        entry = R.plan_by_name(d)["pe::pe_name_sort_remove_orphans_cohort_S1"]
        outs = [sb.repo / o for o in entry["outputs_expanded"]]
        r = run_rendered(sb, entry)
        check(r.returncode == 0 and all(o.exists() and o.stat().st_size > 0 for o in outs),
              "baseline pe_name_sort_remove_orphans rendered rule failed: %s"
              % r.stderr[-1000:])

        # Stale outputs are removed before a failing name sort.
        _precreate_stale(outs)
        set_control(sb, "fail", "samtools_sort")
        r = run_rendered(sb, entry)
        clear_controls(sb)
        check(r.returncode != 0, "injected sort failure did not fail the orphan rule")
        check(all(not o.exists() for o in outs),
              "pe_name_sort_remove_orphans left stale outputs after sort failure: %r"
              % [str(o) for o in outs if o.exists()])

        # Empty-output injection for each non-empty guard (use -T tokens to
        # empty the first vs second samtools sort independently).
        injections = (
            ("name_sorted", "samtools_sort", "name_sort", 0),
            ("orphan_removed", "python3_bampe_rm_orphan", "1", 0),
            ("coord_sorted", "samtools_sort", "coord_sort", 0),
            ("index", "samtools_index", "1", 1),
            ("stats", "samtools_stats", "1", 2),
            ("flagstat", "samtools_flagstat", "1", 3),
            ("idxstats", "samtools_idxstats", "1", 4),
        )
        for label, key, token, index in injections:
            _precreate_stale(outs)
            set_control(sb, "empty", key, token)
            r = run_rendered(sb, entry)
            clear_controls(sb)
            check(r.returncode != 0,
                  "empty %s output did not fail closed" % label)
            check(_no_stale(outs),
                  "stale output survived empty %s injection: %r" % (label, outs))
            check((not outs[index].exists()) or outs[index].stat().st_size == 0,
                  "empty %s injection left a non-empty output: %s"
                  % (label, outs[index]))

        paired_path = sb.repo / "modules" / "paired.oxoflow"
        original = paired_path.read_text()
        try:
            mutate_file(sb, "modules/paired.oxoflow", [
                ("rm -f {output[0]} {output[1]} {output[2]} {output[3]} {output[4]}\n",
                 "# mutation: stale clearing removed\n"),
            ])
            p, d = sb.dry_run_json("--arg", "paired=true")
            check(p.returncode == 0, "mutated orphan dry-run failed")
            mut_entry = R.plan_by_name(d)["pe::pe_name_sort_remove_orphans_cohort_S1"]
            mut_outs = [sb.repo / o for o in mut_entry["outputs_expanded"]]
            _precreate_stale(mut_outs)
            set_control(sb, "fail", "samtools_sort")
            r = run_rendered(sb, mut_entry)
            clear_controls(sb)
            check(r.returncode != 0, "orphan stale-clearing mutation unexpectedly succeeded")
            check(all(o.exists() and o.read_bytes() == b"STALE\n" for o in mut_outs),
                  "mutation removing rm -f in paired module did not leave stale outputs: %r"
                  % [str(o) for o in mut_outs if not o.exists()])
        finally:
            paired_path.write_text(original)

        try:
            guard = ('[ -s {output[2]} ] || { echo "pe_name_sort_remove_orphans: empty stats for {sample}" >&2; exit 1; }\n')
            mutate_file(sb, "modules/paired.oxoflow", [
                (guard, "# mutation: stats non-empty guard removed\n"),
            ])
            p, d = sb.dry_run_json("--arg", "paired=true")
            check(p.returncode == 0, "mutated orphan stats-guard dry-run failed")
            mut_entry = R.plan_by_name(d)["pe::pe_name_sort_remove_orphans_cohort_S1"]
            set_control(sb, "empty", "samtools_stats")
            r = run_rendered(sb, mut_entry)
            clear_controls(sb)
            stats_path = sb.repo / mut_entry["outputs_expanded"][2]
            check(r.returncode == 0,
                  "mutation removing orphan stats guard did not accept empty stats (rc=%d)"
                  % r.returncode)
            check(stats_path.exists() and stats_path.stat().st_size == 0,
                  "mutation removing orphan stats guard did not leave empty stats file")
        finally:
            paired_path.write_text(original)
    finally:
        sb.cleanup()


def test_absolute_out_dir_and_frip_scratch():
    """Absolute out_dir symlink rules (picard_mergesamfiles, mkarv) and the
    frip_score scratch-only flagstat contract, with old-logic mutations."""
    sb = R.Sandbox("abs-outdir")

    def run_cmd(cmd):
        return subprocess.run(["bash", "-c", cmd], cwd=sb.repo, env=sb.env(),
                                capture_output=True, text=True, timeout=60)

    try:
        abs_out = str(sb.repo / "abs_results")
        p, d = sb.dry_run_json("--arg", "out_dir=" + abs_out)
        check(p.returncode == 0, "absolute out_dir default dry-run failed")
        pic = next(e for e in d["plan"] if e["name"].startswith("picard_mergesamfiles")
                   and e["name"].endswith("S1"))
        cmd = pic["command"]
        check('case "' + abs_out + '/bwa/library/S1.Lb.sorted.bam" in' in cmd,
              "picard_mergesamfiles lost the absolute-safe case helper")
        check('ln -sf "$PWD/' + abs_out not in cmd,
              "picard_mergesamfiles still prefixes absolute out_dir with $PWD")
        src = Path(abs_out) / "bwa" / "library" / "S1.Lb.sorted.bam"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_text("BAM\n")
        r = run_rendered(sb, pic)
        check(r.returncode == 0, "picard rendered command failed for abs out_dir: %s" % r.stderr)
        link = Path(pic["outputs_expanded"][0])
        check(link.is_symlink(), "picard_mergesamfiles did not publish a symlink under abs out_dir")
        if link.is_symlink():
            target = os.readlink(str(link))
            check(os.path.isabs(target) and os.path.exists(target) and
                  Path(target).resolve() == src.resolve(),
                  "picard symlink target does not resolve to abs source: %r" % target)
        # mkarv branch (skip_ataqv=false): the plan reports missing peaks because
        # oxo-flow 0.38 input_groups discovery does not match absolute producer
        # outputs; the rendered mkarv shell itself must still be absolute-safe.
        p2 = sb.run_engine("dry-run", "main.oxoflow", "--json",
                           "--arg", "out_dir=" + abs_out,
                           "--arg", "skip_ataqv=false", expect=None)
        d2 = json.loads(p2.stdout)
        mk = next(e for e in d2["plan"] if e["name"].startswith("qce::mkarv"))
        mcmd = mk["command"]
        check('case "$j" in' in mcmd and 'JABS="$j"' in mcmd,
              "mkarv lost the absolute-safe case helper")
        check('ln -sf "$PWD/$j" jsons/' not in mcmd,
              "mkarv still prefixes absolute out_dir inputs with $PWD")
        for s in ("S1", "S2"):
            q = Path(abs_out) / "bwa" / "merged_library" / "ataqv" / "broad_peak" / (s + ".ataqv.json")
            q.parent.mkdir(parents=True, exist_ok=True)
            q.write_text('{"name": "%s"}\n' % s)
        r = run_cmd(mcmd)
        check(r.returncode == 0, "mkarv rendered command failed for abs out_dir: %s" % r.stderr)
        html = Path(abs_out) / "bwa" / "merged_library" / "ataqv" / "broad_peak" / "html" / "index.html"
        check(html.is_file() and html.stat().st_size > 0,
              "mkarv did not publish html/index.html under abs out_dir")
        mk_calls = [c for c in sb.calls() if c["tool"] == "mkarv"]
        check(mk_calls and sorted(mk_calls[-1]["extra"].split("jsons=", 1)[-1].split(",")) ==
              ["S1.ataqv.json", "S2.ataqv.json"],
              "mkarv did not receive both ataqv JSONs: %r" % mk_calls)
        for s in ("S1", "S2"):
            jlink = sb.repo / "jsons" / (s + ".ataqv.json")
            check(jlink.is_symlink() and os.path.isabs(os.readlink(str(jlink))),
                  "mkarv jsons link is not absolute: %s" % jlink)
        # mutation: restoring the old $PWD prefix breaks both rules
        old_pic = re.sub(
            r'case "[^"]+" in\n    /\*\) SRC="[^"]+" ;;\n    \*\)  SRC="[^"]+" ;;\nesac\n'
            r'ln -sf "\$SRC" "([^"]+)"',
            r'ln -sf "$PWD/' + abs_out + r'/bwa/library/S1.Lb.sorted.bam" \1',
            cmd)
        check(old_pic != cmd, "picard old-logic mutation did not match")
        link.unlink()
        r = run_cmd(old_pic)
        check(r.returncode != 0 and "dangling symlink" in (r.stdout + r.stderr),
              "old picard $PWD prefix unexpectedly succeeded with abs out_dir")
        old_mk = re.sub(
            r'    case "\$j" in\n        /\*\) JABS="\$j" ;;\n        \*\)  JABS="\$PWD/\$j" ;;\n    esac\n'
            r'    ln -sf "\$JABS" jsons/',
            '    ln -sf "$PWD/$j" jsons/', mcmd)
        check(old_mk != mcmd, "mkarv old-logic mutation did not match")
        for j in (sb.repo / "jsons").glob("*.ataqv.json"):
            j.unlink()
        r = run_cmd(old_mk)
        check(r.returncode != 0, "old mkarv $PWD prefix unexpectedly succeeded with abs out_dir")
    finally:
        sb.cleanup()

    # frip_score: scratch-only flagstat + numeric output, old-logic mutation
    sb = R.Sandbox("frip-sidecar")
    try:
        p, d = sb.dry_run_json("--rerun")
        check(p.returncode == 0, "frip dry-run failed")
        entry = next(e for e in d["plan"]
                     if e["name"].startswith("frip_score") and e["name"].endswith("S1"))
        r = run_rendered(sb, entry)
        check(r.returncode == 0, "frip rendered command failed: %s" % r.stderr)
        out = sb.repo / entry["outputs_expanded"][0]
        fields = out.read_text().split()
        check(len(fields) == 2 and fields[0] == "S1" and
              abs(float(fields[1]) - 0.01) < 1e-9,
              "FRiP numeric value wrong: %r" % (out.read_text(),))
        input_bam = sb.repo / entry["inputs_expanded"][0]
        sidecar = Path(str(input_bam) + ".flagstat")
        check(not sidecar.exists(), "frip_score created undeclared flagstat beside BAM")
        mutate_file(sb, "main.oxoflow", [
            ('samtools flagstat {input[0]} > "$SCRATCH/flagstat.txt"\n',
             'samtools flagstat {input[0]} > {input[0]}.flagstat\n'),
            ("MAPPED=$(grep 'mapped (' \"$SCRATCH/flagstat.txt\"",
             "MAPPED=$(grep 'mapped (' {input[0]}.flagstat")])
        p2, d2 = sb.dry_run_json("--rerun")
        check(p2.returncode == 0, "mutated frip dry-run failed")
        old_entry = next(e for e in d2["plan"]
                         if e["name"].startswith("frip_score") and e["name"].endswith("S1"))
        r = run_rendered(sb, old_entry)
        check(r.returncode == 0, "old frip shell failed: %s" % r.stderr)
        check(sidecar.exists() and sidecar.stat().st_size > 0,
              "mutation restoring beside-BAM flagstat did not recreate the sidecar")
    finally:
        sb.cleanup()


def main():
    R.failures.clear()
    for fn in (test_reference_readonly_and_old_mutation,
               test_macs2_filter_sort_old_mutations,
               test_chromap_declared_index_and_old_mutation,
               test_path_collision_guard_b1_b2,
               test_path_guard_old_mutations,
               test_chromap_index_reuse_rebuild_and_mutation,
               test_chromap_equality_shell_guards,
               test_keep_flag_branch_matrix_and_mutation,
               test_sort_stats_stale_empty_and_mutations,
               test_orphan_rule_stale_empty_and_mutations,
               test_absolute_out_dir_and_frip_scratch):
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
