#!/usr/bin/env python3
"""Deterministic boundary stubs for executing oxo-flow-atacseq rule shells.

Not a tool replacement for science: every stub validates the inputs the rule
hands it, emits the exact files/format the rule declares, and records the
invocation (argv + selected resolved paths) to <sandbox>/.stub-calls.log so the
branch tests can assert membership, numeric values, and failure propagation.
Failure injection: a file <sandbox>/control/fail-<tool> (optional :<subcmd>)
makes that invocation exit 1.
"""

import gzip
import json
import os
import shutil
import sys


def sandbox_root():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


ROOT = sandbox_root()
LOG = os.path.join(ROOT, ".stub-calls.log")
CONTROL = os.path.join(ROOT, "control")


def record(tool, args, extra=""):
    line = json.dumps({"tool": tool, "args": args, "extra": extra}, sort_keys=True)
    with open(LOG, "a") as fh:  # O_APPEND small writes are atomic enough
        fh.write(line + "\n")


def fail_if_injected(tool, subcommand="", args=None):
    joined = " ".join(args or [])
    for key in (tool, "%s:%s" % (tool, subcommand) if subcommand else None):
        if not key:
            continue
        marker = os.path.join(CONTROL, "fail-" + key.replace(":", "_"))
        if os.path.exists(marker):
            token = open(marker).read().strip()
            if token and token != "1" and token not in joined:
                continue
            sys.stderr.write("stub %s: injected failure (%s)\n" % (tool, key))
            sys.exit(1)


def empty_if_injected(tool, subcommand="", args=None):
    """When control/empty-<tool>[_<sub>] exists, return True so the command
    exits 0 without producing its normal output (exercises fail-closed
    non-empty output checks)."""
    joined = " ".join(args or [])
    for key in (tool, "%s:%s" % (tool, subcommand) if subcommand else None):
        if not key:
            continue
        marker = os.path.join(CONTROL, "empty-" + key.replace(":", "_"))
        if os.path.exists(marker):
            token = open(marker).read().strip()
            if token and token != "1" and token not in joined:
                continue
            sys.stderr.write("stub %s: injected empty output (%s)\n" % (tool, key))
            return True
    return False


def die(msg):
    sys.stderr.write("stub: %s\n" % msg)
    sys.exit(1)


def ensure_parent(path):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)


def write(path, text, binary=False):
    ensure_parent(path)
    mode = "wb" if binary else "w"
    with open(path, mode) as fh:
        fh.write(text)


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def opt(args, *names, default=None, multi=False):
    vals = []
    i = 0
    while i < len(args):
        if args[i] in names:
            if i + 1 >= len(args):
                die("missing value for %s" % args[i])
            if multi:
                vals.append(args[i + 1])
            else:
                return args[i + 1]
            i += 2
            continue
        i += 1
    return vals if multi else default


def positional(args, flags_with_value=()):
    out = []
    i = 0
    while i < len(args):
        a = args[i]
        if a in flags_with_value:
            i += 2
            continue
        if a.startswith("-"):
            i += 1
            continue
        out.append(a)
        i += 1
    return out


def gz_text(path):
    with gzip.open(path, "rt") as fh:
        return fh.read()


def cmd_fastqc(args):
    outdir = opt(args, "-o") or "."
    inputs = positional(args, ("-o", "-t", "--threads"))
    if not inputs:
        die("fastqc: no inputs")
    for inp in inputs:
        if not os.path.exists(inp):
            die("fastqc: input missing: %s" % inp)
        base = os.path.basename(inp)
        stem = base
        for suffix in (".fastq.gz", ".fq.gz"):
            if stem.endswith(suffix):
                stem = stem[: -len(suffix)]
        origin = os.readlink(inp) if os.path.islink(inp) else inp
        text = "fastqc %s origin=%s size=%d\n" % (base, origin, os.path.getsize(inp))
        write(os.path.join(outdir, "%s_fastqc.html" % stem), text)
        write(os.path.join(outdir, "%s_fastqc.zip" % stem), text)
    record("fastqc", args, "inputs=%s" % ",".join(os.path.basename(x) for x in inputs))


