#!/usr/bin/env bash
# Acceptance test for the oxo-flow-atacseq port.
# Usage: ./test/run.sh            (uses ./main.oxoflow)
set -euo pipefail
cd "$(dirname "$0")/.."
OXO=${OXO:-oxo-flow}
PYTHON=${PYTHON:-python3}

# The suite asserts `[run:` plan states, but oxo-flow's freshness gate skips a
# rule only when its COMPLETE output set exists on disk (partial leftovers are
# correctly re-run). This repo's results/ is gitignored, so any leftover tree
# from a previous live run of main.oxoflow (e.g. the khmer branch's
# results/genome/kmers.txt) silently flips `[run:` to `[skip: outputs
# up-to-date]` on re-runs and breaks the assertions. CI clones are clean; local
# and shared-server re-runs are not — start every suite from a clean slate,
# preserving any pre-existing user outputs first.
source test/lib_preserve.sh
cleanup_on_exit() {
    local rc=$?
    local restore_rc=0
    restore_outputs || restore_rc=$?
    if [ "$restore_rc" -ne 0 ]; then
        echo "ERROR: test/run.sh cleanup could not restore all pre-existing outputs (restore rc=$restore_rc); backup retained" >&2
        if [ "$rc" -eq 0 ]; then
            rc="$restore_rc"
        fi
    fi
    exit "$rc"
}
trap cleanup_on_exit EXIT
preserve_outputs results .oxo-flow logs
echo "==> Output preservation safety checks"
bash test/preserve_outputs_test.sh
rm -rf results .oxo-flow logs

# Fixture mtime normalization (fresh-clone flake): the PREPARE_GENOME gunzip
# rules declare their decompressed outputs ON committed fixture paths
# (gunzip_gtf -> config.gtf = test/fixtures/genome/genes.gtf;
# gunzip_gene_bed / gunzip_tss_bed -> config.gene_bed / config.tss_bed =
# test/fixtures/genome/gene.bed / tss.bed). If checkout order or a fixture
# regeneration leaves an uncompressed fixture newer than its .gz source, the
# engine's freshness gate plans those rules as up-to-date and the
# "gunzip_*  [run:" branch assertions below fail on a fresh clone. Make the
# .gz sources the newest copies so every gunzip branch really schedules,
# deterministically, on any host. -c never creates files, so the stub
# sandbox that re-runs this suite (preserve_outputs_test.sh) stays a no-op
# when it does not ship fixtures. (untar_bwa_index is unaffected: its
# outputs live under results/, which the suite just cleaned.)
touch -c test/fixtures/genome/genes.gtf.gz \
         test/fixtures/genome/gene.bed.gz \
         test/fixtures/genome/tss.bed.gz

echo "==> static contract checks (offline)"
# Strict-mode coverage, pipeline/output guards, mito_filter pipeline,
# metadata scope/rule_count + schema, branch gate defaults and README claims.
"$PYTHON" test/check_contract.py

echo "==> validate"
"$OXO" validate main.oxoflow

echo "==> lint (warnings are acceptable, errors are not)"
"$OXO" lint main.oxoflow

echo "==> dry-run with default config"
# The plan goes to stderr (stdout is reserved for machine output), so both
# streams are captured here. --samples is not a dry-run flag; sample
# selection comes from the workflow's [[sample_groups]] declaration.
"$OXO" dry-run main.oxoflow > /tmp/oxo-dryrun-$$.txt 2>&1
grep -Eq "would execute|To execute:" /tmp/oxo-dryrun-$$.txt
# Default plan: 15 rules / 29 instances (README), no gated branch runs.
grep -Eq 'would run: 29([^0-9]|$)' /tmp/oxo-dryrun-$$.txt
for gated in 'ref::khmer_uniquekmers' 'mito::genome_blacklist_regions' \
             'cons::macs2_consensus' 'qce::igv' 'qce::preseq_lcextrap' \
             'alt::bowtie2_align' 'pe::fastqc_pe'; do
    if grep -Eq "$gated.*\[run:" /tmp/oxo-dryrun-$$.txt; then
        echo "gated branch unexpectedly in default plan: $gated"
        exit 1
    fi
done
grep -Eq 'ref::khmer_uniquekmers  \[skip: when condition false\]' /tmp/oxo-dryrun-$$.txt
grep -Eq 'mito::genome_blacklist_regions  \[skip: when condition false\]' /tmp/oxo-dryrun-$$.txt
grep -Eq 'cons::macs2_consensus  \[skip: when condition false\]' /tmp/oxo-dryrun-$$.txt
grep -Eq 'qce::igv  \[skip: when condition false\]' /tmp/oxo-dryrun-$$.txt

