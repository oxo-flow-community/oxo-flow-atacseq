#!/usr/bin/env python3
"""Executed branch tests for oxo-flow-atacseq using the real engine + stubs.

Each test copies the repository into a temp sandbox, puts deterministic
boundary stubs on PATH (via a fake `conda` wrapper so the real rule shells and
DAG run with --skip-env-setup), executes oxo-flow, and asserts declared
outputs, selected inputs, numeric values, failure injection, reruns, and
stale-artifact handling.  Static/offline checks live in check_contract.py and
test/run.sh; this file is the executed evidence layer.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OXO = os.environ.get("OXO", "oxo-flow")
TOOLS = [
    "fastqc", "trim_galore", "bwa", "samtools", "picard", "bamtools", "macs2",
    "annotatePeaks.pl", "intersectBed", "bedtools", "sortBed", "complementBed", "mergeBed",
    "bedGraphToBigWig", "computeMatrix", "plotProfile", "plotHeatmap",
    "plotFingerprint", "multiqc", "preseq", "ataqv", "mkarv", "gffread",
    "featureCounts", "Rscript", "python3", "python", "STAR", "bowtie2", "chromap",
    "unique-kmers.py",
]

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)
        print("FAIL: %s" % msg)


class Sandbox:
    def __init__(self, name):
        self.name = name
        self.dir = Path(tempfile.mkdtemp(prefix="atacseq-%s-" % name))
        shutil.copytree(
            ROOT, self.dir / "repo",
            ignore=shutil.ignore_patterns(
                ".git", ".oxo-flow", "results", "logs", "__pycache__",
                ".khmer-test-tmp.oxoflow", ".*-tmp.oxoflow"),
        )
        self.repo = self.dir / "repo"
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        shutil.copy(ROOT / "test" / "stub_tools.py", self.bin / "_stub_tools.py")
        py = sys.executable
        for tool in TOOLS:
            wrapper = self.bin / tool
            wrapper.write_text(
                '#!/bin/sh\nexec "%s" "%s" "%s" "$@"\n'
                % (py, self.bin / "_stub_tools.py", tool))
            wrapper.chmod(0o755)
        (self.dir / "control").mkdir()
        (self.bin / "conda").write_text(
            '#!/usr/bin/env bash\n'
            'if [ "${1:-}" = "--version" ]; then echo "conda 4.12.0"; exit 0; fi\n'
            'if [ "${1:-}" = "env" ] && [ "${2:-}" = "list" ]; then exit 0; fi\n'
            'if [ "${1:-}" = "run" ]; then\n'
            '  shift\n'
            '  while [ $# -gt 0 ] && [ "$1" != "bash" ]; do shift; done\n'
            '  [ "${1:-}" = "bash" ] && shift\n'
            '  [ "${1:-}" = "-c" ] && shift\n'
            '  cmd="$1"\n'
            '  export CONDA_PREFIX="%s/.fake-conda-env"\n'
            '  mkdir -p "$CONDA_PREFIX/bin"\n'
            '  exec bash -c "$cmd"\n'
            'fi\n'
            'echo "fake conda: unsupported $*" >&2; exit 2\n'
            % self.dir)
        (self.bin / "conda").chmod(0o755)

    def env(self):
        e = dict(os.environ)
        e["PATH"] = "%s:%s" % (self.bin, e.get("PATH", ""))
        e["OXO_FLOW_STRICT_PLACEHOLDERS"] = "1"
        return e

    def run_engine(self, *args, expect=0, timeout=180):
        cmd = [OXO] + list(args)
        p = subprocess.run(cmd, cwd=self.repo, env=self.env(),
                           capture_output=True, text=True, timeout=timeout)
        if expect is not None and p.returncode != expect:
            print("COMMAND FAILED (%s): %s" % (p.returncode, " ".join(cmd)))
            print("--- stderr tail ---")
            print(p.stderr[-4000:])
            print("--- stdout tail ---")
            print(p.stdout[-2000:])
            failures.append("%s: expected exit %s, got %s" % (
                self.name, expect, p.returncode))
        return p

    def run(self, *extra, expect=0, timeout=180):
        return self.run_engine("run", "main.oxoflow", "-j", "4",
                               "--skip-env-setup", *extra,
                               expect=expect, timeout=timeout)

    def dry_run_json(self, *extra, workflow="main.oxoflow"):
        p = self.run_engine("dry-run", workflow, "--json", *extra,
                            expect=0, timeout=120)
        try:
            return p, json.loads(p.stdout)
        except Exception:
            failures.append("%s: dry-run JSON parse failed: %r" % (
                self.name, p.stdout[:500]))
            return p, {}

    def calls(self):
        path = self.dir / ".stub-calls.log"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines() if line]

    def clear_calls(self):
        path = self.dir / ".stub-calls.log"
        if path.exists():
            path.unlink()

    def inject_failure(self, key, token="1"):
        (self.dir / "control" / ("fail-" + key)).write_text(token + "\n")

    def clear_failures(self):
        for f in (self.dir / "control").glob("fail-*"):
            f.unlink()

    def out(self, *parts):
        return self.repo.joinpath("results", *parts)

    def cleanup(self):
        if os.environ.get("KEEP_SANDBOX"):
            print("kept sandbox: %s" % self.dir)
        else:
            shutil.rmtree(self.dir, ignore_errors=True)


def plan_by_name(plan):
    return {p["name"]: p for p in plan.get("plan", [])}


def workflow_copy(sb, filename, replacements):
    text = (sb.repo / "main.oxoflow").read_text()
    for old, new in replacements:
        check(old in text, "workflow sed target missing: %r" % old)
        text = text.replace(old, new)
    path = sb.repo / filename
    path.write_text(text)
    return filename


def has_tool(calls, tool, needle=None):
    if needle is None:
        return any(c["tool"] == tool for c in calls)
    return any(c["tool"] == tool and (needle in c["extra"] or needle in " ".join(c["args"]))
               for c in calls)


def plan_input_errors(plan, workdir=None):
    """Return run rules whose expanded inputs include a skipped producer output
    that no live rule produces and that is not a pre-built source file on disk
    (excluding optional='any' alternative rules)."""
    optional_rules = {"bwa_mem", "bwa_mem_pe", "bowtie2_align", "chromap_align",
                      "star_align"}
    entries = plan.get("plan", [])
    live = set()
    skipped = set()
    for p in entries:
        for o in p.get("outputs_expanded", []):
            if p.get("status") == "run":
                live.add(o)
            else:
                skipped.add(o)
    dead = {s for s in (skipped - live)
            if not (workdir is not None and (Path(workdir) / s).both_exist()
                    if hasattr(Path(workdir) / s, "both_exist") else
                    (workdir is not None and (Path(workdir) / s).exists()))}
    errs = []
    for p in entries:
        if p.get("status") != "run":
            continue
        base = p["name"].split("_cohort_")[0]
        base = base.split("::")[-1]
        if base in optional_rules:
            continue
        for inp in p.get("inputs_expanded", []):
            if inp in dead:
                errs.append("%s reads skipped-producer output %s" % (p["name"], inp))
    return errs


def test_default_se():
    sb = Sandbox("default-se")
    try:
        p = sb.run("--rerun")
        check(p.returncode == 0, "default SE run should succeed")
        expected = [
            sb.out("fastqc", "S1_fastqc.html"),
            sb.out("fastqc", "zips", "S1_fastqc.zip"),
            sb.out("trimgalore", "S1_trimmed.fq.gz"),
            sb.out("bwa", "library", "S1.Lb.bam"),
            sb.out("bwa", "library", "S1.Lb.sorted.bam"),
            sb.out("bwa", "merged_library", "S1.mLb.mkD.sorted.bam"),
            sb.out("bwa", "merged_library", "S1.mLb.clN.sorted.bam"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak", "S1.mLb.clN_peaks.broadPeak"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak", "S1.mLb.clN_peaks.annotatePeaks.txt"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak", "qc", "S1.FRiP.txt"),
            sb.out("bwa", "merged_library", "bigwig", "S1.mLb.clN.bigWig"),
            sb.out("bwa", "merged_library", "deeptools", "plotprofile",
                   "S1.mLb.clN.reference_point.plotProfile.tab"),
            sb.out("bwa", "merged_library", "deeptools", "plotfingerprint",
                   "S1.mLb.clN.plotFingerprint.raw.txt"),
            sb.out("multiqc", "multiqc_report.html"),
        ]
        for f in expected:
            check(f.exists() and f.stat().st_size > 0, "default SE missing output: %s" % f)
        calls = sb.calls()
        bwa_mem = [c for c in calls if c["tool"] == "bwa" and "sub=mem" in c["extra"]]
        check(len(bwa_mem) == 2, "expected 2 bwa mem calls, got %d" % len(bwa_mem))
        for c in bwa_mem:
            check("results/trimgalore/S1_trimmed.fq.gz" in c["extra"] or
                  "results/trimgalore/S2_trimmed.fq.gz" in c["extra"],
                  "default bwa_mem should read trimmed FASTQ: %s" % c["extra"])
            rg = c["extra"].split(" rg=", 1)[-1]
            check("ID:S" in rg and "SM:S" in rg and "$SM" not in rg,
                  "default bwa_mem read group not expanded: %r" % rg)
        ann = [c for c in calls if c["tool"] == "annotatePeaks.pl"]
        check(len(ann) == 2 and all("test/fixtures/genome/genes.gtf" in c["extra"] for c in ann),
              "default HOMER should read config.gtf: %r" % ann)
        views = [c for c in calls if c["tool"] == "samtools" and "sub=view" in c["extra"]
                 and "mLb.mkD.sorted.bam" in c["extra"]]
        check(len(views) == 2 and all(
            "-F 0x0400" in " ".join(c["args"]) and "-q 1" in " ".join(c["args"])
            for c in views),
            "default SE bamtools_filter must exclude dups/multi-mappers: %r" % views)
        macs = [c for c in calls if c["tool"] == "macs2"]
        check(len(macs) == 2 and all("format=BAM" in c["extra"] for c in macs),
              "default SE MACS2 must use --format BAM: %r" % macs)
        for c in [x for x in calls if x["tool"] == "samtools" and "sub=sort" in x["extra"]]:
            args = c["args"]
            check("-T" in args and args[args.index("-T") + 1].startswith("/"),
                  "SE samtools sort -T must be a per-rule scratch path: %r" % args)
        # FRiP numeric: stub intersectBed 1 in-peak read / 100 mapped = 0.01
        frip = sb.out("bwa", "merged_library", "macs2", "broad_peak", "qc", "S1.FRiP.txt")
        fields = frip.read_text().split()
        check(len(fields) == 2 and fields[0] == "S1" and
              abs(float(fields[1]) - 0.01) < 1e-9,
              "FRiP value wrong (expected S1 0.01): %r" % (frip.read_text(),))
        for bam in ("S1.mLb.clN.sorted.bam", "S2.mLb.clN.sorted.bam"):
            side = sb.out("bwa", "merged_library", bam + ".flagstat")
            check(not side.exists(),
                  "frip_score left undeclared flagstat beside input BAM: %s" % side)
        # numeric: flagstat 100 mapped -> scale factor 1000000/100 = 10000
        scale = sb.out("bwa", "merged_library", "bigwig", "scale", "S1.mLb.clN.scale_factor.txt")
        check(scale.exists() and scale.read_text().strip() == "10000",
              "scale factor should be 10000, got %r" % (scale.read_text() if scale.exists() else None))
        mqc_path = sb.out("multiqc", "multiqc_data", "scanned_files.txt")
        mqc = mqc_path.read_text() if mqc_path.exists() else ""
        check("S1.mLb.clN_peaks.broadPeak" in mqc, "MultiQC scan should include peaks")
    finally:
        sb.cleanup()


def test_skip_flags_executed():
    cases = [
        ("fastqc_off", ["skip_fastqc=true"], ["fastqc"], None),
        ("skipqc_off", ["skip_qc=true"], ["fastqc"], None),
        ("trimming_off", ["skip_trimming=true"], ["trim_galore"], "bwa_raw"),
        ("plotprofile_off", ["skip_plot_profile=true"],
         ["computeMatrix", "plotProfile", "plotHeatmap"], None),
        ("plotfingerprint_off", ["skip_plot_fingerprint=true"], ["plotFingerprint"], None),
        ("multiqc_off", ["skip_multiqc=true"], ["multiqc"], None),
        ("annotation_off", ["skip_peak_annotation=true"], ["annotatePeaks.pl"], None),
        ("core_all_off", [
            "skip_fastqc=true", "skip_trimming=true", "skip_plot_profile=true",
            "skip_plot_fingerprint=true", "skip_peak_annotation=true",
        ], ["fastqc", "trim_galore", "computeMatrix", "plotProfile", "plotHeatmap",
            "plotFingerprint", "annotatePeaks.pl"], "bwa_raw"),
    ]
    for label, args, absent_tools, extra in cases:
        sb = Sandbox("skip-" + label)
        try:
            argv = ["--rerun"] + [x for a in args for x in ("--arg", a)]
            p = sb.run(*argv)
            check(p.returncode == 0, "%s run failed" % label)
            check("unreachable" not in p.stderr and "zero concrete inputs" not in p.stderr,
                  "%s plan pruned rules: %s" % (label, p.stderr[-500:]))
            calls = sb.calls()
            for tool in absent_tools:
                check(not has_tool(calls, tool), "%s: %s should not run" % (label, tool))
            if extra == "bwa_raw":
                bwa_calls = [c for c in calls if c["tool"] == "bwa" and "sub=mem" in c["extra"]]
                check(len(bwa_calls) == 2, "%s: expected 2 bwa mem calls" % label)
                for c in bwa_calls:
                    check("test/fixtures/raw/S" in c["extra"] and "_trimmed" not in c["extra"],
                          "%s: bwa_mem must read raw FASTQ: %s" % (label, c["extra"]))
                check(not sb.out("trimgalore", "S1_trimmed.fq.gz").exists(),
                      "%s: trimmed output must not exist" % label)
            if "skip_multiqc=true" in args:
                check(not sb.out("multiqc", "multiqc_report.html").exists(),
                      "%s: multiqc report should be absent" % label)
            else:
                check(sb.out("multiqc", "multiqc_report.html").exists(),
                      "%s: multiqc report should exist" % label)
            if "skip_fastqc=true" in args or "skip_qc=true" in args:
                check(not sb.out("fastqc", "S1_fastqc.html").exists(),
                      "%s: fastqc output should be absent" % label)
            if "skip_peak_annotation=true" in args:
                check(not sb.out("bwa", "merged_library", "macs2", "broad_peak",
                                 "S1.mLb.clN_peaks.annotatePeaks.txt").exists(),
                      "%s: annotation output should be absent" % label)
        finally:
            sb.cleanup()


def test_skip_matrix_dry_run():
    flags = ["skip_fastqc", "skip_trimming", "skip_plot_profile",
             "skip_plot_fingerprint", "skip_peak_annotation", "skip_multiqc"]
    sb = Sandbox("skip-matrix")
    try:
        for paired in (False, True):
            for mask in range(1 << len(flags)):
                vals = {flags[i]: bool(mask & (1 << i)) for i in range(len(flags))}
                args = ["paired=true"] if paired else []
                args += ["%s=%s" % (k, "true" if v else "false") for k, v in vals.items()]
                p, d = sb.dry_run_json(*[x for a in args for x in ("--arg", a)])
                label = ("paired " if paired else "se ") + ",".join(
                    k for k, v in vals.items() if v) or "default"
                if not d:
                    failures.append("skip-matrix %s: no plan JSON" % label)
                    continue
                plan = plan_by_name(d)
                mqc = plan.get("pe::multiqc_pe" if paired else "multiqc", {})
                check(mqc.get("status") == ("skip" if vals["skip_multiqc"] else "run"),
                      "skip-matrix %s: multiqc status %r" % (label, mqc.get("status")))
                bwa_name = "pe::bwa_mem_pe_cohort_S1" if paired else "bwa_mem_cohort_S1"
                check(plan.get(bwa_name, {}).get("status") == "run",
                      "skip-matrix %s: %s not run" % (label, bwa_name))
                trim_name = "pe::trimgalore_pe_cohort_S1" if paired else "trimgalore_cohort_S1"
                check(plan.get(trim_name, {}).get("status") ==
                      ("skip" if vals["skip_trimming"] else "run"),
                      "skip-matrix %s: %s status wrong" % (label, trim_name))
                check(not plan_input_errors(d, sb.repo),
                      "skip-matrix %s: dead inputs: %r" % (label, plan_input_errors(d, sb.repo)))
                if "unreachable" in p.stderr:
                    check(False, "skip-matrix %s: unreachable rule pruned" % label)
    finally:
        sb.cleanup()


def test_paired_defaults():
    sb = Sandbox("paired-defaults")
    try:
        p, d = sb.dry_run_json("--arg", "paired=true")
        plan = plan_by_name(d)
        mqc = plan.get("pe::multiqc_pe", {})
        check(mqc.get("status") == "run", "paired default multiqc_pe should run")
        for bad in ("preseq", "CollectMultipleMetrics", "ataqv", "deseq2", "pca.vals",
                    "macs2_peak.mLb.clN.summary.txt", "macs2_annotatePeaks"):
            check(not any(bad in x for x in mqc.get("inputs_expanded", [])),
                  "paired default multiqc_pe must not depend on disabled %s" % bad)
        check(not plan_input_errors(d, sb.repo), "paired default plan dead inputs: %r" % plan_input_errors(d, sb.repo))
        p = sb.run("--arg", "paired=true", "--rerun")
        check(p.returncode == 0, "paired default run should succeed")
        calls = sb.calls()
        expected = [
            sb.out("fastqc", "S1_1_fastqc.html"),
            sb.out("trimgalore", "S1_1_val_1.fq.gz"),
            sb.out("bwa", "library", "S1.Lb.bam"),
            sb.out("bwa", "merged_library", "S1.mLb.flT.sorted.bam"),
            sb.out("bwa", "merged_library", "S1.mLb.clN.sorted.bam"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak", "S1.mLb.clN_peaks.broadPeak"),
            sb.out("bwa", "merged_library", "bigwig", "S1.mLb.clN.bigWig"),
            sb.out("bwa", "merged_library", "deeptools", "plotfingerprint",
                   "S1.mLb.clN.plotFingerprint.raw.txt"),
            sb.out("multiqc", "multiqc_report.html"),
        ]
        for f in expected:
            check(f.exists() and f.stat().st_size > 0, "paired default missing %s" % f)
        bpe_default = [c for c in calls if c["tool"] == "bwa" and "sub=mem" in c["extra"]]
        check(len(bpe_default) == 2 and all(
            "SM:S" in c["extra"].split(" rg=", 1)[-1] and
            "$SM" not in c["extra"] for c in bpe_default),
            "paired default BWA read groups not expanded: %r" % bpe_default)
        gc = [c for c in calls if c["tool"] == "bedtools" and "sub=genomecov" in c["extra"]]
        check(len(gc) == 2 and all("pc=True" in c["extra"] for c in gc),
              "paired genomecov must use -pc: %r" % gc)
        fp = [c for c in calls if c["tool"] == "plotFingerprint"]
        check(len(fp) == 2 and all("extendReads=None" in c["extra"] for c in fp),
              "paired plotFingerprint must omit --extendReads: %r" % fp)
        check(not has_tool(calls, "preseq"), "paired defaults must not run preseq")
        check(not has_tool(calls, "ataqv"), "paired defaults must not run ataqv")
        pic = [c for c in calls if c["tool"] == "picard"]
        check(not any("CollectMultipleMetrics" in c["extra"] for c in pic),
              "paired default must not run SE-only Picard metrics")
        views = [c for c in calls if c["tool"] == "samtools" and "sub=view" in c["extra"]
                 and "mLb.mkD.sorted.bam" in c["extra"]]
        check(len(views) == 2 and all(
            "-F 0x0400" in " ".join(c["args"]) and "-q 1" in " ".join(c["args"])
            for c in views),
            "default PE bamtools_filter must exclude dups/multi-mappers: %r" % views)
        macs = [c for c in calls if c["tool"] == "macs2"]
        check(len(macs) == 2 and all("format=BAMPE" in c["extra"] for c in macs),
              "paired MACS2 must use --format BAMPE: %r" % macs)
        for c in [x for x in calls if x["tool"] == "samtools" and "sub=sort" in x["extra"]]:
            args = c["args"]
            check("-T" in args and args[args.index("-T") + 1].startswith("/"),
                  "PE samtools sort -T must be a per-rule scratch path: %r" % args)
        for name in ("S1.mLb.flT.name_sorted.bam", "S1.mLb.clN.orphan_removed.bam",
                     "S2.mLb.flT.name_sorted.bam", "S2.mLb.clN.orphan_removed.bam"):
            check(not (sb.repo / name).exists(),
                  "PE orphan-removal intermediate leaked into shared workdir: %s" % name)
        # paired flags false for SE-only gates still keep them off and multiqc_pe runs;
        # also exercise keep_dups/keep_multi_map=true through the paired filter.
        sb.clear_calls()
        p2 = sb.run("--arg", "paired=true", "--arg", "skip_picard_metrics=false",
                    "--arg", "skip_ataqv=false", "--arg", "keep_dups=true",
                    "--arg", "keep_multi_map=true", "--rerun")
        check(p2.returncode == 0, "paired with SE-only gates off should still succeed")
        calls2 = sb.calls()
        check(not has_tool(calls2, "CollectMultipleMetrics") if False else
              not any(c["tool"] == "picard" and "CollectMultipleMetrics" in c["extra"] for c in calls2),
              "paired must never run Picard metrics")
        check(not has_tool(calls2, "ataqv"), "paired must never run ataqv")
        views2 = [c for c in calls2 if c["tool"] == "samtools" and "sub=view" in c["extra"]
                  and "mLb.mkD.sorted.bam" in c["extra"]]
        check(len(views2) == 2 and all(
            "-F 0x0400" not in " ".join(c["args"]) and "-q 1" not in " ".join(c["args"])
            for c in views2),
            "keep_dups/keep_multi_map=true must omit PE exclusion flags: %r" % views2)
    finally:
        sb.cleanup()


def test_extras_se():
    sb = Sandbox("extras-se")
    try:
        args = [
            "skip_preseq=false", "skip_picard_metrics=false", "skip_ataqv=false",
            "skip_igv=false", "skip_consensus_peaks=false", "skip_peak_qc=false",
            "skip_deseq2_qc=false", "multiqc_custom_peaks=true",
            "keep_dups=true", "keep_multi_map=true",
        ]
        p = sb.run(*[x for a in args for x in ("--arg", a)], "--rerun")
        check(p.returncode == 0, "SE all-extras run should succeed")
        check("unreachable" not in p.stderr, "SE extras plan pruned rules")
        expected = [
            sb.out("bwa", "merged_library", "preseq", "S1.mLb.mkD.lc_extrap.txt"),
            sb.out("bwa", "merged_library", "picard_metrics",
                   "S1.mLb.clN.CollectMultipleMetrics.alignment_summary_metrics"),
            sb.out("bwa", "merged_library", "picard_metrics", "pdf",
                   "S1.mLb.clN.CollectMultipleMetrics.quality_distribution.pdf"),
            sb.out("genome", "genome.fa.autosomes.txt"),
            sb.out("bwa", "merged_library", "ataqv", "broad_peak", "S1.ataqv.json"),
            sb.out("bwa", "merged_library", "ataqv", "broad_peak", "html", "index.html"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak", "consensus",
                   "consensus_peaks.mLb.clN.bed"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak", "consensus",
                   "consensus_peaks.mLb.clN.boolean.txt"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak", "consensus",
                   "consensus_peaks.mLb.clN_peaks.annotatePeaks.txt"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak", "consensus",
                   "consensus_peaks.mLb.clN.featureCounts.txt"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak", "consensus",
                   "consensus_peaks.mLb.clN.featureCounts.txt.summary"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak", "consensus", "deseq2",
                   "consensus_peaks.mLb.clN.pca.vals_mqc.tsv"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak", "qc",
                   "macs2_peak.mLb.clN.summary.txt"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak", "qc",
                   "macs2_annotatePeaks.mLb.clN.summary_mqc.tsv"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak", "qc",
                   "S1.mLb.clN_peaks.count_mqc.tsv"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak", "qc",
                   "S1.mLb.clN_peaks.FRiP_mqc.tsv"),
            sb.out("igv", "broad_peak", "igv_session.xml"),
            sb.out("multiqc", "multiqc_report.html"),
        ]
        for f in expected:
            check(f.exists() and f.stat().st_size > 0, "SE extras missing output: %s" % f)
        calls = sb.calls()
        views = [c for c in calls if c["tool"] == "samtools" and "sub=view" in c["extra"]
                 and "mLb.mkD.sorted.bam" in c["extra"]]
        check(len(views) == 2 and all(
            "-F 0x0400" not in " ".join(c["args"]) and "-q 1" not in " ".join(c["args"])
            for c in views),
            "keep_dups/keep_multi_map=true must omit SE exclusion flags: %r" % views)
        check(has_tool(calls, "preseq"), "preseq branch not executed")
        check(any(c["tool"] == "picard" and "CollectMultipleMetrics" in c["extra"]
                  for c in calls), "Picard CollectMultipleMetrics branch not executed")
        check(has_tool(calls, "ataqv") and has_tool(calls, "mkarv"),
              "ataqv/mkarv branch not executed")
        for script in ("plot_macs2_qc.r", "plot_homer_annotatepeaks.r", "deseq2_qc.r",
                       "plot_peak_intersect.r"):
            check(any(c["tool"] == "Rscript" and script in c["extra"] for c in calls),
                  "Rscript branch not executed: %s" % script)
        fc = [c for c in calls if c["tool"] == "featureCounts"]
        check(len(fc) == 1, "expected one featureCounts call, got %d" % len(fc))
        if fc:
            check(fc[0]["extra"].endswith("bams=S1.mLb.clN.sorted.bam,S2.mLb.clN.sorted.bam"),
                  "featureCounts sample membership wrong: %s" % fc[0]["extra"])
        table = sb.out("bwa", "merged_library", "macs2", "broad_peak", "consensus",
                       "consensus_peaks.mLb.clN.featureCounts.txt").read_text()
        header = table.splitlines()[0].split("\t")
        check(header[6:] == ["S1.mLb.clN.sorted.bam", "S2.mLb.clN.sorted.bam"],
              "featureCounts count columns wrong: %r" % header)
        boolean = sb.out("bwa", "merged_library", "macs2", "broad_peak", "consensus",
                         "consensus_peaks.mLb.clN.boolean.txt").read_text().splitlines()[0]
        check("S1.mLb.clN.bool" in boolean and "S2.mLb.clN.bool" in boolean,
              "consensus boolean matrix missing sample columns: %s" % boolean)
        bed_list = sb.out("igv", "broad_peak", "mLb_bed.igv.txt").read_text().strip()
        check(bed_list ==
              "bwa/merged_library/macs2/broad_peak/consensus/consensus_peaks.mLb.clN.bed\t0,0,0",
              "IGV consensus bed line wrong: %r" % bed_list)
        mqc = sb.out("multiqc", "multiqc_data", "scanned_files.txt").read_text()
        for needle in ("consensus_peaks.mLb.clN.bed", "pca.vals_mqc.tsv",
                       "ataqv.json", "lc_extrap.txt", "CollectMultipleMetrics"):
            check(needle in mqc, "MultiQC scan missing %s" % needle)
    finally:
        sb.cleanup()


def test_igv():
    sb = Sandbox("igv-default")
    try:
        p, d = sb.dry_run_json("--arg", "skip_igv=false")
        plan = plan_by_name(d)
        igv_inputs = plan.get("qce::igv", {}).get("inputs_expanded", [])
        check(len(igv_inputs) == 4 and not any("consensus" in x for x in igv_inputs),
              "IGV default inputs must be per-sample bigWigs/peaks only: %r" % igv_inputs)
        stale = sb.out("bwa", "merged_library", "macs2", "broad_peak", "consensus",
                       "consensus_peaks.mLb.clN.bed")
        stale.parent.mkdir(parents=True, exist_ok=True)
        stale.write_text("STALE_CONSENSUS\n")
        p = sb.run("--arg", "skip_igv=false", "--rerun")
        check(p.returncode == 0, "IGV with defaults (consensus skipped) should succeed")
        check(sb.out("igv", "broad_peak", "igv_session.xml").exists(),
              "IGV session missing")
        bed = sb.out("igv", "broad_peak", "mLb_bed.igv.txt").read_text().strip()
        check(bed == "", "stale consensus BED leaked into IGV when consensus skipped: %r" % bed)
        files = sb.out("igv", "broad_peak", "igv_files.txt").read_text()
        check("S1.mLb.clN.bigWig" in files and "S2.mLb.clN_peaks.broadPeak" in files,
              "IGV per-sample tracks missing")
        check("consensus" not in files, "IGV files mention consensus when branch off")
    finally:
        sb.cleanup()
    sb = Sandbox("igv-consensus")
    try:
        p = sb.run("--arg", "skip_igv=false", "--arg", "skip_consensus_peaks=false",
                   "--rerun")
        check(p.returncode == 0, "IGV with consensus enabled should succeed")
        bed = sb.out("igv", "broad_peak", "mLb_bed.igv.txt").read_text().strip()
        check(bed ==
              "bwa/merged_library/macs2/broad_peak/consensus/consensus_peaks.mLb.clN.bed\t0,0,0",
              "IGV consensus bed line wrong: %r" % bed)
        session = sb.out("igv", "broad_peak", "igv_session.xml").read_text()
        check("consensus_peaks.mLb.clN.bed" in session,
              "IGV session XML should reference consensus BED")
        sb.clear_calls()
        sb.inject_failure("mergeBed")
        p2 = sb.run("--arg", "skip_igv=false", "--arg", "skip_consensus_peaks=false",
                    "--rerun", expect=None)
        check(p2.returncode != 0, "consensus failure must fail the run")
        calls2 = sb.calls()
        check(not any(c["tool"] == "python3" and "igv_files_to_session.py" in " ".join(c["args"])
                      for c in calls2),
              "IGV must not run after consensus failure (depends_on edge)")
    finally:
        sb.cleanup()


def test_merged_replicates():
    reps = ["S1_REP1", "S1_REP2", "S2_REP1", "S2_REP2"]
    expected_peaks = sorted(
        "results/bwa/merged_library/macs2/broad_peak/%s.mLb.clN_peaks.broadPeak" % s
        for s in reps)
    expected_bams = sorted(
        "results/bwa/merged_library/%s.mLb.clN.sorted.bam" % s for s in reps)
    sb = Sandbox("merged")
    try:
        # stale outputs from a retired sample must not enter the declared
        # consensus/featureCounts member sets even when present on disk
        stale_peak = sb.out("bwa", "merged_library", "macs2", "broad_peak",
                            "S9.mLb.clN_peaks.broadPeak")
        stale_peak.parent.mkdir(parents=True, exist_ok=True)
        stale_peak.write_text("chr1\t0\t10\tS9.mLb.clN_peak_1\t1\t.\t1\t1\t1\t5\n")
        stale_bam = sb.out("bwa", "merged_library", "S9.mLb.clN.sorted.bam")
        stale_bam.parent.mkdir(parents=True, exist_ok=True)
        stale_bam.write_text("STALE\n")
        common = ["--samples", "@test/fixtures/samples_replicates.csv",
                  "--arg", "merged_samples=S1,S2"]
        p, d = sb.dry_run_json(*common, "--arg", "skip_consensus_peaks=false")
        plan = plan_by_name(d)
        cons_inputs = plan.get("cons::macs2_consensus", {}).get("inputs_expanded", [])
        check(sorted(cons_inputs) == expected_peaks,
              "consensus inputs must be config.samples_list replicates only: %r" % cons_inputs)
        fc_inputs = plan.get("cons::subread_featurecounts", {}).get("inputs_expanded", [])
        fc_bams = sorted(x for x in fc_inputs if x.endswith(".mLb.clN.sorted.bam"))
        check(fc_bams == expected_bams,
              "featureCounts inputs must be config.samples_list BAMs only: %r" % fc_bams)
        check(not plan_input_errors(d, sb.repo),
              "merged plan dead inputs: %r" % plan_input_errors(d, sb.repo))
        p = sb.run(*common, "--arg", "skip_consensus_peaks=false",
                   "--arg", "skip_deseq2_qc=false", "--arg", "skip_igv=false",
                   "--arg", "skip_peak_qc=false", "--arg", "skip_ataqv=false",
                   "--rerun")
        check(p.returncode == 0, "merged-replicate run should succeed")
        for sample in ("S1", "S2"):
            for f in (
                sb.out("bwa", "merged_library", "%s.mLb.clN.sorted.bam" % sample),
                sb.out("bwa", "merged_library", "%s.mLb.clN.sorted.bam.bai" % sample),
                sb.out("bwa", "merged_library", "picard_metrics",
                       "%s.mLb.clN.sorted.MarkDuplicates.metrics.txt" % sample),
                sb.out("bwa", "merged_library", "macs2", "broad_peak",
                       "%s.mLb.clN_peaks.broadPeak" % sample),
            ):
                check(f.exists() and f.stat().st_size > 0,
                      "merged missing output: %s" % f)
            content = sb.out("bwa", "merged_library",
                             "%s.mLb.clN.sorted.bam" % sample).read_text()
            check("STUB_MARKDUP" in content and "REMOVE_DUPLICATES=true" in content,
                  "merged %s BAM was not re-marked by MarkDuplicates: %r" % (sample, content))
        calls = sb.calls()
        merges = [c for c in calls if c["tool"] == "picard"
                  and "sub=MergeSamFiles" in c["extra"]]
        s1_merges = [c for c in merges if "S1_REP1.mLb.clN.sorted.bam" in c["extra"]
                     and "S1_REP2.mLb.clN.sorted.bam" in c["extra"]]
        s2_merges = [c for c in merges if "S2_REP1.mLb.clN.sorted.bam" in c["extra"]
                     and "S2_REP2.mLb.clN.sorted.bam" in c["extra"]]
        check(len(s1_merges) == 1 and len(s2_merges) == 1,
              "MergeSamFiles inputs wrong: %r" % merges)
        merge_md = [c for c in calls if c["tool"] == "picard"
                    and "sub=MarkDuplicates" in c["extra"]
                    and "remove_duplicates=true" in c["extra"]
                    and ".mLb.clN.sorted.bam" in c["extra"]]
        check(len(merge_md) == 2, "expected 2 merged MarkDuplicates --REMOVE_DUPLICATES true: %r" % merge_md)
        fc = [c for c in calls if c["tool"] == "featureCounts"]
        check(len(fc) == 1 and fc[0]["extra"].endswith(
            "bams=S1_REP1.mLb.clN.sorted.bam,S1_REP2.mLb.clN.sorted.bam,"
            "S2_REP1.mLb.clN.sorted.bam,S2_REP2.mLb.clN.sorted.bam"),
            "featureCounts replicate membership wrong: %r" % fc)
        boolean_line = sb.out("bwa", "merged_library", "macs2", "broad_peak",
                              "consensus", "consensus_peaks.mLb.clN.boolean.txt"
                              ).read_text().splitlines()[0]
        for s in reps:
            check("%s.mLb.clN.bool" % s in boolean_line,
                  "consensus boolean missing replicate %s" % s)
        check("S1.mLb.clN.bool" not in boolean_line and "S2.mLb.clN.bool" not in boolean_line,
              "merged pseudo-samples leaked into consensus matrix: %s" % boolean_line)
        big = sb.out("igv", "broad_peak", "mLb_bigwig.igv.txt").read_text()
        check("S1.mLb.clN.bigWig" in big and "S1_REP1.mLb.clN.bigWig" in big,
              "IGV merged tracks missing")
        mqc = sb.out("multiqc", "multiqc_data", "scanned_files.txt").read_text()
        check("S1.mLb.clN_peaks.broadPeak" in mqc,
              "MultiQC should scan merged pseudo-sample peaks")
        # Merged pseudo-samples must be excluded from the R/mkarv QC subset
        # (those rules are driven by config.samples_list only).
        ataqv_calls = [c for c in calls if c["tool"] == "ataqv"]
        ataqv_names = sorted(
            c["extra"].split("metrics=", 1)[-1].split("/")[-1] for c in ataqv_calls)
        check(len(ataqv_calls) == 4 and ataqv_names ==
              ["S1_REP1.ataqv.json", "S1_REP2.ataqv.json",
               "S2_REP1.ataqv.json", "S2_REP2.ataqv.json"],
              "ataqv should run on declared replicates only: %r" % ataqv_names)
        mk = [c for c in calls if c["tool"] == "mkarv"]
        check(len(mk) == 1 and sorted(mk[0]["extra"].split("jsons=", 1)[-1].split(",")) ==
              ["S1_REP1.ataqv.json", "S1_REP2.ataqv.json",
               "S2_REP1.ataqv.json", "S2_REP2.ataqv.json"],
              "mkarv membership wrong: %r" % mk)
        rqc = [c for c in calls if c["tool"] == "Rscript" and
               ("plot_macs2_qc.r" in c["extra"] or "plot_homer_annotatepeaks.r" in c["extra"])]
        check(len(rqc) == 2, "expected merged-mode peak QC Rscript calls: %r" % rqc)
        for c in rqc:
            samples = c["extra"].split("samples=", 1)[-1]
            check(all(s + ".mLb.clN" in samples for s in reps) and
                  "S1.mLb.clN" not in samples and "S2.mLb.clN" not in samples,
                  "merged pseudo-samples leaked into QC R script: %r" % c["extra"])
    finally:
        sb.cleanup()
    sb = Sandbox("merged-fail")
    try:
        sb.inject_failure("picard_MarkDuplicates")
        (sb.dir / "control" / "fail-picard_MarkDuplicates").write_text("mLb.clN.sorted")
        p = sb.run("--samples", "@test/fixtures/samples_replicates.csv",
                   "--arg", "merged_samples=S1,S2", "--arg", "skip_consensus_peaks=false",
                   "--rerun", expect=None)
        check(p.returncode != 0, "merge MarkDuplicates failure must fail the run")
        check(("merge_replicates" in p.stderr or "merge_replicates" in p.stdout),
              "failure should name merge_replicates")
        check(not sb.out("bwa", "merged_library", "S1.mLb.clN.sorted.bam").exists(),
              "failed merge must not leave a published merged BAM")
        check(not sb.out("bwa", "merged_library", "macs2", "broad_peak",
                         "S1.mLb.clN_peaks.broadPeak").exists(),
              "merged peaks must not be produced after merge failure")
    finally:
        sb.cleanup()


def test_tar_index():
    sb = Sandbox("tar")
    try:
        wf = workflow_copy(sb, "tar.oxoflow", [
            ('bwa_index = "test/fixtures/genome/genome.fa"',
             'bwa_index = "refs/tar_only/genome.fa"'),
            ('bwa_index_src = ""',
             'bwa_index_src = "test/fixtures/genome/genome-bwa-index.tar.gz"'),
        ])
        p = sb.run_engine("run", wf, "-j", "4", "--skip-env-setup", "--rerun")
        check(p.returncode == 0, "tar-only BWA index run should succeed")
        for ext in ("amb", "ann", "bwt", "pac", "sa"):
            f = sb.out("genome", "index", "bwa", "index.fa.%s" % ext)
            check(f.exists() and f.stat().st_size > 0,
                  "canonical tar index missing: %s" % f)
        bwa_calls = [c for c in sb.calls() if c["tool"] == "bwa" and "sub=mem" in c["extra"]]
        check(len(bwa_calls) == 2 and all(
            "index=results/genome/index/bwa/index.fa" in c["extra"] for c in bwa_calls),
            "bwa_mem should use canonical tar prefix: %r" % bwa_calls)
        check(not (sb.repo / "refs" / "tar_only").exists(),
              "tar-only prefix path should not be required/created")
        p2 = sb.run_engine("run", wf, "-j", "4", "--skip-env-setup", "--rerun")
        check(p2.returncode == 0, "tar-only rerun should succeed idempotently")
        p3 = sb.run_engine("run", wf, "-j", "4", "--skip-env-setup",
                           "--arg", "paired=true", "--rerun", expect=None)
        check(p3.returncode == 0, "paired tar-only BWA index run should succeed")
        pe_bwa = [c for c in sb.calls() if c["tool"] == "bwa" and "sub=mem" in c["extra"]]
        check(any("index=results/genome/index/bwa/index.fa" in c["extra"] and
                  "S1_1_val_1.fq.gz" in c["extra"] for c in pe_bwa),
              "paired bwa_mem_pe should use tar prefix")
    finally:
        sb.cleanup()
    sb = Sandbox("tar-bad")
    try:
        wf = workflow_copy(sb, "bad.oxoflow", [
            ('bwa_index = "test/fixtures/genome/genome.fa"',
             'bwa_index = "refs/tar_only/genome.fa"'),
            ('bwa_index_src = ""',
             'bwa_index_src = "refs/bad-index.tar.gz"'),
        ])
        (sb.repo / "refs").mkdir(exist_ok=True)
        (sb.repo / "refs" / "bad-index.tar.gz").write_text("not a tarball\n")
        p = sb.run_engine("run", wf, "-j", "4", "--skip-env-setup", "--rerun", expect=None)
        check(p.returncode != 0, "corrupt BWA index tarball must fail the run")
        check(not has_tool(sb.calls(), "bwa", "sub=mem"),
              "bwa_mem must not run after untar failure")
    finally:
        sb.cleanup()


def test_gff_homer():
    sb = Sandbox("gff")
    try:
        wf = workflow_copy(sb, "gff.oxoflow", [
            ('gtf = "test/fixtures/genome/genes.gtf"', 'gtf = ""'),
            ('gff = ""', 'gff = "test/fixtures/genome/genes.gff"'),
        ])
        p, d = sb.dry_run_json("--arg", "skip_consensus_peaks=false", workflow=wf)
        plan = plan_by_name(d)
        check(plan.get("ref::gffread", {}).get("status") == "run",
              "GFF branch must schedule gffread")
        check(plan.get("homer_annotatepeaks_S1", {}).get("status") == "skip",
              "GTF HOMER twin must be skipped in GFF branch")
        check(plan.get("homer_annotatepeaks_gff_S1", {}).get("status") == "run",
              "GFF HOMER twin must run in GFF branch")
        check(plan.get("cons::homer_annotatepeaks_consensus_gff", {}).get("status") == "run",
              "consensus GFF HOMER twin must run")
        for name in ("homer_annotatepeaks_gff_S1", "homer_annotatepeaks_gff_S2",
                     "cons::homer_annotatepeaks_consensus_gff"):
            inputs = plan.get(name, {}).get("inputs_expanded", [])
            check(all(x != "" for x in inputs), "%s has empty input: %r" % (name, inputs))
            check("results/genome/index/ref.gtf" in inputs,
                  "%s must declare ref.gtf input: %r" % (name, inputs))
        p = sb.run_engine("run", wf, "-j", "4", "--skip-env-setup",
                          "--arg", "skip_consensus_peaks=false", "--rerun")
        check(p.returncode == 0, "GFF branch run should succeed")
        ref_gtf = sb.out("genome", "index", "ref.gtf")
        check(ref_gtf.exists() and "stub" in ref_gtf.read_text(),
              "GFFREAD ref.gtf missing/stub marker absent")
        ann = [c for c in sb.calls() if c["tool"] == "annotatePeaks.pl"]
        check(len(ann) == 3, "expected 3 HOMER calls (2 SE + 1 consensus), got %d" % len(ann))
        for c in ann:
            check("results/genome/index/ref.gtf" in c["extra"],
                  "HOMER call did not read GFFREAD GTF: %s" % c["extra"])
        out1 = sb.out("bwa", "merged_library", "macs2", "broad_peak",
                      "S1.mLb.clN_peaks.annotatePeaks.txt").read_text()
        check("chr1\tstub\texon" in out1, "annotation output lacks GFFREAD GTF marker")
        # both gtf and gff set -> upstream if/else selects GTF, no gffread
        sb2 = Sandbox("gff-both")
        try:
            wf2 = workflow_copy(sb2, "both.oxoflow", [
                ('gff = ""', 'gff = "test/fixtures/genome/genes.gff"'),
            ])
            p2, d2 = sb2.dry_run_json(workflow=wf2)
            plan2 = plan_by_name(d2)
            check(plan2.get("ref::gffread", {}).get("status") == "skip",
                  "GTF provided should keep gffread off")
            check(plan2.get("homer_annotatepeaks_S1", {}).get("status") == "run" and
                  plan2.get("homer_annotatepeaks_gff_S1", {}).get("status") == "skip",
                  "GTF branch should win when both gtf and gff are set")
        finally:
            sb2.cleanup()
    finally:
        sb.cleanup()
    sb = Sandbox("gff-fail")
    try:
        wf = workflow_copy(sb, "gff.oxoflow", [
            ('gtf = "test/fixtures/genome/genes.gtf"', 'gtf = ""'),
            ('gff = ""', 'gff = "test/fixtures/genome/genes.gff"'),
        ])
        sb.inject_failure("gffread")
        p = sb.run_engine("run", wf, "-j", "4", "--skip-env-setup", "--rerun",
                          expect=None)
        check(p.returncode != 0, "gffread failure must fail the run")
        check(not has_tool(sb.calls(), "annotatePeaks.pl"),
              "HOMER must not run after gffread failure")
    finally:
        sb.cleanup()


def test_narrow_rejected():
    sb = Sandbox("narrow")
    try:
        stale = sb.out("bwa", "merged_library", "macs2", "broad_peak",
                       "S1.mLb.clN_peaks.broadPeak")
        stale.parent.mkdir(parents=True, exist_ok=True)
        stale.write_text("STALE_BROAD\n")
        # Target S1 explicitly: in a full parallel run S2's rejection can abort
        # the scheduler before S1 starts, so S1's stale output would not be
        # touched; the per-instance rejection must still clean its own output.
        p = sb.run("--arg", "narrow_peak=true", "--rerun",
                   "-t", "macs2_callpeak_S1", expect=None)
        check(p.returncode != 0, "narrow_peak=true must fail closed")
        text = p.stderr + p.stdout
        check("narrow_peak=true is not supported" in text,
              "narrow_peak rejection message missing")
        check(not has_tool(sb.calls(), "macs2"),
              "macs2 must not run under narrow_peak=true")
        check(not stale.exists() or stale.read_text() != "STALE_BROAD\n",
              "stale broadPeak output survived a narrow_peak rejection")
    finally:
        sb.cleanup()


def test_mito_blacklist():
    sizes = []
    for line in (ROOT / "test" / "fixtures" / "genome" / "genome.fa.sizes").read_text().splitlines():
        c, l = line.split()
        sizes.append((c, int(l)))
    black = []
    for line in (ROOT / "test" / "fixtures" / "genome" / "gene.bed").read_text().splitlines():
        p = line.split("\t")
        if len(p) >= 3:
            black.append((p[0], int(p[1]), int(p[2])))
    # expected complement over chrom_sizes
    by = {}
    for c, s, e in black:
        by.setdefault(c, []).append((s, e))
    expected = []
    for chrom, length in sizes:
        pos = 0
        for s, e in sorted(by.get(chrom, [])):
            if s > pos:
                expected.append("%s\t%d\t%d" % (chrom, pos, s))
            pos = max(pos, e)
        if pos < length:
            expected.append("%s\t%d\t%d" % (chrom, pos, length))
    expected = sorted(expected)
    sb = Sandbox("mito-raw")
    try:
        p = sb.run("--arg", "raw_blacklist=test/fixtures/genome/gene.bed", "--rerun")
        check(p.returncode == 0, "raw_blacklist run should succeed")
        inc = sb.out("genome", "genome.fa.include_regions.bed")
        lines = sorted(x for x in inc.read_text().splitlines() if x)
        check(lines == expected, "include-regions BED numeric complement mismatch")
        calls = sb.calls()
        views = [c for c in calls if c["tool"] == "samtools" and "sub=view" in c["extra"]
                 and "mkD.sorted.bam" in c["extra"]]
        check(len(views) == 2 and all("-L results/genome/genome.fa.include_regions.bed" in
                                      " ".join(c["args"]) for c in views),
              "bamtools_filter must pass include_regions BED: %r" % views)
        order = [c["tool"] for c in calls]
        check(order.index("complementBed") < next(
            i for i, c in enumerate(calls) if c["tool"] == "samtools" and
            "sub=view" in c["extra"] and "mkD.sorted.bam" in c["extra"]),
              "blacklist producer did not run before bamtools_filter")
    finally:
        sb.cleanup()
    sb = Sandbox("mito-name")
    try:
        p = sb.run("--arg", "mito_name=chrM", "--rerun")
        check(p.returncode == 0, "mito_name run should succeed")
        lines = sorted(x for x in sb.out("genome", "genome.fa.include_regions.bed"
                                         ).read_text().splitlines() if x)
        check(lines == ["chr1\t0\t200000", "chr2\t0\t200000"],
              "mito_name=chrM include BED wrong: %r" % lines)
        views = [c for c in sb.calls() if c["tool"] == "samtools" and
                 "sub=view" in c["extra"] and "mkD.sorted.bam" in c["extra"]]
        check(all("-L results/genome/genome.fa.include_regions.bed" in " ".join(c["args"])
                  for c in views) and len(views) == 2,
              "mito_name filter BED not passed")
    finally:
        sb.cleanup()
    sb = Sandbox("mito-fail")
    try:
        sb.inject_failure("complementBed")
        p = sb.run("--arg", "raw_blacklist=test/fixtures/genome/gene.bed", "--rerun",
                   expect=None)
        check(p.returncode != 0, "complementBed failure must fail the run")
        check(not has_tool(sb.calls(), "bamtools"),
              "bamtools_filter must not run after blacklist producer failure")
    finally:
        sb.cleanup()
    sb = Sandbox("mito-paired")
    try:
        p = sb.run("--arg", "paired=true",
                   "--arg", "raw_blacklist=test/fixtures/genome/gene.bed", "--rerun")
        check(p.returncode == 0, "paired mito-filter run should succeed")
        views = [c for c in sb.calls() if c["tool"] == "samtools" and
                 "sub=view" in c["extra"] and "mLb.mkD.sorted.bam" in c["extra"]]
        check(len(views) == 2 and all("-L results/genome/genome.fa.include_regions.bed" in
                                      " ".join(c["args"]) for c in views),
              "bamtools_filter_pe must pass include_regions BED: %r" % views)
    finally:
        sb.cleanup()


def test_stale_symlink():
    import gzip
    sb = Sandbox("symlink")
    try:
        p = sb.run("--rerun")
        check(p.returncode == 0, "baseline run for symlink test failed")
        link = sb.repo / "S1.fastq.gz"
        check(link.is_symlink() and os.readlink(link) == "test/fixtures/raw/S1.fastq.gz",
              "expected staged link to default raw_dir, got %r" % (
                  os.readlink(link) if link.is_symlink() else None))
        raw_new = sb.repo / "raw_new"
        raw_new.mkdir()
        for s in ("S1", "S2"):
            with gzip.open(raw_new / ("%s.fastq.gz" % s), "wt") as fh:
                fh.write("@%s\n%s\n+\n%s\n" % (s, "A" * 60, "I" * 60))
        p2 = sb.run("--arg", "raw_dir=raw_new", "--rerun")
        check(p2.returncode == 0, "raw_dir change rerun should succeed")
        check(os.readlink(link) == "raw_new/S1.fastq.gz",
              "stale symlink not retargeted to new raw_dir: %r" % os.readlink(link))
        html = sb.out("fastqc", "S1_fastqc.html").read_text()
        check("origin=raw_new/S1.fastq.gz" in html,
              "fastqc read stale raw input: %r" % html)
        with gzip.open(sb.out("trimgalore", "S1_trimmed.fq.gz"), "rt") as fh:
            trimmed = fh.read()
        check("origin=raw_new/S1.fastq.gz" in trimmed,
              "trimgalore read stale raw input: %r" % trimmed)
        # a foreign non-symlink file at the staging path fails closed
        link.unlink()
        link.write_text("FOREIGN\n")
        p3 = sb.run("--arg", "raw_dir=raw_new", "--rerun", "-t", "fastqc", expect=None)
        check(p3.returncode != 0, "foreign workdir file must fail fastqc")
        check("refusing to replace non-symlink" in (p3.stderr + p3.stdout),
              "missing fail-closed message for foreign staging path")
    finally:
        sb.cleanup()
    sb = Sandbox("symlink-pe")
    try:
        p = sb.run("--arg", "paired=true", "--rerun")
        check(p.returncode == 0, "paired baseline for symlink test failed")
        link = sb.repo / "S1_1.fastq.gz"
        check(link.is_symlink() and os.readlink(link) == "test/fixtures/raw/S1_1.fastq.gz",
              "paired staged link wrong: %r" % (
                  os.readlink(link) if link.is_symlink() else None))
        raw_new = sb.repo / "raw_new"
        raw_new.mkdir()
        for s in ("S1", "S2"):
            for r in (1, 2):
                with gzip.open(raw_new / ("%s_%d.fastq.gz" % (s, r)), "wt") as fh:
                    fh.write("@%s_%d\n%s\n+\n%s\n" % (s, r, "A" * 60, "I" * 60))
        p2 = sb.run("--arg", "paired=true", "--arg", "raw_dir=raw_new", "--rerun")
        check(p2.returncode == 0, "paired raw_dir change rerun failed")
        check(os.readlink(link) == "raw_new/S1_1.fastq.gz",
              "paired stale symlink not retargeted: %r" % os.readlink(link))
        check("origin=raw_new/S1_1.fastq.gz" in
              sb.out("fastqc", "S1_1_fastqc.html").read_text(),
              "paired fastqc read stale raw input")
    finally:
        sb.cleanup()


def test_rerun_and_failure():
    sb = Sandbox("rerun")
    try:
        p = sb.run("--rerun")
        check(p.returncode == 0, "baseline rerun test run failed")
        peak = sb.out("bwa", "merged_library", "macs2", "broad_peak",
                      "S1.mLb.clN_peaks.broadPeak")
        original = peak.read_text()
        peak.write_text("STALE_OUTPUT\n")
        stale_mqc = sb.out("multiqc", "multiqc_data", "stale.txt")
        stale_mqc.write_text("STALE\n")
        p2 = sb.run("--rerun")
        check(p2.returncode == 0, "rerun over stale outputs failed")
        check(peak.read_text() == original, "rerun did not refresh stale peak output")
        check(not stale_mqc.exists(), "multiqc rerun left stale data-dir file")
        # failure injection: macs2 fails for S1; declared outputs rolled back
        # and run fails. Target a single sample instance (the stub matches the
        # token against its arguments) so the parallel S1/S2 scheduling cannot
        # cancel S1 before its shell clears the stale peak.
        sb.clear_calls()
        sb.inject_failure("macs2", token="S1.mLb.clN")
        p3 = sb.run("--rerun", expect=None)
        check(p3.returncode != 0, "macs2 failure must fail the run")
        check("macs2_callpeak" in (p3.stderr + p3.stdout),
              "failure should name macs2_callpeak")
        check(not peak.exists() or peak.read_text() != original,
              "failed macs2 should roll back its declared output")
        # recovery run after clearing the failure
        sb.clear_failures()
        p4 = sb.run("--rerun")
        check(p4.returncode == 0, "recovery rerun after failure should succeed")
        check(peak.exists() and peak.read_text() == original,
              "recovery rerun did not restore peak output")
    finally:
        sb.cleanup()


def test_branch_extras():
    # alternative aligners: dry-run plan matrix + executed runs (trimmed/raw)
    sb = Sandbox("alt")
    try:
        (sb.repo / "refs" / "bt2").mkdir(parents=True)
        for suf in ("1.bt2", "2.bt2", "3.bt2", "4.bt2", "rev.1.bt2", "rev.2.bt2"):
            (sb.repo / "refs" / "bt2" / ("idx." + suf)).write_text("bt2\n")
        (sb.repo / "refs" / "star").mkdir(parents=True)
        for f in ("Genome", "SA", "SAindex"):
            (sb.repo / "refs" / "star" / f).write_text("star\n")
        aligners = {
            "bowtie2": ["aligner=bowtie2", "bowtie2_index=refs/bt2/idx"],
            "chromap": ["aligner=chromap", "chromap_index=refs/chromap/idx"],
            "star": ["aligner=star", "star_index=refs/star"],
        }
        for aligner, base in aligners.items():
            for skip in (False, True):
                args = base + ["skip_trimming=%s" % str(skip).lower()]
                p, d = sb.dry_run_json(*[x for a in args for x in ("--arg", a)])
                plan = plan_by_name(d)
                check(plan.get("bwa_mem_cohort_S1", {}).get("status") == "skip",
                      "%s: bwa_mem should be skipped" % aligner)
                alt_name = "alt::%s_align_cohort_S1" % aligner
                check(plan.get(alt_name, {}).get("status") == "run",
                      "%s: %s should run" % (aligner, alt_name))
                check(not plan_input_errors(d, sb.repo),
                      "%s skip=%s dead inputs" % (aligner, skip))
        p = sb.run("--arg", "aligner=bowtie2", "--arg", "bowtie2_index=refs/bt2/idx",
                   "--arg", "skip_trimming=true", "--rerun")
        check(p.returncode == 0, "bowtie2 raw-read run failed")
        check(not has_tool(sb.calls(), "bwa", "sub=mem"), "bowtie2: bwa_mem ran")
        bt = [c for c in sb.calls() if c["tool"] == "bowtie2"]
        check(len(bt) == 2 and all("reads=test/fixtures/raw/S1.fastq.gz" in c["extra"] or
                                   "reads=test/fixtures/raw/S2.fastq.gz" in c["extra"]
                                   for c in bt),
              "bowtie2 should read raw FASTQ when skip_trimming=true: %r" % bt)
        check(sb.out("multiqc", "multiqc_report.html").exists(),
              "bowtie2 run should complete MultiQC")
    finally:
        sb.cleanup()
    for aligner in ("chromap", "star"):
        sb = Sandbox("alt-" + aligner)
        try:
            if aligner == "chromap":
                args = ["--arg", "aligner=chromap", "--arg", "chromap_index=refs/chromap/idx"]
            else:
                (sb.repo / "refs" / "star").mkdir(parents=True)
                for f in ("Genome", "SA", "SAindex"):
                    (sb.repo / "refs" / "star" / f).write_text("star\n")
                args = ["--arg", "aligner=star", "--arg", "star_index=refs/star"]
            p = sb.run(*args, "--rerun")
            check(p.returncode == 0, "%s run failed" % aligner)
            calls = sb.calls()
            check(not has_tool(calls, "bwa", "sub=mem"), "%s: bwa_mem ran" % aligner)
            if aligner == "chromap":
                cp = [c for c in calls if c["tool"] == "chromap"]
                idx_calls = [c for c in cp if "sub=index" in c["extra"]]
                align_calls = [c for c in cp if "sub=index" not in c["extra"]]
                check(len(idx_calls) == 1 and
                      "test/fixtures/genome/genome.fa" in " ".join(idx_calls[0]["args"]) and
                      (sb.repo / "refs" / "chromap" / "idx").stat().st_size > 0,
                      "chromap index must be built exactly once by alt::chromap_index: %r" % cp)
                check(len(align_calls) == 2 and any(
                    "reads=results/trimgalore/S1_trimmed.fq.gz" in c["extra"]
                    for c in align_calls),
                      "chromap align calls wrong: %r" % cp)
                check(not (sb.repo / "S1.sam").exists() and
                      not (sb.repo / "S2.sam").exists(),
                      "chromap alignment leaked SAM into shared workdir")
                pplan, dplan = sb.dry_run_json("--rerun", "--arg", "aligner=chromap",
                                               "--arg", "chromap_index=refs/chromap/idx")
                pnames = [p["name"] for p in dplan.get("plan", [])]
                check(pnames.count("alt::chromap_index") == 1,
                      "chromap_index must be a single declared rule: %r" % pnames)
                check(plan_by_name(dplan).get("alt::chromap_index", {}).get("status") == "run",
                      "alt::chromap_index must run for aligner=chromap")
            else:
                st = [c for c in calls if c["tool"] == "STAR"]
                check(len(st) == 2 and all("reads=results/trimgalore/S1_trimmed.fq.gz" in c["extra"]
                                           or "reads=results/trimgalore/S2_trimmed.fq.gz" in c["extra"]
                                           for c in st), "STAR branch wrong: %r" % st)
                check(sb.out("bwa", "library", "log", "S1.Log.final.out").exists(),
                      "STAR log output missing")
            check(sb.out("multiqc", "multiqc_report.html").exists(),
                  "%s run should complete MultiQC" % aligner)
        finally:
            sb.cleanup()
    # khmer auto-estimate branch
    sb = Sandbox("khmer")
    try:
        wf = workflow_copy(sb, "khmer.oxoflow", [
            ('macs_gsize = "2.7e9"', 'macs_gsize = ""'),
        ])
        p = sb.run_engine("run", wf, "-j", "4", "--skip-env-setup", "--rerun")
        check(p.returncode == 0, "khmer branch run failed")
        check(has_tool(sb.calls(), "unique-kmers.py"), "unique-kmers.py did not run")
        kmers = (sb.repo / "results" / "genome" / "kmers.txt").read_text().strip()
        check(kmers == "1234567", "khmer genome size parse wrong: %r" % kmers)
        m2 = [c for c in sb.calls() if c["tool"] == "macs2"]
        check(len(m2) == 2 and all("gsize=1234567" in c["extra"] for c in m2),
              "macs2 did not receive khmer estimate: %r" % m2)
    finally:
        sb.cleanup()
    # prepare_reference branch
    sb = Sandbox("prepare-ref")
    try:
        p = sb.run("--arg", "prepare_reference=true",
                   "--arg", "bwa_index=refs/built/genome.fa",
                   "--arg", "chrom_sizes=refs/built/genome.sizes", "--rerun")
        check(p.returncode == 0, "prepare_reference branch run failed")
        for ext in ("amb", "ann", "bwt", "pac", "sa"):
            check((sb.repo / "refs" / "built" / ("genome.fa." + ext)).exists(),
                  "bwa_index output missing: %s" % ext)
        sizes = (sb.repo / "refs" / "built" / "genome.sizes").read_text().splitlines()
        check(sizes[:1] == ["chr1\t200000"], "chrom sizes wrong: %r" % sizes[:2])
        faidx = [c for c in sb.calls() if c["tool"] == "samtools" and "sub=faidx" in c["extra"]]
        check(len(faidx) == 1 and "custom_getchromsizes" in faidx[0]["extra"] and
              "target=test/fixtures/genome/genome.fa" not in faidx[0]["extra"],
              "samtools faidx must run on a scratch symlink, not beside input: %r" % faidx)
        bwa = [c for c in sb.calls() if c["tool"] == "bwa" and "sub=mem" in c["extra"]]
        check(len(bwa) == 2 and all("index=refs/built/genome.fa" in c["extra"] for c in bwa),
              "bwa_mem should use built prefix: %r" % bwa)
    finally:
        sb.cleanup()
    # reference gunzip branches
    sb = Sandbox("gunzip")
    try:
        # The gunzip rules declare their outputs on committed fixture paths,
        # so a sandbox copy whose uncompressed fixtures are newer than their
        # .gz sources (checkout ordering) would plan them as up-to-date and
        # the plan assertions below would fail. touch() each .gz source in
        # the sandbox copy: test/run.sh normalizes the real tree before its
        # own dry-runs, this covers standalone runs of this suite.
        for gz in ("genes.gtf.gz", "gene.bed.gz", "tss.bed.gz"):
            (sb.repo / "test" / "fixtures" / "genome" / gz).touch()
        args = ["--arg", "gtf_src=test/fixtures/genome/genes.gtf.gz",
                "--arg", "gene_bed_src=test/fixtures/genome/gene.bed.gz",
                "--arg", "tss_bed_src=test/fixtures/genome/tss.bed.gz"]
        p, d = sb.dry_run_json(*args)
        plan = plan_by_name(d)
        for r in ("ref::gunzip_gtf", "ref::gunzip_gene_bed", "ref::gunzip_tss_bed"):
            check(plan.get(r, {}).get("status") == "run", "%s did not schedule" % r)
        p = sb.run(*args, "--rerun")
        check(p.returncode == 0, "gunzip branches run failed")
        check(sb.out("multiqc", "multiqc_report.html").exists(),
              "gunzip branch run should complete MultiQC")
    finally:
        sb.cleanup()
    # paired skip_trimming uses raw R1/R2
    sb = Sandbox("paired-skip-trim")
    try:
        p = sb.run("--arg", "paired=true", "--arg", "skip_trimming=true", "--rerun")
        check(p.returncode == 0, "paired skip_trimming run failed")
        calls = sb.calls()
        check(not has_tool(calls, "trim_galore"), "paired skip_trimming ran trimgalore")
        bpe = [c for c in calls if c["tool"] == "bwa" and "sub=mem" in c["extra"]]
        check(len(bpe) == 2 and all("_1.fastq.gz" in c["extra"] and
                                    "_2.fastq.gz" in c["extra"] and
                                    "_val_" not in c["extra"] for c in bpe),
              "paired bwa_mem_pe should read raw pair: %r" % bpe)
        for c in bpe:
            rg = c["extra"].split(" rg=", 1)[-1]
            check("SM:S" in rg and "$SM" not in rg,
                  "paired bwa_mem_pe read group not expanded: %r" % rg)
        check(sb.out("multiqc", "multiqc_report.html").exists(),
              "paired skip_trimming should complete multiqc_pe")
    finally:
        sb.cleanup()


def test_paired_optin():
    sb = Sandbox("paired-optin")
    try:
        args = [
            "paired=true", "skip_preseq=false", "skip_consensus_peaks=false",
            "skip_peak_qc=false", "skip_deseq2_qc=false", "skip_igv=false",
            "multiqc_custom_peaks=true", "skip_picard_metrics=false",
            "skip_ataqv=false",
        ]
        p = sb.run(*[x for a in args for x in ("--arg", a)], "--rerun")
        check(p.returncode == 0, "paired opt-in branches run failed")
        calls = sb.calls()
        pre = [c for c in calls if c["tool"] == "preseq"]
        check(len(pre) == 2 and all("pe=True" in c["extra"] for c in pre),
              "paired preseq should pass -pe: %r" % pre)
        fc = [c for c in calls if c["tool"] == "featureCounts"]
        check(len(fc) == 1 and "-p" in fc[0]["args"],
              "paired featureCounts should pass -p: %r" % fc)
        check(has_tool(calls, "Rscript", "deseq2_qc.r"),
              "paired DESeq2 QC did not run")
        check(has_tool(calls, "Rscript", "plot_macs2_qc.r") and
              has_tool(calls, "Rscript", "plot_homer_annotatepeaks.r"),
              "paired peak QC R plots did not run")
        check(sb.out("multiqc", "multiqc_report.html").exists(),
              "paired opt-in MultiQC missing")
        bed = sb.out("igv", "broad_peak", "mLb_bed.igv.txt").read_text().strip()
        check(bed.endswith("consensus_peaks.mLb.clN.bed\t0,0,0"),
              "paired IGV consensus bed wrong: %r" % bed)
        for s in ("S1", "S2"):
            check(sb.out("bwa", "merged_library", "macs2", "broad_peak", "qc",
                         "%s.mLb.clN_peaks.count_mqc.tsv" % s).exists(),
                  "paired MULTIQC_CUSTOM_PEAKS missing for %s" % s)
        check(not any(c["tool"] == "picard" and "CollectMultipleMetrics" in c["extra"]
                      for c in calls),
              "paired must keep SE-only Picard metrics off")
        check(not has_tool(calls, "ataqv"), "paired must keep SE-only ataqv off")
    finally:
        sb.cleanup()



def test_rg_sm_suffix():
    # BWA read-group SM strips a trailing _T<digits> suffix in both SE and PE
    # (the RG string is double-quoted so $SM expands rather than staying literal).
    sb = Sandbox("rg-sm-se")
    try:
        shutil.copyfile(sb.repo / "test" / "fixtures" / "raw" / "S1.fastq.gz",
                        sb.repo / "test" / "fixtures" / "raw" / "S1_T1.fastq.gz")
        sheet = sb.repo / "samples_t.csv"
        sheet.write_text("name,samples\ncohort,S1_T1\n")
        p = sb.run("--samples", "@samples_t.csv", "--rerun")
        check(p.returncode == 0, "SE _T suffix run failed")
        bwa = [c for c in sb.calls() if c["tool"] == "bwa" and "sub=mem" in c["extra"]]
        check(len(bwa) == 1, "expected one SE bwa call for S1_T1: %r" % bwa)
        if bwa:
            rg = bwa[0]["extra"].split(" rg=", 1)[-1]
            check("ID:S1_T1" in rg and "SM:S1\\t" in rg and "$SM" not in rg,
                  "SE BWA SM suffix stripping wrong: %r" % rg)
        check(sb.out("bwa", "library", "S1_T1.Lb.bam").exists(),
              "SE _T suffix BAM output missing")
    finally:
        sb.cleanup()
    sb = Sandbox("rg-sm-pe")
    try:
        raw = sb.repo / "test" / "fixtures" / "raw"
        shutil.copyfile(raw / "S1_1.fastq.gz", raw / "S1_T1_1.fastq.gz")
        shutil.copyfile(raw / "S1_2.fastq.gz", raw / "S1_T1_2.fastq.gz")
        sheet = sb.repo / "samples_t.csv"
        sheet.write_text("name,samples\ncohort,S1_T1\n")
        p = sb.run("--samples", "@samples_t.csv", "--arg", "paired=true", "--rerun")
        check(p.returncode == 0, "PE _T suffix run failed")
        bwa = [c for c in sb.calls() if c["tool"] == "bwa" and "sub=mem" in c["extra"]]
        check(len(bwa) == 1, "expected one PE bwa call for S1_T1: %r" % bwa)
        if bwa:
            rg = bwa[0]["extra"].split(" rg=", 1)[-1]
            check("ID:S1_T1" in rg and "SM:S1\\t" in rg and "$SM" not in rg,
                  "PE BWA SM suffix stripping wrong: %r" % rg)
        check(sb.out("bwa", "library", "S1_T1.Lb.bam").exists(),
              "PE _T suffix BAM output missing")
    finally:
        sb.cleanup()


def test_merged_scope_stale():
    reps = ["S1_REP1", "S1_REP2", "S2_REP1", "S2_REP2"]
    sheet = ["--samples", "@test/fixtures/samples_replicates.csv"]
    # A) disabling the merge branch in a reused workdir prunes stale merged
    # pseudo-sample artifacts and never consumes them
    sb = Sandbox("scope-skip-merge")
    try:
        p = sb.run(*sheet, "--arg", "merged_samples=S1,S2", "--rerun")
        check(p.returncode == 0, "merged baseline for scope test failed")
        for f in (
            sb.out("bwa", "merged_library", "S1.mLb.clN.sorted.bam"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak",
                   "S1.mLb.clN_peaks.broadPeak"),
            sb.out("bwa", "merged_library", "bigwig", "S1.mLb.clN.bigWig"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak",
                   "S2.mLb.clN_peaks.broadPeak"),
        ):
            check(f.exists(), "scope baseline missing %s" % f)
        sb.clear_calls()
        # no --rerun: the config change alone must invalidate and prune
        p2 = sb.run(*sheet, "--arg", "merged_samples=S1,S2",
                    "--arg", "skip_merge_replicates=true")
        check(p2.returncode == 0, "skip_merge_replicates rerun failed")
        for f in (
            sb.out("bwa", "merged_library", "S1.mLb.clN.sorted.bam"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak",
                   "S1.mLb.clN_peaks.broadPeak"),
            sb.out("bwa", "merged_library", "bigwig", "S1.mLb.clN.bigWig"),
            sb.out("bwa", "merged_library", "macs2", "broad_peak",
                   "S2.mLb.clN_peaks.broadPeak"),
        ):
            check(not f.exists(), "stale merged artifact survived skip_merge: %s" % f)
        for rep in reps:
            check(sb.out("bwa", "merged_library", "%s.mLb.clN.sorted.bam" % rep).exists(),
                  "declared replicate output removed: %s" % rep)
            check(sb.out("bwa", "merged_library", "macs2", "broad_peak",
                         "%s.mLb.clN_peaks.broadPeak" % rep).exists(),
                  "declared replicate peak removed: %s" % rep)
        calls = sb.calls()
        check(not any(c["tool"] == "picard" and "MergeSamFiles" in c["extra"]
                      for c in calls), "merge_replicates ran with skip_merge=true")
        m2 = [c["extra"] for c in calls if c["tool"] == "macs2"]
        check(len(m2) == 4 and all("_REP" in x for x in m2),
              "stale merged samples consumed by macs2: %r" % m2)
        markers = sorted(x.name for x in (sb.repo / ".oxo-flow" / "merge_scope").glob("*.ok"))
        check(markers == sorted("%s.ok" % r for r in reps),
              "merge-scope markers wrong after skip_merge: %r" % markers)
        mq = sb.out("multiqc", "multiqc_data", "scanned_files.txt").read_text()
        check("S1.mLb." not in mq and "S2.mLb." not in mq and "S1_REP1" in mq,
              "stale merged files leaked into MultiQC scan")
    finally:
        sb.cleanup()
    # B) narrowing merged_samples in a reused workdir prunes the dropped base
    sb = Sandbox("scope-narrow")
    try:
        p = sb.run(*sheet, "--arg", "merged_samples=S1,S2", "--rerun")
        check(p.returncode == 0, "merged baseline for narrow test failed")
        sb.clear_calls()
        p2 = sb.run(*sheet, "--arg", "merged_samples=S2")
        check(p2.returncode == 0, "narrowed merged_samples rerun failed")
        check(not sb.out("bwa", "merged_library", "S1.mLb.clN.sorted.bam").exists(),
              "dropped merged base S1 BAM survived narrowing")
        check(not sb.out("bwa", "merged_library", "macs2", "broad_peak",
                         "S1.mLb.clN_peaks.broadPeak").exists(),
              "dropped merged base S1 peaks survived narrowing")
        check(sb.out("bwa", "merged_library", "S2.mLb.clN.sorted.bam").exists() and
              sb.out("bwa", "merged_library", "macs2", "broad_peak",
                     "S2.mLb.clN_peaks.broadPeak").exists(),
              "retained merged base S2 outputs missing after narrowing")
        calls = sb.calls()
        m2 = [c["extra"] for c in calls if c["tool"] == "macs2"]
        check("treatment=results/bwa/merged_library/S1.mLb.clN.sorted.bam" not in
              " ".join(m2), "dropped merged base S1 consumed by macs2: %r" % m2)
        check(any("treatment=results/bwa/merged_library/S2.mLb.clN.sorted.bam" in x
                  for x in m2), "retained merged base S2 not processed by macs2")
        markers = sorted(x.name for x in (sb.repo / ".oxo-flow" / "merge_scope").glob("*.ok"))
        check(markers == sorted(["%s.ok" % r for r in reps] + ["S2.ok"]),
              "merge-scope markers wrong after narrowing: %r" % markers)
        mq = sb.out("multiqc", "multiqc_data", "scanned_files.txt").read_text()
        check("S1.mLb." not in mq and "S2.mLb." in mq,
              "narrowed MultiQC scan membership wrong")
    finally:
        sb.cleanup()


def main():
    test_default_se()
    test_rg_sm_suffix()
    test_skip_flags_executed()
    test_skip_matrix_dry_run()
    test_extras_se()
    test_igv()
    test_merged_replicates()
    test_merged_scope_stale()
    test_paired_defaults()
    test_paired_optin()
    test_tar_index()
    test_gff_homer()
    test_narrow_rejected()
    test_mito_blacklist()
    test_stale_symlink()
    test_rerun_and_failure()
    test_branch_extras()
    if failures:
        print("\n%d FAILURE(S)" % len(failures))
        for f in failures:
            print(" - %s" % f)
        return 1
    print("branches: all executed checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