def cmd_trim_galore(args):
    paired = "--paired" in args
    inputs = positional(args, ("--cores", "-j"))
    inputs = [x for x in inputs if x.endswith(".fastq.gz")]
    if not inputs:
        die("trim_galore: no fastq inputs")
    for inp in inputs:
        if not os.path.exists(inp):
            die("trim_galore: input missing: %s" % inp)
    for idx, inp in enumerate(inputs):
        base = os.path.basename(inp)
        stem = base[: -len(".fastq.gz")]
        origin = os.readlink(inp) if os.path.islink(inp) else inp
        data = read_bytes(inp)
        tag = "trimmed origin=%s bytes=%d" % (origin, len(data))
        report = "%s_trimming_report.txt" % base
        write(report, "stub trim report for %s (%s)\n" % (base, tag))
        if paired:
            suffix = "_val_%d" % (idx + 1)
            out_name = base[: -len(".fastq.gz")] + suffix + ".fq.gz"
        else:
            out_name = stem + "_trimmed.fq.gz"
        with gzip.open(out_name, "wt") as fh:
            fh.write(tag + "\n")
        qc_stem = out_name[: -len(".fq.gz")]
        write("%s_fastqc.html" % qc_stem, tag + "\n")
        write("%s_fastqc.zip" % qc_stem, tag + "\n")
    record("trim_galore", args, "inputs=%s" % ",".join(os.path.basename(x) for x in inputs))


def cmd_bwa(args):
    if not args:
        die("bwa: missing subcommand")
    sub = args[0]
    rest = args[1:]
    if sub == "index":
        prefix = opt(rest, "-p")
        ref = positional(rest, ("-p",))[-1]
        if not prefix or not os.path.exists(ref):
            die("bwa index: bad args %r" % args)
        for ext in ("amb", "ann", "bwt", "pac", "sa"):
            write(prefix + "." + ext, "stub bwa index %s for %s\n" % (ext, ref))
        record("bwa", args, "sub=index prefix=%s" % prefix)
        return
    if sub == "mem":
        idx = None
        reads = []
        rg = None
        i = 1
        while i < len(rest):
            a = rest[i]
            if a in ("-M",):
                i += 1
            elif a in ("-R", "-t", "-T", "-k", "-w"):
                if a == "-R" and i + 1 < len(rest):
                    rg = rest[i + 1]
                i += 2
            elif a.startswith("-"):
                i += 1
            else:
                if idx is None:
                    idx = a
                else:
                    reads.append(a)
                i += 1
        if idx is None or not reads:
            die("bwa mem: missing index/reads %r" % args)
        if "$SM" in (rg or "") or "$" in (rg or ""):
            die("bwa mem: unexpanded variable in read group: %r" % rg)
        if not rg or not rg.startswith("@RG\\tID:") or "\\tSM:" not in rg:
            die("bwa mem: malformed read group: %r" % rg)
        for ext in ("amb", "ann", "bwt", "pac", "sa"):
            if not os.path.exists(idx + "." + ext):
                die("bwa mem: index component missing: %s.%s" % (idx, ext))
        for r in reads:
            if not os.path.exists(r):
                die("bwa mem: read missing: %s" % r)
        sys.stdout.write("@HD\tVN:1.6\tSO:unsorted\n@SQ\tSN:chr1\tLN:200000\n")
        sys.stdout.write("read1\t0\tchr1\t501\t60\t50M\t*\t0\t0\t%s\t%s\n" % ("A" * 50, "I" * 50))
        record("bwa", args, "sub=mem index=%s reads=%s rg=%s" % (
            idx, ",".join(reads), rg))
        return
    die("bwa: unsupported subcommand %s" % sub)