echo "==> dry-run: min_trimmed_reads/save_trimmed are inert (documented no-op)"
# README/Known divergences mark both keys unused/not ported; overriding them
# must not change the plan or suppress trimgalore publication.
"$OXO" dry-run main.oxoflow --arg min_trimmed_reads=999999 --arg save_trimmed=true > /tmp/oxo-dryrun-inert-$$.txt 2>&1
grep -Eq 'would run: 29([^0-9]|$)' /tmp/oxo-dryrun-inert-$$.txt
grep -Eq 'trimgalore_cohort_S1  \[run:' /tmp/oxo-dryrun-inert-$$.txt

echo "==> dry-run with consensus/DESeq2 enabled (gated row counts)"
# skip_consensus_peaks=false adds +3 rules on the two-sample fixture
# (macs2_consensus, GTF HOMER homer_annotatepeaks_consensus,
# subread_featurecounts); deseq2_qc adds +1 only with skip_deseq2_qc=false;
# the GTF/GFF HOMER twins are mutually exclusive.
"$OXO" dry-run main.oxoflow --arg skip_consensus_peaks=false > /tmp/oxo-dryrun-cons-$$.txt 2>&1
grep -Eq 'would run: 32([^0-9]|$)' /tmp/oxo-dryrun-cons-$$.txt
for rule in 'cons::macs2_consensus' 'cons::homer_annotatepeaks_consensus' \
            'cons::subread_featurecounts'; do
    grep -Eq "$rule  \[run:" /tmp/oxo-dryrun-cons-$$.txt
done
grep -Eq 'cons::homer_annotatepeaks_consensus_gff  \[skip: when condition false\]' /tmp/oxo-dryrun-cons-$$.txt
grep -Eq 'cons::deseq2_qc  \[skip: when condition false\]' /tmp/oxo-dryrun-cons-$$.txt

"$OXO" dry-run main.oxoflow --arg skip_consensus_peaks=false --arg skip_deseq2_qc=false > /tmp/oxo-dryrun-cons-deseq-$$.txt 2>&1
grep -Eq 'would run: 33([^0-9]|$)' /tmp/oxo-dryrun-cons-deseq-$$.txt
grep -Eq 'cons::deseq2_qc  \[run:' /tmp/oxo-dryrun-cons-deseq-$$.txt

"$OXO" dry-run main.oxoflow --arg skip_consensus_peaks=false --arg skip_peak_annotation=true > /tmp/oxo-dryrun-cons-noann-$$.txt 2>&1
grep -Eq 'would run: 29([^0-9]|$)' /tmp/oxo-dryrun-cons-noann-$$.txt
grep -Eq 'cons::macs2_consensus  \[run:' /tmp/oxo-dryrun-cons-noann-$$.txt
grep -Eq 'cons::subread_featurecounts  \[run:' /tmp/oxo-dryrun-cons-noann-$$.txt
grep -Eq 'cons::homer_annotatepeaks_consensus  \[skip: when condition false\]' /tmp/oxo-dryrun-cons-noann-$$.txt
grep -Eq 'cons::homer_annotatepeaks_consensus_gff  \[skip: when condition false\]' /tmp/oxo-dryrun-cons-noann-$$.txt

sed 's|^gtf = "test/fixtures/genome/genes.gtf"|gtf = ""|; s|^gff = ""|gff = "test/fixtures/genome/genes.gff"|; s|^skip_consensus_peaks = true|skip_consensus_peaks = false|' main.oxoflow > .cons-gff-test-tmp.oxoflow
grep -q '^gtf = ""' .cons-gff-test-tmp.oxoflow
grep -q '^gff = "test/fixtures/genome/genes.gff"' .cons-gff-test-tmp.oxoflow
grep -q '^skip_consensus_peaks = false' .cons-gff-test-tmp.oxoflow
"$OXO" dry-run .cons-gff-test-tmp.oxoflow > /tmp/oxo-dryrun-cons-gff-$$.txt 2>&1
grep -Eq 'would run: 33([^0-9]|$)' /tmp/oxo-dryrun-cons-gff-$$.txt
grep -Eq 'cons::homer_annotatepeaks_consensus  \[skip: when condition false\]' /tmp/oxo-dryrun-cons-gff-$$.txt
grep -Eq 'cons::homer_annotatepeaks_consensus_gff  \[run:' /tmp/oxo-dryrun-cons-gff-$$.txt
rm -f .cons-gff-test-tmp.oxoflow

