#!/usr/bin/env python3
"""Offline contract checks for the oxo-flow-atacseq port.

Runs without network access or a TOML library (host python3.6 compatible):
  * every rule shell enables fail-closed strict mode (set -euo pipefail)
    and the pipeline/validation guards stay in place on the default path,
    alternative aligners, and the mito_filter branch;
  * metadata.json scope == the resolved workflow's rule names, rule_count
    matches, and the metadata schema fields/values are valid;
  * the default config leaves the gated branches off, and README/metadata
    truthfully state the live-verified scope and branch gates;
  * the MultiQC 1.13 plotFingerprint search-pattern compatibility shim is
    present (raw counts only; qcmetrics keeps the default content parser)
    and the multiqc rule still fails closed on a missing report.
"""
import fnmatch
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN = "main.oxoflow"
MODULE_NAMES = [
    "aligners", "consensus", "mito_filter", "paired", "qc_extra", "reference",
]
DEFAULT_RULES = [
    "fastqc", "trimgalore", "bwa_mem", "samtools_sort_stats",
    "picard_mergesamfiles", "picard_markduplicates", "bamtools_filter",
    "macs2_callpeak", "homer_annotatepeaks", "frip_score",
    "bedtools_genomecov", "ucsc_bedgraphtobigwig", "deeptools_plots",
    "plotfingerprint", "multiqc",
]
GATES_OFF_BY_DEFAULT = [
    "skip_ataqv", "skip_picard_metrics", "skip_igv",
    "skip_consensus_peaks", "skip_peak_qc", "skip_preseq", "skip_deseq2_qc",
]
RATINGS = ("live-verified", "verified", "dry-run-verified", "community")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
TAG_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

errors = []


def check(cond, msg):
    if not cond:
        errors.append(msg)


def read(path):
    with open(os.path.join(ROOT, path), "r", encoding="utf-8") as handle:
        return handle.read()


def parse_sp_config(text):
    """Parse the simple `sp: <module>: fn: <glob>` map without PyYAML."""
    sp = {}
    in_sp = False
    current = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped == "sp:":
            in_sp = True
            continue
        if not in_sp:
            continue
        if not line.startswith(" "):
            if stripped and not stripped.startswith("#"):
                break
            continue
        if not stripped or stripped.startswith("#"):
            continue
        key_m = re.match(r"^  ([^\s#][^:]*):\s*$", line)
        if key_m:
            current = key_m.group(1).strip()
            sp[current] = {}
            continue
        if current:
            fn_m = re.match(r'^    fn:\s*"([^"]*)"\s*$', line)
            if fn_m:
                sp[current]["fn"] = fn_m.group(1)
    return sp


def strip_comment(line):
    """Drop a trailing # comment while respecting simple quoted strings."""
    out = []
    quote = None
    escaped = False
    for ch in line:
        if escaped:
            out.append(ch)
            escaped = False
            continue
        if ch == "\\" and quote == '"':
            out.append(ch)
            escaped = True
            continue
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            continue
        if ch == "#":
            break
        out.append(ch)
    return "".join(out)