def cmd_samtools(args):
    # skip global options before subcommand (e.g. none in this port)
    if not args:
        die("samtools: no subcommand")
    sub = args[0]
    rest = args[1:]
    fail_if_injected("samtools", sub)
    if sub == "view":
        out = opt(rest, "-o")
        files = positional(rest, ("-o", "-F", "-f", "-q", "-L", "-O", "-@", "-T"))
        inp = files[-1] if files else "-"
        data = sys.stdin.buffer.read() if inp == "-" else read_bytes(inp)
        if out:
            write(out, b"STUB_BAM " + data[:80] + b"\n", binary=True)
        else:
            sys.stdout.buffer.write(b"STUB_BAM " + data[:80] + b"\n")
        record("samtools", args, "sub=view input=%s out=%s" % (inp, out or "stdout"))
        return
    if sub == "sort":
        if empty_if_injected("samtools", "sort", args):
            return
        out = opt(rest, "-o")
        tmp = opt(rest, "-T")
        files = positional(rest, ("-o", "-T", "-@"))
        inp = files[-1] if files else None
        if not out or not inp or not os.path.exists(inp):
            die("samtools sort: bad args %r" % args)
        write(out, read_bytes(inp) + b"\nSORTED\n", binary=True)
        record("samtools", args, "sub=sort input=%s out=%s" % (inp, out))
        return
    if sub == "index":
        if empty_if_injected("samtools", "index", args):
            return
        files = positional(rest, ("-@", "-o"))
        target = files[-1] if files else None
        if not target or not os.path.exists(target):
            die("samtools index: missing target %r" % args)
        write(target + ".bai", "STUB_BAI %s\n" % target)
        record("samtools", args, "sub=index target=%s" % target)
        return
    if sub == "stats":
        if empty_if_injected("samtools", "stats", args):
            return
        files = positional(rest, ("--threads", "--reference", "-r", "-@"))
        target = files[-1] if files else None
        if not target or not os.path.exists(target):
            die("samtools stats: missing target %r" % args)
        sys.stdout.write("SN\traw total sequences:\t100\nSN\treads mapped:\t100\n")
        record("samtools", args, "sub=stats target=%s" % target)
        return
    if sub == "flagstat":
        if empty_if_injected("samtools", "flagstat", args):
            return
        files = positional(rest, ("--threads", "-@"))
        target = files[-1] if files else None
        if not target or not os.path.exists(target):
            die("samtools flagstat: missing target %r" % args)
        sys.stdout.write("100 + 0 in total (QC-passed reads + QC-failed reads)\n")
        sys.stdout.write("100 + 0 mapped (100.00%% : N/A)\n")
        record("samtools", args, "sub=flagstat target=%s" % target)
        return
    if sub == "idxstats":
        if empty_if_injected("samtools", "idxstats", args):
            return
        target = positional(rest)[-1] if positional(rest) else None
        if not target or not os.path.exists(target):
            die("samtools idxstats: missing target %r" % args)
        sys.stdout.write("chr1\t200000\t100\t0\nchr2\t200000\t0\t0\nchrM\t20000\t0\t0\n")
        record("samtools", args, "sub=idxstats target=%s" % target)
        return
    if sub == "faidx":
        target = positional(rest)[-1]
        if not os.path.exists(target):
            die("samtools faidx: missing %s" % target)
        lengths = []
        cur = None
        n = 0
        with open(target) as fh:
            for line in fh:
                if line.startswith(">"):
                    if cur:
                        lengths.append((cur, n))
                    cur, n = line[1:].strip().split()[0], 0
                else:
                    n += len(line.strip())
        if cur:
            lengths.append((cur, n))
        with open(target + ".fai", "w") as fh:
            for name, length in lengths:
                fh.write("%s\t%d\t0\t60\t60\n" % (name, length))
        record("samtools", args, "sub=faidx target=%s" % target)
        return
    die("samtools: unsupported subcommand %s" % sub)


PICARD_SUBS = ("MarkDuplicates", "MergeSamFiles", "CollectMultipleMetrics")


def cmd_picard(args):
    sub = next((a for a in args if a in PICARD_SUBS), None)
    if not sub:
        die("picard: no supported subcommand in %r" % args)
    rest = args[args.index(sub) + 1:]
    fail_if_injected("picard", sub, args)
    inputs = opt(rest, "--INPUT", "-I", multi=True)
    output = opt(rest, "--OUTPUT", "-O")
    metrics = opt(rest, "--METRICS_FILE", "-M")
    ref = opt(rest, "--REFERENCE_SEQUENCE", "-R")
    remove_dups = opt(rest, "--REMOVE_DUPLICATES")
    for inp in inputs:
        if not os.path.exists(inp):
            die("picard %s: input missing %s" % (sub, inp))
    if sub == "MergeSamFiles":
        if not output or not inputs:
            die("picard MergeSamFiles: missing output/inputs")
        body = b"".join(read_bytes(x) + b"\n" for x in inputs)
        write(output, b"STUB_MERGED " + body, binary=True)
        record("picard", args, "sub=%s inputs=%s output=%s" % (
            sub, ",".join(os.path.basename(x) for x in inputs), output))
        return
    if sub == "MarkDuplicates":
        if not output or not metrics or not os.path.exists(ref or ""):
            die("picard MarkDuplicates: bad args %r" % args)
        write(output, b"STUB_MARKDUP REMOVE_DUPLICATES=%s INPUT=%s\n" % (
            str(remove_dups).encode(), os.path.basename(inputs[0]).encode()), binary=True)
        write(metrics, "LIBRARY\tUNPAIRED_READS_EXAMINED\tUNPAIRED_READ_DUPLICATES\nstub\t100\t10\n")
        record("picard", args, "sub=%s remove_duplicates=%s inputs=%s output=%s" % (
            sub, remove_dups, ",".join(os.path.basename(x) for x in inputs), output))
        return
    if sub == "CollectMultipleMetrics":
        if not output or not os.path.exists(ref or ""):
            die("picard CollectMultipleMetrics: bad args %r" % args)
        for suffix in (".alignment_summary_metrics", ".quality_distribution_metrics",
                       ".base_distribution_by_cycle_metrics", ".quality_by_cycle_metrics"):
            write(output + suffix, "stub picard metric %s\n" % suffix)
        for suffix in (".quality_distribution.pdf", ".base_distribution_by_cycle.pdf",
                       ".quality_by_cycle.pdf", ".read_length_histogram.pdf"):
            write(output + suffix, "STUB_PDF %s\n" % suffix)
        record("picard", args, "sub=%s inputs=%s output=%s" % (
            sub, ",".join(os.path.basename(x) for x in inputs), output))
        return
    die("picard: unsupported subcommand %s" % sub)