echo "==> dry-run with replicate samples instantiates the merged-replicate chain"
# sample_groups replacement + merged_samples config (see README
# 'Merged-replicate analysis'); the JSON plan lists instance names.
# Instance naming differs by engine: input_groups engines name instances
# `merge_replicates_S1`, released engines (sample-group fan-out) name them
# `merge_replicates_cohort_S1_REP1` — match both spellings.
"$OXO" dry-run main.oxoflow --json --samples @test/fixtures/samples_replicates.csv --arg merged_samples=S1,S2 > /tmp/oxo-dryrun-reps-$$.json 2>&1
grep -Eq '"name": "merge_replicates(_cohort)?_(S1|S1_REP1)"' /tmp/oxo-dryrun-reps-$$.json
grep -Eq '"name": "merge_replicates(_cohort)?_(S2|S2_REP1)"' /tmp/oxo-dryrun-reps-$$.json
grep -Eq '"name": "macs2_callpeak(_cohort)?_(S1|S1_REP1)"' /tmp/oxo-dryrun-reps-$$.json
grep -Eq '"name": "ucsc_bedgraphtobigwig(_cohort)?_(S1|S1_REP1)"' /tmp/oxo-dryrun-reps-$$.json
"$OXO" dry-run main.oxoflow --samples @test/fixtures/samples_replicates.csv --arg merged_samples=S1,S2 --arg skip_merge_replicates=true > /tmp/oxo-dryrun-reps-off-$$.txt 2>&1
grep -Eq 'merge_replicates(_cohort)?_(S1|S1_REP1)  \[skip: when condition false\]' /tmp/oxo-dryrun-reps-off-$$.txt
if grep -Eq 'merge_replicates(_cohort)?_[^ ]*  \[run:' /tmp/oxo-dryrun-reps-off-$$.txt; then
    echo "skip_merge_replicates=true still scheduled merge_replicates"
    exit 1
fi

echo "==> debug: expanded commands contain no literal {wildcards}"
# debug prints the expanded plan to stderr too (stdout is machine output).
# WARN lines are tracing log lines, not commands — an input_groups no-op
# legitimately quotes its pattern (e.g. merge_replicates on a default
# config) — so strip ANSI and the timestamp prefix before checking.
"$OXO" debug main.oxoflow > /tmp/oxo-debug-$$.txt 2>&1 || true
STRIPPED=/tmp/oxo-debug-stripped-$$.txt
sed 's/\x1b\[[0-9;]*m//g' /tmp/oxo-debug-$$.txt | grep -v '^[0-9]\{4\}-[0-9]\{2\}-[0-9]\{2\}T' > "$STRIPPED"
if grep -q '{sample}' "$STRIPPED" || grep -q '{config\.' "$STRIPPED"; then
    echo "unexpanded wildcards in debug output"
    exit 1
fi

echo "==> dry-run with macs_gsize=\"\" activates the khmer auto-estimate branch"
# Upstream KHMER_UNIQUEKMERS: an empty params.macs_gsize routes MACS2_CALLPEAK's
# --gsize through a khmer estimate at params.read_length. The port gates
# ref::khmer_uniquekmers on config.macs_gsize == '' — override it via a sed'd
# temp copy (the engine cannot pass empty-string --arg overrides; the copy
# must live in this directory because [[include]] paths resolve relative to
# the workflow file).
sed 's/^macs_gsize = "2.7e9"/macs_gsize = ""/' main.oxoflow > .khmer-test-tmp.oxoflow
grep -q '^macs_gsize = ""' .khmer-test-tmp.oxoflow  # the sed must have matched
"$OXO" dry-run .khmer-test-tmp.oxoflow > /tmp/oxo-dryrun-khmer-$$.txt 2>&1
grep -Eq 'khmer_uniquekmers  \[run:' /tmp/oxo-dryrun-khmer-$$.txt
grep -Eq 'macs2_callpeak_S1  \[run:' /tmp/oxo-dryrun-khmer-$$.txt
grep -Eq 'GSIZE=\$\(cat results/genome/kmers\.txt\)' /tmp/oxo-dryrun-khmer-$$.txt
rm -f .khmer-test-tmp.oxoflow