def parse_scalar(raw):
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        return raw[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if raw == "true":
        return True
    if raw == "false":
        return False
    if re.match(r"^-?\d+$", raw):
        return int(raw)
    if re.match(r"^-?\d+\.\d+$", raw):
        return float(raw)
    return raw


def parse_config(text):
    config = {}
    in_config = False
    for line in text.splitlines():
        if line.strip() == "[config]":
            in_config = True
            continue
        if in_config and line.lstrip().startswith("["):
            break
        if not in_config:
            continue
        clean = strip_comment(line).strip()
        if not clean or "=" not in clean:
            continue
        key, value = clean.split("=", 1)
        key = key.strip()
        if re.match(r"^[A-Za-z0-9_]+$", key):
            config[key] = parse_scalar(value)
    return config


def parse_rules(text):
    """Return [{name, shell, when}] for the [[rules]] blocks of one file."""
    markers = [m.start() for m in re.finditer(r"(?m)^\[\[rules\]\]\s*$", text)]
    rules = []
    for index, start in enumerate(markers):
        end = markers[index + 1] if index + 1 < len(markers) else len(text)
        block = text[start:end]
        name_m = re.search(r'(?m)^\s*name\s*=\s*"([^"]+)"', block)
        shell_m = re.search(r'(?ms)^\s*shell\s*=\s*"""(.*?)"""', block)
        when_m = re.search(r'(?m)^\s*when\s*=\s*"([^"]*)"', block)
        if not name_m or not shell_m:
            errors.append("unparseable [[rules]] block in workflow")
            continue
        rules.append({
            "name": name_m.group(1),
            "shell": shell_m.group(1),
            "when": when_m.group(1) if when_m else None,
            "block": block,
        })
    return rules


def parse_outputs(block):
    """Return the declared output strings from one [[rules]] block."""
    outputs = []
    for match in re.finditer(r'(?ms)^output\s*=\s*\[(.*?)\]', block):
        outputs.extend(re.findall(r'"([^"]+)"', match.group(1)))
    return outputs


def readme_section(text, start, end):
    """Return the README slice between two markers (empty if start missing)."""
    i = text.find(start)
    if i < 0:
        return ""
    i += len(start)
    j = text.find(end, i)
    return text[i:] if j < 0 else text[i:j]


def config_row(readme, key):
    prefix = "| `%s` |" % key
    for line in readme.splitlines():
        if line.startswith(prefix):
            return line
    return ""


def parse_includes(text):
    return re.findall(
        r'(?ms)^\[\[include\]\]\s*$.*?^\s*path\s*=\s*"([^"]+)"', text)


def first_command(shell):
    for line in shell.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            return stripped
    return ""


def main():
    main_text = read(MAIN)
    config = parse_config(main_text)
    includes = parse_includes(main_text)
    expected_includes = ["modules/%s.oxoflow" % name for name in MODULE_NAMES]
    check(sorted(includes) == sorted(expected_includes),
          "main.oxoflow includes changed: %r" % (includes,))

    all_rules = parse_rules(main_text)
    main_names = [r["name"] for r in all_rules]
    for include in includes:
        check(os.path.isfile(os.path.join(ROOT, include)),
              "included module missing: %s" % include)
        if os.path.isfile(os.path.join(ROOT, include)):
            all_rules.extend(parse_rules(read(include)))

    names = [r["name"] for r in all_rules]
    by_name = {}
    for rule in all_rules:
        check(rule["name"] not in by_name,
              "duplicate rule name: %s" % rule["name"])
        by_name[rule["name"]] = rule

    check(len(all_rules) == 53, "expected 53 rules, found %d" % len(all_rules))
    for name in names:
        check(bool(NAME_RE.match(name)), "rule name not snake_case: %s" % name)
    for name in DEFAULT_RULES:
        check(name in main_names,
              "default-path rule missing from main.oxoflow: %s" % name)
    check(len(DEFAULT_RULES) == 15, "default rule list must have 15 entries")

    # Finding 1 + 2: strict mode on every rule shell, and fail-closed guards
    # where a pipeline/redirect could previously mask a failure.
    for rule in all_rules:
        check(first_command(rule["shell"]) == "set -euo pipefail",
              "%s: shell must start with 'set -euo pipefail'" % rule["name"])
        check("set -euo pipefail" in rule["shell"],
              "%s: shell missing strict mode" % rule["name"])

    guards = {
        "bwa_mem": [
            "| samtools view", '[ "{config.skip_trimming}" = "true" ]',
            'selected reads missing/empty', 'for ext in amb ann bwt pac sa',
            '[ -s "${BWA_INDEX}.${ext}" ]', 'RG="@RG', '-R "$RG"',
            "[ -s {config.out_dir}/bwa/library/{sample}.Lb.bam ]",
        ],
        "bwa_mem_pe": [
            "| samtools view", '[ "{config.skip_trimming}" = "true" ]',
            'selected R1 missing/empty', 'for ext in amb ann bwt pac sa',
            'RG="@RG', '-R "$RG"',
            "[ -s {config.out_dir}/bwa/library/{sample}.Lb.bam ]",
        ],
        "bamtools_filter": [
            "| bamtools filter", 'include-regions BED missing/empty',
            'config.keep_dups', 'config.keep_multi_map',
            "[ -s {config.out_dir}/bwa/merged_library/{sample}.mLb.clN.sorted.bam ]",
        ],
        "bamtools_filter_pe": [
            "| bamtools filter", 'include-regions BED missing/empty',
            'config.keep_dups', 'config.keep_multi_map',
            "[ -s {config.out_dir}/bwa/merged_library/{sample}.mLb.flT.sorted.bam ]",
        ],
        "bowtie2_align": [
            "| samtools view", '[ "{config.skip_trimming}" = "true" ]',
            'selected reads missing/empty', 'missing index file',
            "[ -s {config.out_dir}/bwa/library/{sample}.Lb.bam ]",
        ],
        "config_path_guard": [
            "scripts/check_path_collisions.py", "--fai", "--chrom-sizes",
            "--chromap-index", "config.prepare_reference",
        ],
        "chromap_index": [
            "mktemp -d", "chromap -i", "failed to publish",
            "chromap_index must differ from reference",
        ],
        "chromap_align": [
            '[ "{config.skip_trimming}" = "true" ]', 'selected reads missing/empty',
            '[ -n "{config.chromap_index}" ]', 'chromap index missing/empty',
            "mktemp -d", "alt::chromap_index",
            "[ -s {config.out_dir}/bwa/library/{sample}.Lb.bam ]",
        ],
        "star_align": [
            '[ "{config.skip_trimming}" = "true" ]', 'selected reads missing/empty',
            'missing STAR index component',
            "[ -s {config.out_dir}/bwa/library/{sample}.Lb.bam ]",
        ],
        "macs2_callpeak": [
            'narrow_peak=true is not supported', 'missing khmer genome-size estimate',
            "--broad", "--broad-cutoff", 'FORMAT="BAM"', 'FORMAT="BAMPE"',
            "--format $FORMAT",
        ],
        "macs2_consensus": [
            "PEAK_FILES=$(printf", "{input} | sort",
            "requires >= 2 sample peak files",
            "peak file missing/empty", "boolean matrix not produced",
        ],
        "samtools_sort_stats": [
            "mktemp -d", 'rm -f {output[0]}', '-T "$SCRATCH/sort"',
            "empty sorted BAM", "empty stats", "empty flagstat", "empty idxstats",
        ],
        "pe_name_sort_remove_orphans": [
            "mktemp -d", 'rm -f {output[0]}', '-T "$SCRATCH/name_sort"',
            '-T "$SCRATCH/coord_sort"', "empty name-sorted BAM",
            "empty orphan-removed BAM", "empty stats", "empty flagstat", "empty idxstats",
        ],
        "custom_getchromsizes": [
            "mktemp -d", 'ln -s "$REF" "$SCRATCH/genome.fa"',
            'samtools faidx "$SCRATCH/genome.fa"', "empty chrom sizes",
        ],
        "subread_featurecounts": [
            "for path in {input}", "expected $EXPECTED sample BAMs",
            "duplicate sample BAMs", "counts table not produced",
        ],
        "igv": [
            'skip_merge_replicates}" != "true"',
            'skip_consensus_peaks}" != "true"',
            'consensus BED missing/empty despite skip_consensus_peaks=false',
            "no tracks collected",
        ],
        "untar_bwa_index": [
            "mktemp -d", "expected exactly one .amb",
            "archive missing BWA index component",
            "canonical output missing after extract",
        ],
        "merge_replicates": [
            "*.mLb.clN.sorted.bam)", "no per-replicate BAMs",
            "MergeSamFiles", "MarkDuplicates", "--REMOVE_DUPLICATES true",
            "cleanup_merge_tmp", "MarkDuplicates.metrics.txt",
        ],
        "homer_annotatepeaks": [
            '[ -s "$GTF" ]', 'GTF missing/empty', '-gtf "$GTF"',
        ],
        "homer_annotatepeaks_gff": [
            '{config.out_dir}/genome/index/ref.gtf', '[ -s "$GTF" ]',
            '-gtf "$GTF"',
        ],
        "homer_annotatepeaks_consensus": [
            '[ -s "$GTF" ]', 'GTF missing/empty', '-gtf "$GTF"',
        ],
        "homer_annotatepeaks_consensus_gff": [
            '{config.out_dir}/genome/index/ref.gtf', '[ -s "$GTF" ]',
            '-gtf "$GTF"',
        ],
        "bedtools_genomecov": [
            '[ -n "$SCALE_FACTOR" ]', '[ -s "$SCRATCH/tmp.bg" ]',
        ],
        "bedtools_genomecov_pe": [
            '[ -n "$SCALE_FACTOR" ]', '[ -s "$SCRATCH/tmp.bg" ]',
        ],
        "frip_score": ["[ -s {output[0]} ]"],
        "ucsc_bedgraphtobigwig": ["[ -s {output[0]} ]"],
        "multiqc": [
            '[ -s "$MQ_TMP/multiqc_report.html" ]',
            '[ -s "$MQ_TMP/multiqc_report.html" ] ||',
            'if [ -d "$MQ_TMP/multiqc_plots" ]',
            'ln -sfn "$MQ_OUT" "$MQ_TMP/results"',
            '( cd "{config.out_dir}/multiqc" && rm -rf multiqc_data multiqc_plots )',
            "refusing unsafe config.out_dir",
            "cleanup_multiqc_tmp",
        ],
        "multiqc_pe": [
            '[ -s "$MQ_TMP/multiqc_report.html" ]',
            '[ -s "$MQ_TMP/multiqc_report.html" ] ||',
            'if [ -d "$MQ_TMP/multiqc_plots" ]',
            'ln -sfn "$MQ_OUT" "$MQ_TMP/results"',
            '( cd "{config.out_dir}/multiqc" && rm -rf multiqc_data multiqc_plots )',
            "refusing unsafe config.out_dir",
            "cleanup_multiqc_tmp",
        ],
        "genome_blacklist_regions": [
            "| complementBed", "TMP_BED=", "TMP_OUT=",
            "trap 'rm -f", '[ -s "$TMP_BED" ]', '[ -s "$TMP_OUT" ]',
            "exit 1",
        ],
    }
    for name, fragments in guards.items():
        rule = by_name.get(name)
        if rule is None:
            errors.append("guard target rule missing: %s" % name)
            continue
        for fragment in fragments:
            check(fragment in rule["shell"],
                  "%s: missing expected guard %r" % (name, fragment))

    guard_rule = by_name.get("config_path_guard", {})
    guard_header = guard_rule.get("block", "").split("shell =")[0]
    check(not re.search(r'(?m)^\s*output\s*=', guard_header),
          "config_path_guard must declare no output so failure rollback cannot move colliding paths")
    guard_when = guard_rule.get("when") or ""
    check("config.prepare_reference" in guard_when and "config.aligner == 'chromap'" in guard_when,
          "config_path_guard must be gated on both risky branches")
    for name in ("bwa_index", "chromap_index", "chromap_align",
                 "custom_getchromsizes"):
        block = by_name.get(name, {}).get("block", "")
        check('depends_on' in block and '"ref::config_path_guard"' in block,
              "%s must depend on ref::config_path_guard" % name)

    for name in ("multiqc", "multiqc_pe"):
        if name in by_name:
            shell = by_name[name]["shell"]
            check("[ -d multiqc_plots ] && mv" not in shell,
                  "%s: '&& mv' at end is not fail-safe under set -e" % name)
            check("|| true" not in shell,
                  "%s: strict mode must not mask a MultiQC failure" % name)
            check('[ -s "$MQ_TMP/multiqc_report.html" ] ||' in shell,
                  "%s: missing fail-closed report validation" % name)
            check("rm -rf {config.out_dir}" not in shell and
                  'rm -rf "{config.out_dir}' not in shell,
                  "%s: absolute recursive rm trips engine E011 outside workdir" % name)
            check("cd {config.out_dir}/multiqc" not in shell,
                  "%s: unquoted cd path breaks out_dir paths with spaces" % name)

    # Absolute out_dir support: every input_groups pattern that expands
    # config.out_dir starts with the zero-width `**/` glob so the engine's
    # absolute-pattern producer matching keeps the rules in the plan.
    for rel in [MAIN] + ["modules/%s.oxoflow" % m for m in MODULE_NAMES]:
        for line in read(rel).splitlines():
            if ("pattern =" in line and "group_by" in line
                    and "{config.out_dir}" in line):
                check('pattern = "**/{config.out_dir}' in line,
                      "%s: input_groups pattern lacks zero-width **/ prefix: %s"
                      % (rel, line.strip()))

    # MACS2 clears its stale declared peaks before any early-exit validation.
    macs_shell = by_name.get("macs2_callpeak", {}).get("shell", "")
    macs_rm = macs_shell.find("rm -f {config.out_dir}/bwa/merged_library/macs2/broad_peak/{sample}.mLb.clN_peaks.broadPeak")
    check(macs_rm >= 0, "macs2_callpeak: missing stale peak clearing")
    for guard in ('if [ "{config.narrow_peak}" = "true" ]',
                  '[ -s {config.out_dir}/genome/kmers.txt ]'):
        idx = macs_shell.find(guard)
        check(idx >= 0 and macs_rm < idx,
              "macs2_callpeak: stale clearing must precede %r" % guard)

    # Concurrency + stale raw_dir: fastqc/trimgalore (SE and PE) share
    # workdir symlinks and run concurrently through the atomic staging helper
    # (replaces stale symlinks, refuses foreign files, fails closed on an
    # unresolved target).
    staging = {
        "fastqc": ["{sample}.fastq.gz"],
        "trimgalore": ["{sample}.fastq.gz"],
        "fastqc_pe": ["{sample}_1.fastq.gz", "{sample}_2.fastq.gz"],
        "trimgalore_pe": ["{sample}_1.fastq.gz", "{sample}_2.fastq.gz"],
    }
    for rule in all_rules:
        check(re.search(r"&&\s*ln -s\b", rule["shell"]) is None,
              "%s: '&& ln -s' is fatal under set -e on an EEXIST race" %
              rule["name"])
    helper = read("scripts/stage_input_link.sh")
    for fragment in ('[ -L "$link" ]', "readlink", 'mv -f "$tmp" "$link"',
                     "refusing to replace non-symlink", "does not resolve to a file"):
        check(fragment in helper,
              "stage_input_link.sh missing contract fragment %r" % fragment)
    for name, links in staging.items():
        rule = by_name.get(name)
        if rule is None:
            errors.append("staging rule missing: %s" % name)
            continue
        shell = rule["shell"]
        check(". scripts/stage_input_link.sh" in shell,
              "%s: does not source stage_input_link.sh" % name)
        check(shell.count("stage_input_link ") >= len(links),
              "%s: expected %d stage_input_link calls" % (name, len(links)))
        for link in links:
            check('stage_input_link "%s"' % link in shell,
                  "%s: missing stage_input_link for %s" % (name, link))
        check("if [ ! -f %s ]" % links[0] not in shell,
              "%s: stale-safe staging must not reuse the old [ ! -f ] idiom" % name)

    mito = by_name.get("genome_blacklist_regions")
    if mito:
        check("config.raw_blacklist" in (mito["when"] or ""),
              "mito rule must stay gated on raw_blacklist")
        check("config.mito_name" in (mito["when"] or ""),
              "mito rule must stay gated on mito_name")
        check("[ -s \"$TMP_BED\" ] ||" in mito["shell"] and
              "[ -s \"$TMP_OUT\" ] ||" in mito["shell"],
              "mito rule must fail closed on empty include-regions BED")

    # Skip-flag / DAG / branch contracts (audit A live-test findings).
    for name in ("bamtools_filter", "bamtools_filter_pe"):
        block = by_name.get(name, {}).get("block", "")
        check('depends_on' in block and 'mito::genome_blacklist_regions' in block,
              "%s must depend on mito::genome_blacklist_regions" % name)
    for name, forbidden in {
        "multiqc": ["fastqc/zips", "trimgalore/logs", "plotprofile",
                    "plotfingerprint", "annotatePeaks.txt", "preseq",
                    "ataqv", "pca.vals", "merged_samples"],
        "multiqc_pe": ["fastqc/zips", "trimgalore/logs", "plotprofile",
                       "plotfingerprint", "annotatePeaks.txt", "preseq",
                       "ataqv", "pca.vals", "CollectMultipleMetrics",
                       "merged_samples"],
    }.items():
        rule = by_name.get(name, {})
        block = rule.get("block", "")
        patterns = "\n".join(
            line for line in block.splitlines()
            if line.strip().startswith("{ pattern"))
        for needle in forbidden:
            check(needle not in patterns,
                  "%s must not unconditionally declare conditional input %r" %
                  (name, needle))
        check('depends_on' in block,
              "%s must order conditional producers via depends_on" % name)
        for dep in ("deeptools_plots", "plotfingerprint", "qce::preseq_lcextrap",
                    "cons::macs2_consensus"):
            check(dep in block, "%s depends_on missing %s" % (name, dep))
    igv_block = by_name.get("igv", {}).get("block", "")
    check("consensus_peaks.mLb.clN.bed" not in igv_block.split("shell =")[0],
          "igv must not declare the consensus BED as a fanned input")
    check("consensus_peaks.mLb.clN.bed" in igv_block,
          "igv shell must handle the consensus BED conditionally")
    check('depends_on' in igv_block and 'cons::macs2_consensus' in igv_block,
          "igv must depend on cons::macs2_consensus")
    mc_block = by_name.get("macs2_consensus", {}).get("block", "")
    check("ls {config.out_dir}" not in mc_block,
          "macs2_consensus must not glob peaks on disk")
    check("config.samples_list" in mc_block,
          "macs2_consensus must expand config.samples_list")
    fc_block = by_name.get("subread_featurecounts", {}).get("block", "")
    check("BAMS=$(ls *.mLb.clN.sorted.bam" not in fc_block,
          "subread_featurecounts must not glob BAMs")
    check("config.samples_list" in fc_block and "for path in {input}" in fc_block,
          "subread_featurecounts must drive membership from declared inputs/config")
    # HOMER complementary GTF / GFFREAD twins.
    for base, gff in (("homer_annotatepeaks", "homer_annotatepeaks_gff"),
                      ("homer_annotatepeaks_consensus",
                       "homer_annotatepeaks_consensus_gff")):
        b = by_name.get(base, {})
        g = by_name.get(gff, {})
        check(bool(b) and bool(g), "HOMER GTF/GFF twins missing: %s / %s" % (base, gff))
        if b and g:
            check("config.gtf != ''" in (b.get("when") or ""),
                  "%s must gate on non-empty config.gtf" % base)
            check("config.gtf == ''" in (g.get("when") or "") and
                  "config.gff != ''" in (g.get("when") or ""),
                  "%s must gate on empty gtf + non-empty gff" % gff)
            check("{config.out_dir}/genome/index/ref.gtf" in g["block"],
                  "%s must declare ref.gtf input" % gff)
            check("ref::gffread" in g["block"],
                  "%s must depend on ref::gffread" % gff)
    # BWA index tar contract: canonical extracted prefix + declared inputs.
    untar = by_name.get("untar_bwa_index", {})
    for ext in ("amb", "ann", "bwt", "pac", "sa"):
        check("{config.out_dir}/genome/index/bwa/index.fa.%s" % ext in untar.get("block", ""),
              "untar_bwa_index must declare canonical index.fa.%s" % ext)
        check("{config.out_dir}/genome/index/bwa/index.fa.%s" % ext in by_name.get("bwa_mem", {}).get("block", ""),
              "bwa_mem must declare canonical tar index.fa.%s input" % ext)
    for name in ("bwa_mem", "bwa_mem_pe"):
        block = by_name.get(name, {}).get("block", "")
        check('optional = "any"' in block,
              "%s must use alternative-input optional='any'" % name)
        check("config.bwa_index_src" in block, "%s must select tar prefix" % name)
    for name in ("bowtie2_align", "chromap_align", "star_align"):
        block = by_name.get(name, {}).get("block", "")
        check('optional = "any"' in block and "skip_trimming" in block,
              "%s must select raw/trimmed FASTQ when skip_trimming" % name)

    # Environment pins: every direct dependency pinned; RP/Bioc era pins present.
    env_dir = os.path.join(ROOT, "envs")
    for fname in sorted(os.listdir(env_dir)):
        if not fname.endswith(".yaml") or fname.startswith("."):
            continue
        lines = read(os.path.join("envs", fname)).splitlines()
        in_deps = False
        for line in lines:
            stripped = line.strip()
            if stripped == "dependencies:":
                in_deps = True
                continue
            if in_deps and line and not line.startswith(" "):
                in_deps = False
            if in_deps and stripped.startswith("- "):
                pkg = stripped[2:].strip()
                check("=" in pkg, "envs/%s has unpinned dependency %r" % (fname, pkg))
    deseq2 = read("envs/deseq2.yaml")
    for pin in ("r-base=4.1.3", "bioconductor-deseq2=1.34.0",
                "r-ggplot2=3.3.6", "r-optparse=1.7.1",
                "r-pheatmap=1.0.12", "r-rcolorbrewer=1.1_2"):
        check(pin in deseq2, "envs/deseq2.yaml missing pin %s" % pin)
    rqc = read("envs/r-macs2-qc.yaml")
    for pin in ("r-base=4.1.3", "r-ggplot2=3.3.6", "r-optparse=1.7.1",
                "r-reshape2=1.4.4", "r-scales=1.1.1"):
        check(pin in rqc, "envs/r-macs2-qc.yaml missing pin %s" % pin)
    cons = read("envs/macs2-consensus.yaml")
    for pin in ("r-base=4.1.3", "r-optparse=1.7.1", "r-upsetr=1.4.0"):
        check(pin in cons, "envs/macs2-consensus.yaml missing pin %s" % pin)

    # Merge-scope cleanup/gate contract (stale merged pseudo-samples).
    ms = read("scripts/merge_scope.sh")
    for frag in ("allowed=", ".oxo-flow/merge_scope", "scope_dir=",
                 "find \"$out_dir\"", 'key="${base%%.mLb.*}"',
                 "*.FRiP.txt", "*.ataqv.json", 'rm -f -- "$f"',
                 '! -path "*/consensus/*"', "skip_merge_replicates"):
        if frag == "skip_merge_replicates":
            continue
        check(frag in ms, "scripts/merge_scope.sh missing %r" % frag)
    sts = by_name.get("samtools_sort_stats", {}).get("block", "")
    for frag in (". scripts/merge_scope.sh", "merge_scope_prepare",
                 "{config.samples_list}", "{config.merged_samples}",
                 "{config.skip_merge_replicates}"):
        check(frag in sts, "samtools_sort_stats missing merge-scope call %r" % frag)
    merged_consumers = [
        "merge_replicates", "macs2_callpeak", "homer_annotatepeaks",
        "homer_annotatepeaks_gff", "frip_score", "bedtools_genomecov",
        "ucsc_bedgraphtobigwig", "deeptools_plots", "plotfingerprint",
        "multiqc_custom_peaks", "bedtools_genomecov_pe", "plotfingerprint_pe",
    ]
    for name in merged_consumers:
        block = by_name.get(name, {}).get("block", "")
        if not block:
            check(False, "merge-scope consumer missing: %s" % name)
            continue
        check("samtools_sort_stats" in block,
              "%s must depend on samtools_sort_stats for merge-scope cleanup" % name)
        check('wc_lines(\\".oxo-flow/merge_scope/{sample}.ok\\") > 0' in block,
              "%s must gate on the merge-scope marker" % name)
    for name in ("bwa_mem", "bwa_mem_pe"):
        block = by_name.get(name, {}).get("block", "")
        check("-R '@RG" not in block and "'@RG" not in block,
              "%s still single-quotes the BWA read group (SM would stay literal)" % name)
        check('RG="@RG' in block and '-R "$RG"' in block,
              "%s must expand SM through a double-quoted RG variable" % name)

    # Engine compatibility floor + released-feature wording.
    readme_text = read("README.md")
    meta_text = read("metadata.json")
    for label, text in (("README", readme_text), ("metadata", meta_text)):
        for stale in ("0.12.0", "Traitome/oxo-flow#231", "gate is inert",
                      "unreleased at time of writing"):
            check(stale not in text,
                  "%s still carries stale engine claim %r" % (label, stale))
        check("0.36.1" in text, "%s must document tested engine floor 0.36.1" % label)
    check("input_groups" in readme_text and "active on supported engines" in readme_text,
          "README must state input_groups is active on supported engines")
    check("Merged peaks still feed MACS2/HOMER/FRiP/QC plots" not in readme_text,
          "README still contradicts the implemented merged-QC subset")
    check("mkarv" in readme_text and "config.samples_list" in readme_text,
          "README must document merged exclusion from plot QC/mkarv")

    # Finding 4: defaults keep the default path unchanged.
    expect_config = {
        "paired": False, "aligner": "bwa", "skip_peak_annotation": False,
        "skip_merge_replicates": False, "merged_samples": "",
        "multiqc_custom_peaks": False, "prepare_reference": False,
        "macs_gsize": "2.7e9", "fai": "test/fixtures/genome/genome.fa.fai",
    }
    for key, value in expect_config.items():
        check(key in config, "config key missing: %s" % key)
        check(config.get(key) == value,
              "config %s should default to %r, found %r" %
              (key, value, config.get(key)))
    for key in GATES_OFF_BY_DEFAULT:
        check(key in config and config[key] is True,
              "gate %s must stay true (branch off) by default" % key)

    # Finding 3: metadata schema + scope/rule_count consistency.
    metadata = json.loads(read("metadata.json"))
    required = [
        "name", "title", "description", "origin", "created", "domain",
        "tags", "tools", "rule_count", "scope", "excluded", "installation",
        "repo_url", "license", "engine", "source", "upstream_license",
    ]
    for field in required:
        check(field in metadata, "metadata.json missing %s" % field)
    check(metadata.get("name") == "oxo-flow-atacseq",
          "metadata name mismatch")
    check(metadata.get("origin") in ("port", "original", "curated"),
          "metadata origin invalid")
    check(metadata.get("origin") == "port", "metadata origin should be port")
    check(metadata.get("engine") in ("nextflow", "snakemake"),
          "metadata engine invalid")
    if metadata.get("rating") is not None:
        check(metadata.get("rating") in RATINGS,
              "metadata rating invalid: %r" % metadata.get("rating"))
    for field in ("created", "updated"):
        if field in metadata:
            check(bool(DATE_RE.match(str(metadata[field]))),
                  "metadata %s is not YYYY-MM-DD: %r" %
                  (field, metadata[field]))
    tags = metadata.get("tags")
    check(isinstance(tags, list) and len(tags) > 0,
          "metadata tags must be a non-empty list")
    if isinstance(tags, list):
        for tag in tags:
            check(isinstance(tag, str) and bool(TAG_RE.match(tag)),
                  "metadata tag not kebab-case: %r" % (tag,))
    tools = metadata.get("tools")
    check(isinstance(tools, list) and len(tools) > 0 and
          all(isinstance(t, str) and t for t in tools),
          "metadata tools must be a non-empty list of strings")
    scope = metadata.get("scope")
    check(isinstance(scope, list), "metadata scope must be a list")
    if isinstance(scope, list):
        check(len(scope) == len(set(scope)), "metadata scope has duplicates")
        check(set(scope) == set(names),
              "metadata scope mismatch; missing=%r extra=%r" %
              (sorted(set(names) - set(scope)), sorted(set(scope) - set(names))))
    rule_count = metadata.get("rule_count")
    check(isinstance(rule_count, int) and not isinstance(rule_count, bool),
          "metadata rule_count must be an integer")
    check(rule_count == len(names),
          "metadata rule_count %r != workflow rule count %d" %
          (rule_count, len(names)))
    if isinstance(scope, list):
        check(rule_count == len(scope),
              "metadata rule_count %r != len(scope) %d" %
              (rule_count, len(scope)))
    check(isinstance(metadata.get("excluded"), list),
          "metadata excluded must be a list")
    check(isinstance(metadata.get("not_applicable", []), list),
          "metadata not_applicable must be a list")
    check(isinstance(metadata.get("description"), str) and
          metadata.get("description", "").strip(),
          "metadata description must be a non-empty string")
    check(isinstance(metadata.get("title"), str) and
          metadata.get("title", "").strip(),
          "metadata title must be a non-empty string")
    check(isinstance(metadata.get("domain"), str) and
          metadata.get("domain", "").strip(),
          "metadata domain must be a non-empty string")
    check(isinstance(metadata.get("repo_url"), str) and
          metadata.get("repo_url") ==
          "https://github.com/oxo-flow-community/oxo-flow-atacseq",
          "metadata repo_url mismatch")
    check(isinstance(metadata.get("license"), str) and
          metadata.get("license"), "metadata license missing")
    check(isinstance(metadata.get("upstream_license"), str) and
          metadata.get("upstream_license"), "metadata upstream_license missing")
    source = metadata.get("source")
    check(isinstance(source, dict), "metadata source must be an object")
    if isinstance(source, dict):
        for key in ("repo", "url", "tag", "sha", "license"):
            check(isinstance(source.get(key), str) and source.get(key),
                  "metadata source missing %s" % key)
        check(re.match(r"^[0-9a-f]{40}$", str(source.get("sha", ""))) is not None,
              "metadata source sha is not a 40-char commit")
        check(str(source.get("url", "")).startswith("https://github.com/"),
              "metadata source url must be a GitHub URL")
    install = metadata.get("installation")
    check(isinstance(install, dict), "metadata installation must be an object")
    if isinstance(install, dict):
        check(isinstance(install.get("engine"), str) and
              install.get("engine", "").startswith("oxo-flow"),
              "metadata installation.engine invalid")
        check(isinstance(install.get("toolchain"), str) and
              "conda" in install.get("toolchain", "") and
              "53 rules" in install.get("toolchain", ""),
              "metadata installation.toolchain should mention conda and 53 rules")
        reqs = install.get("requirements")
        check(isinstance(reqs, list) and len(reqs) > 0 and
              all(isinstance(r, str) and r for r in reqs),
              "metadata installation.requirements must be non-empty strings")

    description = metadata.get("description", "")
    for phrase in ("15 rules", "29 rule instances", "38 further non-default",
                   "53 total", "live-verified"):
        check(phrase in description,
              "metadata description must state %r" % phrase)

    # MultiQC 1.13 plotFingerprint compatibility shim: the raw-counts search
    # pattern must match only *.raw.txt; qcmetrics stays with MultiQC's default
    # content-based quality-metrics parser, and both plotFingerprint outputs
    # remain produced by the rule.
    mq_config = read("assets/multiqc_config.yml")
    sp = parse_sp_config(mq_config)
    raw_glob = sp.get("deeptools/plotFingerprintOutRawCounts", {}).get("fn", "")
    check(raw_glob == "*plotFingerprint.raw.txt",
          "assets/multiqc_config.yml: deeptools/plotFingerprintOutRawCounts "
          "fn must be narrowed to *plotFingerprint.raw.txt (MultiQC 1.13 "
          "crashes when qcmetrics is matched)")
    check("deeptools/plotFingerprintOutQualityMetrics" not in sp,
          "assets/multiqc_config.yml must not override "
          "plotFingerprintOutQualityMetrics (keep the content-based default)")
    check('fn: "*plotFingerprint*"' not in mq_config,
          "assets/multiqc_config.yml still has the broad *plotFingerprint* glob")
    check(fnmatch.fnmatch("S1.mLb.clN.plotFingerprint.raw.txt", raw_glob),
          "plotFingerprint raw-counts glob does not match raw.txt files")
    check(not fnmatch.fnmatch("S1.mLb.clN.plotFingerprint.qcmetrics.txt", raw_glob),
          "plotFingerprint raw-counts glob still matches qcmetrics.txt")
    check("plotFingerprint.raw.txt" in main_text and
          "plotFingerprint.qcmetrics.txt" in main_text,
          "plotfingerprint must keep declaring both raw and qcmetrics outputs")

    # Finding 4 + 5: README disclosures and branch/rule claims.
    readme = read("README.md")
    for name in names:
        check(re.search(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" %
                        re.escape(name), readme) is not None,
              "README does not mention rule: %s" % name)
    for phrase in (
        "15 rules", "29 rule instances", "38 non-default", "live-verified",
        "default path", "not part of the default live run",
        "MultiQC 1.13", "plotFingerprint.raw.txt", "compatibility shim",
    ):
        check(phrase in readme, "README missing claim %r" % phrase)
    for key in GATES_OFF_BY_DEFAULT:
        check(key in readme, "README does not document gate %s" % key)
    check("quay.io" not in readme,
          "README still references the retired quay.io image")
    check("Legacy image pin" not in readme,
          "README still carries the stale legacy image pin bullet")
    check("narrow_peak = true` is honoured" not in readme and
          "narrow_peak = true` is honored" not in readme,
          "README still claims narrow_peak is honoured")
    check("narrow_peak = true" in readme and "rejected" in readme,
          "README must document narrow_peak rejection")

    # F1: README Outputs/QC map must describe declared paths only.
    declared = []
    for rule in all_rules:
        for path in parse_outputs(rule["block"]):
            if path.startswith("{config.out_dir}/"):
                declared.append(path[len("{config.out_dir}/"):])
    check(bool(declared), "no declared output paths parsed from workflow")
    top_dirs = sorted(set(p.split("/", 1)[0] for p in declared))
    out_section = readme_section(readme, "### Outputs and QC",
                                 "### Configuration")
    check(bool(out_section), "README Outputs and QC section missing")
    listed_dirs = re.findall(r"`(results/[^`]*/)`", out_section)
    for listed in listed_dirs:
        rel = listed[len("results/"):]
        check(any(p.startswith(rel) for p in declared),
              "README Outputs/QC lists undeclared directory %s" % listed)
    for top in top_dirs:
        check(("results/%s/" % top) in out_section,
              "README Outputs/QC does not mention top-level output dir results/%s/" % top)
    required_dirs = [
        "results/bwa/library/samtools_stats/",
        "results/bwa/merged_library/samtools_stats/",
        "results/bwa/merged_library/picard_metrics/",
        "results/bwa/merged_library/macs2/broad_peak/",
        "results/bwa/merged_library/macs2/broad_peak/qc/",
        "results/bwa/merged_library/macs2/broad_peak/consensus/",
        "results/bwa/merged_library/macs2/broad_peak/consensus/deseq2/",
        "results/bwa/merged_library/preseq/",
        "results/bwa/merged_library/ataqv/broad_peak/",
        "results/igv/broad_peak/",
        "results/genome/",
    ]
    for req in required_dirs:
        check(req in listed_dirs,
              "README Outputs/QC missing declared directory %s" % req)
    for bad in ("`results/bamqc/`", "`results/samtools/`",
                "`results/picard_metrics/`", "`results/macs2/`",
                "`results/consensus/`", "`results/deseq2/`",
                "`results/ataqv/`", "`results/preseq/`"):
        check(bad not in out_section,
              "README Outputs/QC lists nonexistent top-level path %s" % bad)
    check("results/multiqc/multiqc_report.html" in out_section,
          "README Outputs/QC missing multiqc report path")
    homer_path = ("results/bwa/merged_library/macs2/broad_peak/"
                  "{sample}.mLb.clN_peaks.annotatePeaks.txt")
    check(homer_path in out_section,
          "README Outputs/QC must place HOMER annotation under macs2/broad_peak, not qc/")
    check("HOMER annotation tables" not in out_section,
          "README Outputs/QC still implies HOMER annotation is under qc/")
    for needle in ("broadPeak", "gappedPeak", ".xls"):
        check(needle in out_section,
              "README Outputs/QC missing MACS2 output %s" % needle)
    check(re.search(r"no\s+`\.pdf`\s+is a `macs2_callpeak` output", out_section)
          is not None,
          "README Outputs/QC must state that no PDF is a MACS2 callpeak output")
    check("`*_peaks.broadPeak`, `.xls`, `.pdf`" not in readme,
          "README still lists .pdf as a MACS2 callpeak output")
    macs2_outs = parse_outputs(by_name.get("macs2_callpeak", {}).get("block", ""))
    check(not any(p.endswith(".pdf") for p in macs2_outs),
          "macs2_callpeak must not declare .pdf outputs")
    check(any(p.endswith("_peaks.broadPeak") for p in macs2_outs),
          "macs2_callpeak missing broadPeak output")

    # R1/R2: Outputs/QC map must attribute declared paths accurately.
    norm_out = re.sub(r"\s+", " ", out_section)
    bwa_idx_outs = parse_outputs(by_name.get("bwa_index", {}).get("block", ""))
    for ext in ("amb", "ann", "bwt", "pac", "sa"):
        check("{config.bwa_index}.%s" % ext in bwa_idx_outs,
              "ref::bwa_index must declare the index at config.bwa_index")
    check(not any("genome/index/bwa" in p for p in bwa_idx_outs),
          "ref::bwa_index must not declare results/genome/index/bwa")
    untar_outs = parse_outputs(by_name.get("untar_bwa_index", {}).get("block", ""))
    for ext in ("amb", "ann", "bwt", "pac", "sa"):
        check("{config.out_dir}/genome/index/bwa/index.fa.%s" % ext in untar_outs,
              "ref::untar_bwa_index must declare results/genome/index/bwa/index.fa.%s" % ext)
    check("`prepare_reference` or `bwa_index_src`" not in norm_out,
          "README Outputs/QC misattributes results/genome/index/bwa to prepare_reference")
    check("unpacked from `bwa_index_src` by `ref::untar_bwa_index`" in norm_out,
          "README Outputs/QC must attribute results/genome/index/bwa to bwa_index_src")
    check("configured `bwa_index` prefix" in norm_out and
          "{config.bwa_index}.{amb,ann,bwt,pac,sa}" in norm_out,
          "README Outputs/QC must say prepare_reference writes at the bwa_index prefix")
    check("config.fai` / `config.chrom_sizes" in norm_out,
          "README Outputs/QC must mention prepare_reference fai/chrom_sizes outputs")
    bowtie_outs = parse_outputs(by_name.get("bowtie2_align", {}).get("block", ""))
    star_outs = parse_outputs(by_name.get("star_align", {}).get("block", ""))
    chromap_outs = parse_outputs(by_name.get("chromap_align", {}).get("block", ""))
    chromap_idx_outs = parse_outputs(by_name.get("chromap_index", {}).get("block", ""))
    check(any(p.endswith("bwa/library/log/{sample}.bowtie2.log") for p in bowtie_outs),
          "bowtie2_align must declare its results/bwa/library/log output")
    star_logs = [p for p in star_outs if p.endswith((
        "bwa/library/log/{sample}.Log.final.out",
        "bwa/library/log/{sample}.Log.out",
        "bwa/library/log/{sample}.Log.progress.out"))]
    check(len(star_logs) == 3, "star_align must declare its three library/log outputs")
    check(not any("bwa/library/log/" in p for p in chromap_outs),
          "chromap_align must not declare log outputs")
    check(not any("bwa/library/log/" in p for p in chromap_idx_outs),
          "chromap_index must not declare log outputs")
    check("alternative aligners also write their BAMs there and logs" not in norm_out,
          "README Outputs/QC still claims all alternative aligners write logs")
    check("Bowtie2 and STAR write logs under `results/bwa/library/log/`" in norm_out,
          "README Outputs/QC must qualify library/log as Bowtie2 and STAR")
    check(re.search(r"Chromap writes only the BAM \(no log file", norm_out) is not None,
          "README Outputs/QC must state Chromap writes only the BAM and no log file")

    # F2/F3: min_trimmed_reads and save_trimmed are inert and documented as
    # such; trimmed FASTQs are always published by trimgalore.
    wf_texts = [main_text]
    for module in MODULE_NAMES:
        wf_texts.append(read("modules/%s.oxoflow" % module))
    scripts_dir = os.path.join(ROOT, "scripts")
    for name in sorted(os.listdir(scripts_dir)):
        if name.endswith((".py", ".r", ".sh")):
            wf_texts.append(read(os.path.join("scripts", name)))
    all_text = "\n".join(wf_texts)
    divergences = readme_section(readme, "### Known divergences",
                                 "## Merged-replicate analysis")
    min_row = config_row(readme, "min_trimmed_reads")
    check(bool(min_row), "README missing min_trimmed_reads config row")
    check("unused" in min_row.lower() or "not ported" in min_row.lower() or
          "no-op" in min_row.lower(),
          "README min_trimmed_reads row must state it is unused/not ported")
    check("dropped/fail-gated" not in min_row and "fail-gated" not in min_row,
          "README min_trimmed_reads row still claims filtering")
    check("`min_trimmed_reads`" in divergences and
          ("inert" in divergences or "not ported" in divergences or
           "unused" in divergences),
          "README Known divergences must document inert min_trimmed_reads")
    check("config.min_trimmed_reads" not in all_text,
          "min_trimmed_reads documented as inert but referenced by workflow/source")
    save_row = config_row(readme, "save_trimmed")
    check(bool(save_row), "README missing save_trimmed config row")
    check("unused" in save_row.lower() or "not ported" in save_row.lower(),
          "README save_trimmed row must state it is unused/not ported")
    check("always publishes" in save_row,
          "README save_trimmed row must explain trimgalore always publishes FASTQs")
    check("`save_trimmed`" in divergences and "always" in divergences,
          "README Known divergences must document inert save_trimmed and always-published FASTQs")
    check("config.save_trimmed" not in all_text,
          "save_trimmed documented as inert but referenced by workflow/source")
    tri = by_name.get("trimgalore", {})
    check(any(p.endswith("_trimmed.fq.gz") for p in parse_outputs(tri.get("block", ""))),
          "trimgalore must keep declaring trimmed FASTQ outputs")
    check("save_trimmed" not in (tri.get("when") or ""),
          "trimgalore publication must not depend on save_trimmed")
    tri_pe = by_name.get("trimgalore_pe", {})
    check(any("_val_1.fq.gz" in p for p in parse_outputs(tri_pe.get("block", ""))),
          "trimgalore_pe must keep declaring trimmed FASTQ outputs")
    check("save_trimmed" not in (tri_pe.get("when") or ""),
          "trimgalore_pe publication must not depend on save_trimmed")

    # F4: treatment-only peak calling and gated replicate QC are documented
    # accurately; the workflow has no control-sample channel.
    qc_section = readme_section(readme,
                                "**QC checklist before interpreting peaks:**",
                                "### Configuration")
    check("no control" in qc_section.lower(),
          "README QC checklist must state there is no control/input-sample channel")
    check("treatment-only" in qc_section,
          "README QC checklist must state treatment-only peak calling")
    check("--control" in qc_section,
          "README QC checklist must mention the absent --control option")
    check("input/control samples" not in qc_section,
          "README QC checklist still asks to verify control samples")
    check("replicate correlation" not in qc_section,
          "README QC checklist lists nonexistent replicate correlation")
    check("skip_consensus_peaks = false" in qc_section and
          "skip_deseq2_qc = false" in qc_section and "≥ 2 samples" in qc_section,
          "README QC checklist must qualify replicate QC gating")
    macs = by_name.get("macs2_callpeak", {})
    check("--treatment {input[0]}" in macs.get("shell", "") and
          "--control" not in macs.get("shell", ""),
          "macs2_callpeak must remain treatment-only (no --control)")

    # F5: gated-branch table activation values/counts and cross-references.
    gated_section = readme_section(readme, "## Gated branches", "## Fidelity")
    check(bool(gated_section), "README Gated branches section missing")
    cons_rows = [line for line in gated_section.splitlines()
                 if line.startswith("| `skip_consensus_peaks = false`")]
    check(len(cons_rows) == 1,
          "README Gated branches must have one skip_consensus_peaks row")
    if cons_rows:
        row = cons_rows[0]
        for needle in ("+3", "mutually exclusive", "skip_peak_annotation",
                       "cons::macs2_consensus", "cons::subread_featurecounts"):
            check(needle in row,
                  "README consensus row missing %r" % needle)
        check("cons::deseq2_qc" not in row,
              "README consensus row must not claim DESeq2 runs without skip_deseq2_qc=false")
        check("(5" not in row,
              "README consensus row still claims 5 rules run from skip_consensus_peaks alone")
    deseq_rows = [line for line in gated_section.splitlines()
                  if line.startswith("| `skip_deseq2_qc = false`")]
    check(len(deseq_rows) == 1,
          "README Gated branches must have a skip_deseq2_qc row")
    if deseq_rows:
        for needle in ("cons::deseq2_qc", "skip_consensus_peaks = false",
                       "+1", "+4"):
            check(needle in deseq_rows[0],
                  "README skip_deseq2_qc row missing %r" % needle)
    merged_rows = [line for line in gated_section.splitlines()
                   if line.startswith("| `merged_samples = \"S1,S2\"`")]
    check(len(merged_rows) == 1,
          "README Gated branches must have a merged_samples row")
    if merged_rows:
        for needle in ("skip_merge_replicates = false", "merge_replicates",
                       "Merged-replicate analysis"):
            check(needle in merged_rows[0],
                  "README merged_samples row missing %r" % needle)
    check("(5, needs ≥ 2 samples)" not in readme,
          "README still documents 5 consensus rules as simultaneously runnable")
    for line in readme.splitlines():
        m = re.match(r"^\| `([a-z0-9_]+)` \|", line)
        if not m or "Gated branches" not in line:
            continue
        key = m.group(1)
        pattern = r"`%s(?:\s*=|\s*`)" % re.escape(key)
        check(re.search(pattern, gated_section) is not None,
              "README config row %s points at Gated branches but has no row" % key)

    # F6: raw_blacklist alone activates the mito rule.
    raw_row = config_row(readme, "raw_blacklist")
    check("either key alone activates" in raw_row,
          "README raw_blacklist row must state either key alone activates the mito rule")
    check("(with `mito_name`)" not in raw_row,
          "README raw_blacklist row still says mito_name is required")
    check("when either `mito_name` or `raw_blacklist` is set" in readme,
          "README Fidelity row must document raw_blacklist/mito_name alternative gate")
    mito = by_name.get("genome_blacklist_regions", {})
    check("config.raw_blacklist != '' || config.mito_name != ''" in
          (mito.get("when") or ""),
          "mito rule gate must accept raw_blacklist or mito_name alone")

    # Related output-claim accuracy: Picard CollectMultipleMetrics counts.
    pcm_outs = parse_outputs(
        by_name.get("picard_collectmultiplemetrics", {}).get("block", ""))
    pcm_metrics = [p for p in pcm_outs if p.endswith("_metrics")]
    pcm_pdfs = [p for p in pcm_outs if p.endswith(".pdf")]
    check(len(pcm_metrics) == 4 and len(pcm_pdfs) == 4,
          "picard CollectMultipleMetrics declared outputs changed; update README")
    check("4 metrics + 4 PDFs" in readme,
          "README must state 4 metrics + 4 PDFs for CollectMultipleMetrics")
    check("5 metrics" not in readme,
          "README still claims 5 Picard metrics")
    check("insert-size distributions" not in readme,
          "README still lists nonexistent insert-size distributions output")

    # T4 regression guard: the gunzip branch rules (gunzip_gtf,
    # gunzip_gene_bed, gunzip_tss_bed) declare their outputs ON committed
    # fixture paths. If checkout ordering or a fixture regeneration leaves
    # an uncompressed fixture newer than its .gz source, the engine's
    # freshness gate plans those rules as up-to-date on a fresh clone and
    # the "gunzip_*  [run:" dry-run assertions fail. test/run.sh must
    # normalize the fixture mtimes (make each .gz source the newest copy)
    # before the first gunzip-branch dry-run.
    run_sh = read(os.path.join(ROOT, "test", "run.sh"))
    touch_idx = run_sh.find("touch -c test/fixtures/genome/genes.gtf.gz")
    check(touch_idx != -1,
          "test/run.sh must normalize fixture mtimes (touch -c the .gz sources) "
          "so the gunzip branch dry-runs cannot be skipped as up-to-date")
    if touch_idx != -1:
        touch_block = run_sh[touch_idx:touch_idx + 300]
        for gz in ("gene.bed.gz", "tss.bed.gz"):
            check("test/fixtures/genome/%s" % gz in touch_block,
                  "fixture mtime normalization must also cover %s" % gz)
        first_gunzip_dryrun = run_sh.find("/tmp/oxo-dryrun-refgunzip-")
        check(first_gunzip_dryrun == -1 or touch_idx < first_gunzip_dryrun,
              "fixture mtime normalization must run before the first "
              "gunzip-branch dry-run")

    if errors:
        for error in errors:
            sys.stderr.write("FAIL: %s\n" % error)
        return 1
    print("contract: %d rules, metadata scope/rule_count in sync, "
          "strict mode + guards present, README claims verified" %
          len(all_rules))
    return 0


if __name__ == "__main__":
    sys.exit(main())