def cmd_bamtools(args):
    if not args or args[0] != "filter":
        die("bamtools: only filter supported, got %r" % args)
    rest = args[1:]
    out = opt(rest, "-out")
    script = opt(rest, "-script")
    if not out or not script or not os.path.exists(script):
        die("bamtools filter: bad args/script %r" % args)
    data = sys.stdin.buffer.read()
    write(out, b"STUB_FILTERED " + data[:120] + b"\n", binary=True)
    record("bamtools", args, "out=%s script=%s" % (out, script))


def cmd_macs2(args):
    if not args or args[0] != "callpeak":
        die("macs2: only callpeak supported, got %r" % args)
    rest = args[1:]
    fail_if_injected("macs2", "callpeak")
    name = opt(rest, "--name", "-n")
    treatment = opt(rest, "--treatment", "-t")
    broad = "--broad" in rest
    gsize = opt(rest, "-g", "--gsize")
    fmt = opt(rest, "--format", "-f")
    if not name or not treatment or not os.path.exists(treatment):
        die("macs2 callpeak: bad args %r" % args)
    if broad:
        rows = ["chr1\t600\t900\t%s_peak_1\t100\t.\t5.0\t10.0\t8.0\t50\n" % name,
                "chr1\t1900\t2200\t%s_peak_2\t80\t.\t4.0\t9.0\t7.0\t60\n" % name]
        write("%s_peaks.broadPeak" % name, "".join(rows))
        write("%s_peaks.gappedPeak" % name, "".join(rows))
    else:
        die("macs2 callpeak: narrow mode reached (must be rejected before macs2)")
    write("%s_peaks.xls" % name, "# stub macs2 xls\nchr\tstart\tend\n")
    record("macs2", args, "name=%s treatment=%s broad=%s gsize=%s format=%s" % (
        name, treatment, broad, gsize, fmt))


def cmd_annotate_peaks(args):
    if len(args) < 3:
        die("annotatePeaks.pl: bad args %r" % args)
    peaks = args[0]
    ref = args[1]
    gtf = opt(args, "-gtf", "--gtf")
    if not os.path.exists(peaks) or not os.path.exists(ref) or not gtf or not os.path.exists(gtf):
        die("annotatePeaks.pl: missing input/ref/gtf %r" % args)
    gtf_text = open(gtf).read()
    sys.stdout.write("PeakID\tChr\tStart\tEnd\tStrand\tAnnotation\tDistance.to.TSS\tNearest.PromoterID\tGTFSource\n")
    for line in open(peaks):
        cols = line.rstrip("\n").split("\t")
        if len(cols) >= 4:
            sys.stdout.write("%s\t%s\t%s\t%s\t%s\tPromoter (<=1kb)\t10\tg1\t%s\n" % (
                cols[3], cols[0], cols[1], cols[2], cols[5] if len(cols) > 5 else "+",
                gtf_text.strip().splitlines()[0] if gtf_text.strip() else ""))
    record("annotatePeaks.pl", args, "peaks=%s gtf=%s" % (peaks, gtf))


def cmd_intersect_bed(args):
    a = opt(args, "-a")
    b = opt(args, "-b")
    if not a or not b or not os.path.exists(a) or not os.path.exists(b):
        die("intersectBed: bad args %r" % args)
    sys.stdout.write("1\n")
    record("intersectBed", args, "a=%s b=%s" % (a, b))


def cmd_bedtools(args):
    if not args:
        die("bedtools: no subcommand")
    sub = args[0]
    rest = args[1:]
    fail_if_injected("bedtools", sub)
    if sub == "genomecov":
        bam = opt(rest, "-ibam")
        if not bam or not os.path.exists(bam):
            die("bedtools genomecov: missing bam %r" % args)
        sys.stdout.write("chr1\t0\t10\t100\nchr1\t10\t20\t50\nchr2\t0\t10\t25\n")
        record("bedtools", args, "sub=genomecov bam=%s pc=%s fs=%s scale=%s" % (
            bam, "-pc" in rest, opt(rest, "-fs"), opt(rest, "-scale")))
        return
    if sub == "sort":
        inp = opt(rest, "-i")
        if not inp or not os.path.exists(inp):
            die("bedtools sort: missing input %r" % args)
        sys.stdout.write(open(inp).read())
        record("bedtools", args, "sub=sort input=%s" % inp)
        return
    die("bedtools: unsupported subcommand %s" % sub)