# --- Upstream PREPARE_GENOME convenience branches -------------------------------------
# nf-core/atacseq 2.1.2 PREPARE_GENOME auto-decompresses .gz references and
# auto-unpacks .tar.gz index archives before consumers touch them (GUNZIP,
# GFFREAD, UNTAR, GTF2BED, TSS_EXTRACT). The port implements these as producer
# rules whose outputs are the canonical uncompressed paths the consumers read;
# consumers wire them via depends_on (a closed gate counts as satisfied, so
# the default pre-built path is unchanged) and resolve the produced file at
# shell level (khmer-style). Each branch-flip below activates one branch via a
# sed'd temp copy and asserts that (a) the convenience rule schedules and
# (b) the consumers still schedule.

echo "==> dry-run with a .gz GTF source activates the gtf gunzip branch"
# Upstream GUNZIP_GTF (prepare_genome.nf): when params.gtf ends with ".gz",
# decompress before HOMER (and any other GTF consumer) reads it. The gunzip
# output is the archive minus the ".gz" suffix — the canonical {config.gtf}
# path the port's consumers already use. The port keeps the canonical consumer
# key (config.gtf) separate from the compressed source slot (config.gtf_src):
# set gtf_src to your .gz, and ref::gunzip_gtf unzips to config.gtf.
sed 's|^gtf_src = ""|gtf_src = "test/fixtures/genome/genes.gtf.gz"|' main.oxoflow > .refgunzip-test-tmp.oxoflow
grep -q '^gtf_src = "test/fixtures/genome/genes.gtf.gz"' .refgunzip-test-tmp.oxoflow  # the sed must have matched
"$OXO" dry-run .refgunzip-test-tmp.oxoflow > /tmp/oxo-dryrun-refgunzip-$$.txt 2>&1
grep -Eq 'gunzip_gtf  \[run:' /tmp/oxo-dryrun-refgunzip-$$.txt
grep -Eq 'homer_annotatepeaks_S1  \[run:' /tmp/oxo-dryrun-refgunzip-$$.txt
# homer's GTF selection picks the gunzipped canonical path (khmer-style
# fallback: config.gtf prebuilt vs. gffread-derived ref.gtf).
grep -Eq 'GTF="test/fixtures/genome/genes\.gtf"' /tmp/oxo-dryrun-refgunzip-$$.txt
rm -f .refgunzip-test-tmp.oxoflow

echo "==> dry-run with GFF3 annotation and no GTF activates the gffread branch"
# Upstream GFFREAD (prepare_genome.nf): the else-if after `if (params.gtf)` —
# when params.gtf is unset but params.gff is set, convert the GFF3 to GTF
# (--keep-exon-attrs -F -T, gffread 0.12.1). The port gates ref::gffread on
# config.gff != "" && config.gtf == "" — flip config.gtf to "" (the fixture
# always ships a pre-built GTF, which routes the else-if the other way).
sed 's|^gtf = "test/fixtures/genome/genes.gtf"|gtf = ""|; s|^gff = ""|gff = "test/fixtures/genome/genes.gff"|' main.oxoflow > .refgffread-test-tmp.oxoflow
grep -q '^gff = "test/fixtures/genome/genes.gff"' .refgffread-test-tmp.oxoflow  # the sed must have matched
grep -q '^gtf = ""' .refgffread-test-tmp.oxoflow
"$OXO" dry-run .refgffread-test-tmp.oxoflow > /tmp/oxo-dryrun-refgffread-$$.txt 2>&1
grep -Eq 'gffread  \[run:' /tmp/oxo-dryrun-refgffread-$$.txt
grep -Eq 'homer_annotatepeaks_gff_S1  \[run:' /tmp/oxo-dryrun-refgffread-$$.txt
grep -Eq 'homer_annotatepeaks_S1  \[skip: when condition false\]' /tmp/oxo-dryrun-refgffread-$$.txt
rm -f .refgffread-test-tmp.oxoflow

