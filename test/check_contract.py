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
        })
    return rules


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

    check(len(all_rules) == 49, "expected 49 rules, found %d" % len(all_rules))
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
            "| samtools view", '[ -n "$BWA_INDEX" ]',
            "[ -s {config.out_dir}/bwa/library/{sample}.Lb.bam ]",
        ],
        "bwa_mem_pe": [
            "| samtools view",
            "[ -s {config.out_dir}/bwa/library/{sample}.Lb.bam ]",
        ],
        "bamtools_filter": [
            "| bamtools filter",
            "[ -s {config.out_dir}/bwa/merged_library/{sample}.mLb.clN.sorted.bam ]",
        ],
        "bamtools_filter_pe": [
            "| bamtools filter",
            "[ -s {config.out_dir}/bwa/merged_library/{sample}.mLb.flT.sorted.bam ]",
        ],
        "bowtie2_align": [
            "| samtools view",
            "[ -s {config.out_dir}/bwa/library/{sample}.Lb.bam ]",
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
            "[ -s multiqc_report.html ]", "[ -s multiqc_report.html ] ||",
            "if [ -d multiqc_plots ]",
        ],
        "multiqc_pe": [
            "[ -s multiqc_report.html ]", "[ -s multiqc_report.html ] ||",
            "if [ -d multiqc_plots ]",
        ],
        "genome_blacklist_regions": [
            "| complementBed", "TMP_BED=", "TMP_OUT=",
            "trap 'rm -f", '[ -s "$TMP_BED" ]', '[ -s "$TMP_OUT" ]',
            "exit 1",
        ],
        "merge_replicates": ["exit 1"],
    }
    for name, fragments in guards.items():
        rule = by_name.get(name)
        if rule is None:
            errors.append("guard target rule missing: %s" % name)
            continue
        for fragment in fragments:
            check(fragment in rule["shell"],
                  "%s: missing expected guard %r" % (name, fragment))

    for name in ("multiqc", "multiqc_pe"):
        if name in by_name:
            shell = by_name[name]["shell"]
            check("[ -d multiqc_plots ] && mv" not in shell,
                  "%s: '&& mv' at end is not fail-safe under set -e" % name)
            check("|| true" not in shell,
                  "%s: strict mode must not mask a MultiQC failure" % name)
            check("[ -s multiqc_report.html ] ||" in shell,
                  "%s: missing fail-closed report validation" % name)

    # Concurrency: fastqc/trimgalore (SE and PE) share workdir symlinks and
    # run concurrently. Under set -e a losing ln -s (EEXIST) must not kill the
    # rule; it may only be tolerated when the shared link now resolves.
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
        if re.search(r"ln -s(?!f)\b", rule["shell"]):
            check("|| true" in rule["shell"] and "[ -f " in rule["shell"],
                  "%s: non-forced ln -s must tolerate EEXIST with a "
                  "resolved-link check" % rule["name"])
    for name, links in staging.items():
        rule = by_name.get(name)
        if rule is None:
            errors.append("staging rule missing: %s" % name)
            continue
        shell = rule["shell"]
        check("&& ln -s" not in shell,
              "%s: fatal EEXIST concurrency idiom present" % name)
        check("|| true" in shell,
              "%s: ln -s EEXIST race fallback missing" % name)
        check(shell.count("ln -s ") >= len(links),
              "%s: expected %d non-forced ln -s staging commands" %
              (name, len(links)))
        for link in links:
            check("[ -f %s ] || {" % link in shell,
                  "%s: missing fail-closed resolved check for %s" %
                  (name, link))

    mito = by_name.get("genome_blacklist_regions")
    if mito:
        check("config.raw_blacklist" in (mito["when"] or ""),
              "mito rule must stay gated on raw_blacklist")
        check("config.mito_name" in (mito["when"] or ""),
              "mito rule must stay gated on mito_name")
        check("[ -s \"$TMP_BED\" ] ||" in mito["shell"] and
              "[ -s \"$TMP_OUT\" ] ||" in mito["shell"],
              "mito rule must fail closed on empty include-regions BED")

    # Finding 4: defaults keep the default path unchanged.
    expect_config = {
        "paired": False, "aligner": "bwa", "skip_peak_annotation": False,
        "skip_merge_replicates": False, "merged_samples": "",
        "multiqc_custom_peaks": False, "prepare_reference": False,
        "macs_gsize": "2.7e9",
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
              "conda" in install.get("toolchain", ""),
              "metadata installation.toolchain should mention conda")
        reqs = install.get("requirements")
        check(isinstance(reqs, list) and len(reqs) > 0 and
              all(isinstance(r, str) and r for r in reqs),
              "metadata installation.requirements must be non-empty strings")

    description = metadata.get("description", "")
    for phrase in ("15 rules", "29 rule instances", "34 further",
                   "49 total", "live-verified"):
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
        "15 rules", "29 rule instances", "34 when-gated", "live-verified",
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