def read_sizes(path):
    sizes = []
    for line in open(path):
        p = line.split()
        if len(p) >= 2:
            sizes.append((p[0], int(p[1])))
    return sizes


def cmd_sort_bed(args):
    inp = opt(args, "-i")
    genome = opt(args, "-g")
    if not inp or not genome:
        die("sortBed: bad args %r" % args)
    rows = []
    for line in open(inp):
        p = line.rstrip("\n").split("\t")
        if len(p) >= 3:
            rows.append((p[0], int(p[1]), int(p[2]), line.rstrip("\n")))
    rows.sort(key=lambda x: (x[0], x[1], x[2]))
    sys.stdout.write("\n".join(r[3] for r in rows) + ("\n" if rows else ""))
    record("sortBed", args, "rows=%d" % len(rows))


def complement_intervals(intervals, sizes):
    by = {}
    for chrom, start, end in intervals:
        by.setdefault(chrom, []).append((start, end))
    out = []
    for chrom, length in sizes:
        ivs = sorted(by.get(chrom, []))
        pos = 0
        for s, e in ivs:
            if s > pos:
                out.append((chrom, pos, s))
            pos = max(pos, e)
        if pos < length:
            out.append((chrom, pos, length))
    return out


def cmd_complement_bed(args):
    inp = opt(args, "-i")
    genome = opt(args, "-g")
    if not inp or not genome:
        die("complementBed: bad args %r" % args)
    text = sys.stdin.read() if inp == "stdin" else open(inp).read()
    ivs = []
    for line in text.splitlines():
        p = line.split("\t")
        if len(p) >= 3:
            ivs.append((p[0], int(p[1]), int(p[2])))
    sizes = read_sizes(genome)
    out = complement_intervals(ivs, sizes)
    for c, s, e in out:
        sys.stdout.write("%s\t%d\t%d\n" % (c, s, e))
    record("complementBed", args, "in=%s out=%d" % (inp, len(out)))


def cmd_bedgraph_to_bigwig(args):
    if len(args) < 3 or not os.path.exists(args[0]) or not os.path.exists(args[1]):
        die("bedGraphToBigWig: bad args %r" % args)
    body = open(args[0]).read()
    write(args[2], "STUB_BIGWIG\n" + body)
    record("bedGraphToBigWig", args, "out=%s" % args[2])


def cmd_compute_matrix(args):
    out = opt(args, "--outFileName")
    mat = opt(args, "--outFileNameMatrix")
    regions = opt(args, "--regionsFileName")
    scores = opt(args, "--scoreFileName")
    if not out or not mat or not regions or not scores:
        die("computeMatrix: bad args %r" % args)
    if not os.path.exists(regions) or not os.path.exists(scores):
        die("computeMatrix: missing regions/score input %r" % args)
    write(out, "STUB_MATRIX %s %s\n" % (regions, scores))
    write(mat, "0\t0\t0\n")
    record("computeMatrix", args, "out=%s regions=%s" % (out, regions))


def cmd_plot_profile(args):
    mat = opt(args, "--matrixFile")
    out = opt(args, "--outFileName")
    data = opt(args, "--outFileNameData")
    if not mat or not os.path.exists(mat) or not out or not data:
        die("plotProfile: bad args %r" % args)
    write(out, "STUB_PDF plotProfile\n")
    write(data, "sample\tval\nstub\t1\n")
    record("plotProfile", args, "out=%s" % out)


def cmd_plot_heatmap(args):
    mat = opt(args, "--matrixFile")
    out = opt(args, "--outFileName")
    data = opt(args, "--outFileNameMatrix")
    if not mat or not os.path.exists(mat) or not out or not data:
        die("plotHeatmap: bad args %r" % args)
    write(out, "STUB_PDF plotHeatmap\n")
    write(data, "0\t0\n")
    record("plotHeatmap", args, "out=%s" % out)


def cmd_plot_fingerprint(args):
    bams = opt(args, "--bamfiles")
    plot = opt(args, "--plotFile")
    raw = opt(args, "--outRawCounts")
    qc = opt(args, "--outQualityMetrics")
    if not bams or not os.path.exists(bams) or not plot or not raw or not qc:
        die("plotFingerprint: bad args %r" % args)
    write(plot, "STUB_PDF plotFingerprint\n")
    write(raw, "#plotFingerprint --outRawCounts\n")
    write(qc, "sample\tAUC\nstub\t0.9\n")
    record("plotFingerprint", args, "bam=%s extendReads=%s" % (bams, opt(args, "--extendReads")))