echo "==> dry-run with a .gz gene/tss BED source activates the bed gunzip branches"
# Upstream GUNZIP_GENE_BED / GUNZIP_TSS_BED (prepare_genome.nf): decompress
# before deepTools reads the regions files. Same source-slot pattern as above.
sed 's|^gene_bed_src = ""|gene_bed_src = "test/fixtures/genome/gene.bed.gz"|; s|^tss_bed_src = ""|tss_bed_src = "test/fixtures/genome/tss.bed.gz"|' main.oxoflow > .refbedgunzip-test-tmp.oxoflow
grep -q '^gene_bed_src = "test/fixtures/genome/gene.bed.gz"' .refbedgunzip-test-tmp.oxoflow  # the sed must have matched
grep -q '^tss_bed_src = "test/fixtures/genome/tss.bed.gz"' .refbedgunzip-test-tmp.oxoflow
"$OXO" dry-run .refbedgunzip-test-tmp.oxoflow > /tmp/oxo-dryrun-refbedgunzip-$$.txt 2>&1
grep -Eq 'gunzip_gene_bed  \[run:' /tmp/oxo-dryrun-refbedgunzip-$$.txt
grep -Eq 'gunzip_tss_bed  \[run:' /tmp/oxo-dryrun-refbedgunzip-$$.txt
grep -Eq 'deeptools_plots_S1  \[run:' /tmp/oxo-dryrun-refbedgunzip-$$.txt
rm -f .refbedgunzip-test-tmp.oxoflow

echo "==> dry-run with raw_blacklist set activates the mito_filter branch"
# GENOME_BLACKLIST_REGIONS (modules/mito_filter.oxoflow): any raw_blacklist or
# mito_name value schedules the include-regions rule that feeds bamtools_filter.
sed 's|^raw_blacklist = ""|raw_blacklist = "test/fixtures/genome/gene.bed"|' main.oxoflow > .mito-test-tmp.oxoflow
grep -q '^raw_blacklist = "test/fixtures/genome/gene.bed"' .mito-test-tmp.oxoflow
"$OXO" dry-run .mito-test-tmp.oxoflow > /tmp/oxo-dryrun-mito-$$.txt 2>&1
grep -Eq 'would run: 30([^0-9]|$)' /tmp/oxo-dryrun-mito-$$.txt
grep -Eq 'genome_blacklist_regions  \[run:' /tmp/oxo-dryrun-mito-$$.txt
grep -Eq 'bamtools_filter_cohort_S1  \[run:' /tmp/oxo-dryrun-mito-$$.txt
rm -f .mito-test-tmp.oxoflow
# Either key alone activates the rule: mito_name without raw_blacklist.
"$OXO" dry-run main.oxoflow --arg mito_name=chrM > /tmp/oxo-dryrun-mitoname-$$.txt 2>&1
grep -Eq 'would run: 30([^0-9]|$)' /tmp/oxo-dryrun-mitoname-$$.txt
grep -Eq 'mito::genome_blacklist_regions  \[run:' /tmp/oxo-dryrun-mitoname-$$.txt
grep -Eq 'bamtools_filter_cohort_S1  \[run:' /tmp/oxo-dryrun-mitoname-$$.txt

echo "==> dry-run with a .tar.gz BWA index source activates the untar branch"
# Upstream UNTAR_BWA_INDEX (prepare_genome.nf): when params.bwa_index ends with
# ".tar.gz", unpack it before BWA-MEM reads the index; the archive minus its
# ".tar.gz" suffix is the index directory. The untar output (the index prefix
# written at shell level via the find -name "*.amb" idiom) feeds bwa_mem:
# the assert below pins that bwa_mem still schedules.
sed 's|^bwa_index_src = ""|bwa_index_src = "test/fixtures/genome/genome-bwa-index.tar.gz"|' main.oxoflow > .refuntar-test-tmp.oxoflow
grep -q '^bwa_index_src = "test/fixtures/genome/genome-bwa-index.tar.gz"' .refuntar-test-tmp.oxoflow  # the sed must have matched
"$OXO" dry-run .refuntar-test-tmp.oxoflow > /tmp/oxo-dryrun-refuntar-$$.txt 2>&1
grep -Eq 'untar_bwa_index  \[run:' /tmp/oxo-dryrun-refuntar-$$.txt
grep -Eq 'bwa_mem_cohort_S1  \[run:' /tmp/oxo-dryrun-refuntar-$$.txt
rm -f .refuntar-test-tmp.oxoflow

echo "==> executed branch tests (real engine + deterministic boundary stubs)"
# Covers default SE, every skip flag (executed) + full skip matrix (dry-run
# plans), paired defaults and paired gates, merged-replicate membership +
# MarkDuplicates, IGV/consensus, tar-only BWA index, GFF HOMER twins,
# narrow_peak rejection, mito/blacklist ordering, stale symlinks, failure
# injection/reruns, aligners, khmer, prepare_reference and gunzip branches.
OXO="$OXO" "$PYTHON" test/run_branches.py
OXO="$OXO" "$PYTHON" test/test_audit_fixes.py

echo "PASS"