def cmd_multiqc(args):
    if not os.path.isfile("multiqc_config.yml"):
        die("multiqc: staged multiqc_config.yml missing")
    write("multiqc_report.html", "<html>stub multiqc</html>\n")
    write("multiqc_data/multiqc_data.json", "{}\n")
    write("multiqc_plots/plot.png", "PNG\n")
    found = []
    for base, dirs, files in os.walk("results"):
        for f in files:
            found.append(os.path.join(base, f))
    if not found:
        die("multiqc: no input files found under results/")
    write("multiqc_data/scanned_files.txt", "\n".join(sorted(found)) + "\n")
    record("multiqc", args, "config_link=%s scanned=%d" % (
        os.path.isfile("multiqc_config.yml"), len(found)))


def cmd_preseq(args):
    out = opt(args, "-output", "--output")
    files = positional(args, ("-output", "--output", "-seed", "-k"))
    inp = files[-1] if files else None
    if not out or not inp or not os.path.exists(inp):
        die("preseq: bad args %r" % args)
    write(out, "TOTAL_READS\tEXPECTED_DISTINCT\n100\t90\n")
    record("preseq", args, "pe=%s out=%s" % ("-pe" in args, out))


def cmd_ataqv(args):
    metrics = opt(args, "--metrics-file")
    peak = opt(args, "--peak-file")
    tss = opt(args, "--tss-file")
    autosomes = opt(args, "--autosomal-reference-file")
    pos = [a for a in args if not a.startswith("-") and a not in (
        metrics, peak, tss, autosomes, opt(args, "--name"),
        opt(args, "--mitochondrial-reference-name"))]
    bam = pos[-1] if pos else None
    if (not metrics or not peak or not tss or not autosomes or not bam
            or not all(os.path.exists(p) for p in (peak, tss, autosomes, bam))):
        die("ataqv: bad or missing inputs %r" % args)
    write(metrics, json.dumps({"name": opt(args, "--name"), "peak_file": peak}) + "\n")
    record("ataqv", args, "metrics=%s" % metrics)


def cmd_mkarv(args):
    out_dir = next((a for a in args if a.endswith("/") and "html" in a), "./html/")
    jsons = [a for a in args if a.endswith(".json")]
    if not jsons:
        die("mkarv: no json inputs")
    for j in jsons:
        if not os.path.exists(j):
            die("mkarv: json missing %s" % j)
    write(os.path.join(out_dir, "index.html"), "STUB_MKARV %d\n" % len(jsons))
    record("mkarv", args, "jsons=%s" % ",".join(os.path.basename(x) for x in jsons))


def cmd_gffread(args):
    out = opt(args, "-o", "--output")
    files = positional(args, ("-o", "--output"))
    inp = files[0] if files else None
    if not out or not inp or not os.path.exists(inp):
        die("gffread: bad args %r" % args)
    write(out, "chr1\tstub\texon\t1\t100\t.\t+\t.\tgene_id \"g1\"; transcript_id \"t1\";\n")
    record("gffread", args, "in=%s out=%s" % (inp, out))


def cmd_featurecounts(args):
    out = opt(args, "-o")
    saf = opt(args, "-a")
    bams = positional(args, ("-o", "-a", "-T", "-F", "-s", "-t", "-g", "--fracOverlap"))
    if not out or not saf or not os.path.exists(saf) or not bams:
        die("featureCounts: bad args %r" % args)
    for b in bams:
        if not os.path.exists(b):
            die("featureCounts: BAM missing %s" % b)
    header = ["Geneid", "Chr", "Start", "End", "Strand", "Length"] + [os.path.basename(b) for b in bams]
    lines = ["\t".join(header)]
    for line in open(saf).read().splitlines()[1:]:
        p = line.split("\t")
        if len(p) >= 4:
            lines.append("\t".join(p[:4] + ["+", "400"] + ["10" for _ in bams]))
    write(out, "\n".join(lines) + "\n")
    write(out + ".summary", "Status\t%s\nAssigned\t%s\n" % (
        "\t".join(os.path.basename(b) for b in bams), "\t".join("10" for _ in bams)))
    record("featureCounts", args, "out=%s bams=%s" % (out, ",".join(os.path.basename(b) for b in bams)))


def cmd_rscript(args):
    script = os.path.basename(args[0]) if args else ""
    rest = args[1:]
    fail_if_injected("Rscript", script)
    if script == "plot_peak_intersect.r":
        inp = opt(rest, "-i", "--input_file")
        out = opt(rest, "-o", "--output_file")
        if not inp or not os.path.exists(inp) or not out:
            die("plot_peak_intersect.r: bad args %r" % args)
        write(out, "STUB_PDF upset\n")
        record("Rscript", args, "script=%s out=%s" % (script, out))
        return
    if script == "plot_macs2_qc.r":
        incsv = opt(rest, "-i", "--peak_files") or ""
        sids = opt(rest, "-s", "--sample_ids") or ""
        outdir = opt(rest, "-o", "--outdir") or "./"
        prefix = opt(rest, "-p", "--outprefix") or "macs2_peakqc"
        for item in [x for x in incsv.split(",") if x]:
            if not os.path.exists(item):
                die("plot_macs2_qc.r: missing peak %s" % item)
        write(os.path.join(outdir, prefix + ".summary.txt"),
              "sample\tnum_peaks\n" + "".join("%s\t2\n" % s for s in sids.split(",") if s))
        write(os.path.join(outdir, prefix + ".plots.pdf"), "STUB_PDF macs2qc\n")
        record("Rscript", args, "script=%s samples=%s" % (script, sids))
        return
    if script == "plot_homer_annotatepeaks.r":
        incsv = opt(rest, "-i", "--homer_files") or ""
        sids = opt(rest, "-s", "--sample_ids") or ""
        outdir = opt(rest, "-o", "--outdir") or "./"
        prefix = opt(rest, "-p", "--outprefix") or "homer_annotation"
        for item in [x for x in incsv.split(",") if x]:
            if not os.path.exists(item):
                die("plot_homer_annotatepeaks.r: missing annotation %s" % item)
        write(os.path.join(outdir, prefix + ".summary.txt"),
              "sample\tfeature\tn\n" + "".join("%s\tPromoter\t1\n" % s for s in sids.split(",") if s))
        write(os.path.join(outdir, prefix + ".plots.pdf"), "STUB_PDF homerqc\n")
        record("Rscript", args, "script=%s samples=%s" % (script, sids))
        return
    if script == "deseq2_qc.r":
        counts = opt(rest, "--count_file")
        outdir = opt(rest, "--outdir") or "./"
        prefix = opt(rest, "--outprefix") or "deseq2"
        if not counts or not os.path.exists(counts):
            die("deseq2_qc.r: missing counts %r" % args)
        header = open(counts).readline().rstrip("\n").split("\t")
        samples = header[6:]
        if len(samples) < 2:
            die("deseq2_qc.r: need >=2 samples, got %r" % samples)
        for suffix in (".dds.RData", ".rds", ".plots.pdf"):
            write(os.path.join(outdir, prefix + suffix), "STUB %s\n" % suffix)
        write(os.path.join(outdir, prefix + ".pca.vals.txt"),
              "sample\tPC1\tPC2\n" + "".join("%s\t1\t2\n" % s for s in samples))
        write(os.path.join(outdir, prefix + ".sample.dists.txt"),
              "sample\t%s\n" % "\t".join(samples) + "".join("%s\t0\n" % s for s in samples))
        write(os.path.join(outdir, "R_sessionInfo.log"), "R version stub\n")
        record("Rscript", args, "script=%s samples=%s" % (script, ",".join(samples)))
        return
    die("Rscript: unsupported script %r (%r)" % (script, args))


def cmd_python3(args):
    if args and args[0].endswith("scripts/bampe_rm_orphan.py"):
        if empty_if_injected("python3", "bampe_rm_orphan", args):
            return
        rest = args[1:]
        pos = [a for a in rest if not a.startswith("-")]
        if len(pos) < 2 or not os.path.exists(pos[0]):
            die("bampe_rm_orphan.py: bad args %r" % args)
        write(pos[1], read_bytes(pos[0]) + b"\nORPHAN_REMOVED\n", binary=True)
        record("python3", args, "script=bampe_rm_orphan.py out=%s" % pos[1])
        return
    os.execv(sys.executable, [sys.executable] + args)


def cmd_star(args):
    gdir = opt(args, "--genomeDir")
    reads = opt(args, "--readFilesIn")
    prefix = opt(args, "--outFileNamePrefix") or ""
    if not gdir or not reads or not os.path.exists(reads):
        die("STAR: bad args %r" % args)
    for f in ("Genome", "SA", "SAindex"):
        if not os.path.exists(os.path.join(gdir, f)):
            die("STAR: missing index file %s" % f)
    write(prefix + "Aligned.out.bam", b"STUB_STAR_BAM\n", binary=True)
    for suffix in ("Log.final.out", "Log.out", "Log.progress.out"):
        write(prefix + suffix, "STUB_STAR_LOG %s\n" % suffix)
    record("STAR", args, "reads=%s genomeDir=%s" % (reads, gdir))


def cmd_bowtie2(args):
    idx = opt(args, "-x")
    reads = opt(args, "-U")
    if not idx or not reads or not os.path.exists(reads):
        die("bowtie2: bad args %r" % args)
    for suffix in ("1.bt2", "2.bt2", "3.bt2", "4.bt2", "rev.1.bt2", "rev.2.bt2"):
        if not os.path.exists(idx + "." + suffix):
            die("bowtie2: missing index %s.%s" % (idx, suffix))
    sys.stdout.write("@HD\tVN:1.6\nread1\t0\tchr1\t1\t60\t50M\t*\t0\t0\t%s\t%s\n" % ("A" * 50, "I" * 50))
    sys.stderr.write("stub bowtie2 summary\n")
    record("bowtie2", args, "reads=%s index=%s" % (reads, idx))


def cmd_chromap(args):
    if "-i" in args:
        ref = opt(args, "-r")
        out = opt(args, "-o")
        if not ref or not out or not os.path.exists(ref):
            die("chromap -i: bad args %r" % args)
        write(out, "STUB_CHROMAP_INDEX %s\n" % ref)
        record("chromap", args, "sub=index out=%s" % out)
        return
    idx = opt(args, "-x")
    ref = opt(args, "-r")
    reads = opt(args, "-1")
    out = opt(args, "-o")
    if not idx or not ref or not reads or not out or not os.path.exists(reads) or not os.path.exists(idx):
        die("chromap: bad args %r" % args)
    write(out, "@HD\tVN:1.6\nread1\t0\tchr1\t1\t60\t50M\t*\t0\t0\t%s\t%s\n" % ("A" * 50, "I" * 50))
    record("chromap", args, "reads=%s index=%s" % (reads, idx))


def cmd_unique_kmers(args):
    report = opt(args, "-R")
    files = positional(args, ("-R", "-k"))
    ref = files[-1] if files else None
    if not report or not ref or not os.path.exists(ref):
        die("unique-kmers.py: missing -R/reference %r" % args)
    write(report, "number: 1234567\n")
    record("unique-kmers.py", args, "report=%s" % report)



def cmd_merge_bed(args):
    cols = []
    if "-c" in args:
        cols = [int(x) - 1 for x in args[args.index("-c") + 1].split(",")]
    rows = [line.rstrip("\n").split("\t") for line in sys.stdin if line.strip()]
    by = {}
    for r in rows:
        if len(r) >= 3:
            by.setdefault(r[0], []).append(r)
    merged = []
    for chrom, rs in by.items():
        rs.sort(key=lambda r: (int(r[1]), int(r[2])))
        cur = None
        group = []
        for r in rs:
            s, e = int(r[1]), int(r[2])
            if cur is None or s > cur[1]:
                if cur:
                    merged.append((chrom, cur[0], cur[1], group))
                cur = [s, e]
                group = [r]
            else:
                cur[1] = max(cur[1], e)
                group.append(r)
        if cur:
            merged.append((chrom, cur[0], cur[1], group))
    for chrom, s, e, group in merged:
        fields = [chrom, str(s), str(e)]
        for c in cols:
            fields.append(",".join(r[c] if c < len(r) else "." for r in group))
        sys.stdout.write("\t".join(fields) + "\n")
    record("mergeBed", args, "merged=%d" % len(merged))


DISPATCH = {
    "fastqc": cmd_fastqc,
    "trim_galore": cmd_trim_galore,
    "bwa": cmd_bwa,
    "samtools": cmd_samtools,
    "picard": cmd_picard,
    "bamtools": cmd_bamtools,
    "macs2": cmd_macs2,
    "annotatePeaks.pl": cmd_annotate_peaks,
    "intersectBed": cmd_intersect_bed,
    "bedtools": cmd_bedtools,
    "sortBed": cmd_sort_bed,
    "mergeBed": cmd_merge_bed,
    "complementBed": cmd_complement_bed,
    "bedGraphToBigWig": cmd_bedgraph_to_bigwig,
    "computeMatrix": cmd_compute_matrix,
    "plotProfile": cmd_plot_profile,
    "plotHeatmap": cmd_plot_heatmap,
    "plotFingerprint": cmd_plot_fingerprint,
    "multiqc": cmd_multiqc,
    "preseq": cmd_preseq,
    "ataqv": cmd_ataqv,
    "mkarv": cmd_mkarv,
    "gffread": cmd_gffread,
    "featureCounts": cmd_featurecounts,
    "Rscript": cmd_rscript,
    "python3": cmd_python3,
    "python": cmd_python3,
    "STAR": cmd_star,
    "bowtie2": cmd_bowtie2,
    "chromap": cmd_chromap,
    "unique-kmers.py": cmd_unique_kmers,
}


def main():
    if len(sys.argv) < 2:
        die("usage: stub_tools.py <tool> [args...]")
    tool = sys.argv[1]
    args = sys.argv[2:]
    fn = DISPATCH.get(tool)
    if fn is None:
        die("no stub for tool %r" % tool)
    fail_if_injected(tool, "", args)
    fn(args)


if __name__ == "__main__":
    main()
