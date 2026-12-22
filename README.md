# oxo-flow-atacseq — ATAC-seq: peak calling and QC

<!-- oxo-flow-badges:start -->
[![oxo-flow](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-atacseq-rating.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
[![live](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-atacseq-live.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
[![upstream](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-atacseq-upstream.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
<!-- oxo-flow-badges:end -->

[![CI](https://github.com/oxo-flow-community/oxo-flow-atacseq/actions/workflows/ci.yml/badge.svg)](https://github.com/oxo-flow-community/oxo-flow-atacseq/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)

> Official port of [`nf-core/atacseq`](https://github.com/nf-core/atacseq) @ `2.1.2` — same tool versions and equivalent analysis steps, invoked through oxo-flow. Part of the [oxo-flow-community catalog](https://oxo-flow-community.github.io/).

ATAC-seq (Assay for Transposase-Accessible Chromatin) analysis for a
cohort of samples: raw-read QC (FastQC), adapter trimming (Trim Galore),
BWA-MEM alignment, Picard mark-duplicates, BAMTools filtering, MACS2
broad-peak calling, HOMER peak annotation, FRiP scoring, normalised
bigWig tracks, deepTools QC plots (profile, heatmap and fingerprint) and
a single MultiQC report. Input is a directory of `<sample>.fastq.gz`
reads plus pre-built reference files; output lands in `results/` with
per-step subdirectories and a combined MultiQC HTML report.

The default plan is the upstream single-end `aligner=bwa` main path
(15 rules, 29 rule instances for the fixture cohort). This default path
is the scope of the live-verified run. Upstream branches
that are off the main path — paired-end, alternative aligners
(Bowtie2/Chromap/STAR), prepare_genome convenience rules, reference
preparation, mitochondrial filtering, consensus peaks / DESeq2, preseq,
Picard metrics, ataqv, IGV, R QC plots — are ported as **when-gated
branches** (see [Gated branches](#gated-branches)); each activates only
when its config key is set, so the default plan is unchanged. The
default path is live-verified; gated branches are executed offline with
deterministic stubs in `test/run_branches.py` and
`test/test_audit_fixes.py` (see Test), not part of the
default live run.

## Installation

### 1. Install oxo-flow

Requires **oxo-flow >= 0.36.1** (tested floor; validated and CI-pinned on
v0.38.0). The port uses `optional = "any"` alternative inputs,
`input_groups` (active on supported engines), and
`expand_inputs`/when-gated planning behavior; older engines are unsupported.
Release binary (recommended):

```bash
curl -fL -o oxo-flow.tar.gz \
  https://github.com/Traitome/oxo-flow/releases/download/v0.38.0/oxo-flow-v0.38.0-x86_64-unknown-linux-gnu.tar.gz
echo "a8896481d03e1145925c1c3b58676ca8a3015d6ee657ff661d0b9ce9180cd84e  oxo-flow.tar.gz" | sha256sum -c -
tar xzf oxo-flow.tar.gz
sudo mv oxo-flow /usr/local/bin/
```

Alternative via conda:

```bash
conda install -c bioconda oxo-flow-cli
```

Note the bioconda package may lag the latest release; other platform
binaries are on the [releases page](https://github.com/Traitome/oxo-flow/releases).

### 2. Get this workflow

```bash
git clone https://github.com/oxo-flow-community/oxo-flow-atacseq.git
cd oxo-flow-atacseq
```

### 3. Requirements

**Reference data** (pre-built files, declared under `[config]` in `main.oxoflow`):

| config key | file |
|---|---|
| `reference` | genome FASTA (read-only input is supported) |
| `fai` | FASTA `.fai` index consumed by Picard/ataqv (default: beside the fixture FASTA; set a writable path when `reference` is read-only — `ref::custom_getchromsizes` writes here, never beside the input) |
| `bwa_index` | BWA index prefix (`<prefix>.amb/.ann/.bwt/.pac/.sa`) |
| `chrom_sizes` | chrom sizes file (e.g. `<genome>.sizes`) |
| `gtf` / `gene_bed` / `tss_bed` | annotation for HOMER / deepTools |
| `blacklist` | optional include-regions BED (upstream ENCODE blacklist + chrM complement) — empty disables `-L` filtering |
| `bowtie2_index` / `chromap_index` / `star_index` | index files for the alternative aligners (only when `aligner` is set to them); `chromap_index` is produced once by `alt::chromap_index` from `reference` (or reused when an existing index is at least as new as the reference) |

> The port does **not** auto-do what upstream `prepare_genome` does on the default config: reference/annotation files must be pre-built **uncompressed** GTF/BED/FASTA and **unpacked** index files. The convenience branches are available when you need them — keep `gtf` pointing at the uncompressed canonical GTF and put the `.gz` archive in `gtf_src` to decompress it. The khmer genome-size estimate is on independently: set `macs_gsize = ""` to auto-estimate from the FASTA at `read_length` (default `2.7e9` = GRCh37/38 @ 50 bp — see Fidelity).
>
> | To do upstream `prepare_genome`: | set these config keys | happens |
> |---|---|---|
> | decompress a `.gz` GTF | `gtf_src` (canonical `gtf` stays fixed) | `ref::gunzip_gtf` (upstream GUNZIP_GTF) |
> | GFF3 → GTF | `gff` *with* `gtf` left empty | `ref::gffread` (upstream GFFREAD); GTF goes to `results/genome/index/ref.gtf`, consumed as a declared input by `homer_annotatepeaks_gff` / `cons::homer_annotatepeaks_consensus_gff` |
> | decompress a `.gz` gene/TSS BED | `gene_bed_src` / `tss_bed_src` | `ref::gunzip_gene_bed` / `ref::gunzip_tss_bed` |
> | unpack a BWA index tarball | `bwa_index_src` (a `.tar.gz`; `bwa_index` is ignored while it is set) | `ref::untar_bwa_index` unpacks the archive in scratch and publishes the canonical declared prefix `results/genome/index/bwa/index.fa.{amb,ann,bwt,pac,sa}` that `bwa_mem`/`bwa_mem_pe` declare as inputs |
>
> The `when`-gated convenience rules live in `modules/reference.oxoflow`; HOMER has complementary GTF/GFF twins (`homer_annotatepeaks` / `homer_annotatepeaks_gff`, and the consensus pair) whose declared inputs are the canonical GTF or the GFFREAD-derived `ref.gtf` (closed gates count as satisfied, so the default pre-built GTF path is unchanged). deepTools/BWA-MEM attach their convenience producers via `depends_on`; BWA-MEM selects the pre-built prefix or the canonical extracted tar prefix from `bwa_index_src` and fails closed if the selected index files are missing.

**Input data**: single-end `raw/<sample>.fastq.gz` reads, named in
`[[sample_groups]]` (see `test/fixtures/` for a tiny working set); the
paired-end branch (`config.paired=true`) reads
`raw/<sample>_1.fastq.gz` + `raw/<sample>_2.fastq.gz`.

**Compute**: up to **12 CPUs / 72 GB per rule** (trimming, alignment and
deepTools rules are the heaviest); a few rules need as little as 1 CPU / 6 GB.

**Tools / environments**: every rule runs in a **pinned conda env** under
`envs/*.yaml` (tool versions mirror the upstream biocontainers tags, e.g.
macs2 2.2.7.1, fastqc 0.11.9; multi-tool containers are decomposed into
exactly the tools each rule invokes). **Conda or mamba is required**;
`oxo-flow run` creates each content-addressed environment (`<name>-<hash8>`)
on first use and reuses it. Inspect/check them with `oxo-flow env list
main.oxoflow` and `oxo-flow env check main.oxoflow` (`env check` verifies
backend/spec readiness; it does not build). For pre-staged/offline hosts
create the exact runtime env with `conda env create -n
<yaml-name>-<sha256(envs/<spec>)[:8]> -f envs/<spec>`.

## Usage

```bash
# 1. Install oxo-flow (see Installation).
# 2. Preview the shipped fixture configuration (raw_dir test/fixtures/raw,
#    fixture cohort S1/S2, single-end BWA-MEM default):
oxo-flow validate main.oxoflow
oxo-flow lint main.oxoflow
oxo-flow dry-run main.oxoflow
# 3. Run on the fixtures:
oxo-flow run main.oxoflow -j 8
# 4. Run a subset:
oxo-flow run main.oxoflow -t multiqc --samples first:1
```

### Run on your own data

**Reads and cohort.** Single-end reads live at
`<raw_dir>/<sample>.fastq.gz` (default `raw_dir = "test/fixtures/raw"`,
fixture samples `S1`, `S2`); with `paired = true` they are
`<raw_dir>/<sample>_1.fastq.gz` and `<raw_dir>/<sample>_2.fastq.gz`. Sample
names are declared in `[[sample_groups]]` in `main.oxoflow`; select a
per-run cohort with `--samples @samples.tsv` (TSV with `name` and
comma-separated `samples`) or filter with `--samples S1,S2`:

```tsv
name	samples
cohort	P1,P2
```

**Reference files (default BWA path).** Mandatory keys are `reference`
(genome FASTA), `fai` (writable FASTA index), `bwa_index` (index prefix),
`chrom_sizes`, `gtf`, `gene_bed` and `tss_bed`; `blacklist` is optional
(empty disables `-L` filtering). For paired-end set `paired=true`; for
alternate aligners set `aligner=bowtie2|chromap|star` and the matching
index key (`bowtie2_index`, `chromap_index`, `star_index`). All can be
overridden without editing the workflow:

```bash
oxo-flow dry-run main.oxoflow --samples @samples.tsv \
    --arg raw_dir=/data/project/reads \
    --arg reference=/data/ref/genome.fa \
    --arg fai=/data/ref/genome.fa.fai \
    --arg bwa_index=/data/ref/bwa_index/genome.fa \
    --arg chrom_sizes=/data/ref/genome.fa.sizes \
    --arg gtf=/data/ref/genes.gtf \
    --arg gene_bed=/data/ref/gene.bed \
    --arg tss_bed=/data/ref/tss.bed \
    --arg out_dir=/data/project/results
# replace dry-run with run (add -j 8 / --samples as needed)
oxo-flow run main.oxoflow -j 8 --samples @samples.tsv \
    --arg raw_dir=/data/project/reads \
    --arg reference=/data/ref/genome.fa \
    --arg fai=/data/ref/genome.fa.fai \
    --arg bwa_index=/data/ref/bwa_index/genome.fa \
    --arg chrom_sizes=/data/ref/genome.fa.sizes \
    --arg gtf=/data/ref/genes.gtf \
    --arg gene_bed=/data/ref/gene.bed \
    --arg tss_bed=/data/ref/tss.bed \
    --arg out_dir=/data/project/results
```

If you have compressed references or a BWA tarball, use the convenience
keys instead of pre-unpacking: `gtf_src` (decompresses to `gtf`),
`gene_bed_src`, `tss_bed_src`, `bwa_index_src` (`.tar.gz` unpacked to the
canonical `results/genome/index/bwa/index.fa` prefix), or `gff` with `gtf`
empty (GFFREAD conversion). `prepare_reference = true` builds the BWA index
and chrom sizes from `reference`. `macs_gsize = ""` switches to the khmer
estimate at `read_length`; the default `2.7e9` suits GRCh37/38 at 50 bp.
Merged-replicate analysis is described under
[Merged-replicate analysis](#merged-replicate-analysis).

### Outputs and QC

Representative deliverables under `out_dir` (paths below use the default
`out_dir = "results"`):

- `results/fastqc/` and `results/trimgalore/` — raw FastQC reports and
  Trim Galore QC/logs plus the trimmed FASTQs
  (`results/trimgalore/{sample}_trimmed.fq.gz` for single-end;
  `results/trimgalore/{sample}_1_val_1.fq.gz` and
  `results/trimgalore/{sample}_2_val_2.fq.gz` for paired-end), which
  `trimgalore` always publishes (see Known divergences).
- `results/bwa/library/` — per-sample alignment BAMs and
  `results/bwa/library/samtools_stats/` (`.stats`, `.flagstat`,
  `.idxstats`); alternative aligners also write their BAMs there.
  Bowtie2 and STAR write logs under `results/bwa/library/log/`
  (`{sample}.bowtie2.log`; STAR `{sample}.Log.final.out`,
  `{sample}.Log.out`, `{sample}.Log.progress.out`); Chromap writes only the
  BAM (no log file in that directory).
- `results/bwa/merged_library/` — merged/deduplicated/filtered BAMs
  (`{sample}.mLb.clN.sorted.bam`),
  `results/bwa/merged_library/samtools_stats/`, and Picard
  mark-duplicate metrics in `results/bwa/merged_library/picard_metrics/`;
  that directory also holds the `CollectMultipleMetrics` metrics tables
  and `results/bwa/merged_library/picard_metrics/pdf/` PDFs when
  `skip_picard_metrics = false` (SE only). Merged pseudo-sample files for
  `_REP\d+` groups appear under the merged base names when
  `merged_samples` is set and `skip_merge_replicates = false`.
- `results/bwa/merged_library/bigwig/` (bedGraph, bigWig, `scale/`),
  `results/bwa/merged_library/deeptools/plotprofile/` (profile/heatmap
  PDFs and matrices), and
  `results/bwa/merged_library/deeptools/plotfingerprint/` (PDF plus
  raw-counts and qcmetrics tables) — default QC tracks/plots;
  `deeptools_plots` is skipped when `skip_plot_profile = true`, and
  `plotfingerprint` when `skip_plot_fingerprint = true`.
- `results/bwa/merged_library/macs2/broad_peak/` — broad-peak calls
  (`{sample}.mLb.clN_peaks.broadPeak`,
  `{sample}.mLb.clN_peaks.gappedPeak`, `{sample}.mLb.clN_peaks.xls`; no
  `.pdf` is a `macs2_callpeak` output) and HOMER annotation
  (`results/bwa/merged_library/macs2/broad_peak/{sample}.mLb.clN_peaks.annotatePeaks.txt`).
  `results/bwa/merged_library/macs2/broad_peak/qc/` holds FRiP scores
  (`{sample}.FRiP.txt`), peak-count/FRiP MultiQC TSVs when
  `multiqc_custom_peaks = true`, and the MACS2/HOMER R QC summaries and
  plots (`macs2_peak.mLb.clN.*`, `macs2_annotatePeaks.mLb.clN.*`) when
  `skip_peak_qc = false` (and `skip_peak_annotation = false`).
  `results/bwa/merged_library/macs2/broad_peak/consensus/` (consensus
  BED/SAF/boolean matrix/UpSet PDF and featureCounts) runs when
  `skip_consensus_peaks = false` with ≥ 2 samples, and
  `results/bwa/merged_library/macs2/broad_peak/consensus/deseq2/`
  additionally requires `skip_deseq2_qc = false`.
- Gated QC branches: `results/bwa/merged_library/preseq/` when
  `skip_preseq = false`; `results/bwa/merged_library/ataqv/broad_peak/`
  (`{sample}.ataqv.json`, `html/index.html`) when `skip_ataqv = false`
  (SE only); `results/igv/broad_peak/` sessions/lists when
  `skip_igv = false`.
- `results/genome/` — reference-preparation outputs when their branches
  run: `genome.fa.include_regions.bed` (mitochondrial/blacklist filter),
  `kmers.txt` (khmer genome-size estimate), `genome.fa.autosomes.txt`
  (ataqv), `index/ref.gtf` (GFFREAD), and
  `results/genome/index/bwa/index.fa.{amb,ann,bwt,pac,sa}` (unpacked from
  `bwa_index_src` by `ref::untar_bwa_index`). Separately,
  `prepare_reference = true` writes the BWA index at the configured
  `bwa_index` prefix (`{config.bwa_index}.{amb,ann,bwt,pac,sa}`) and
  FASTA index / chrom sizes at `config.fai` / `config.chrom_sizes`.
- `results/multiqc/multiqc_report.html` (+ `multiqc_data/`,
  `multiqc_plots/`) — combined report, skipped when
  `skip_multiqc = true`.

**QC checklist before interpreting peaks:**

- **Library quality:** FastQC/Trim Galore, Picard mark-duplicate and
  alignment/quality metrics (`skip_picard_metrics = false` for
  `CollectMultipleMetrics`), and preseq complexity
  (`skip_preseq = false`).
- **Signal enrichment:** FRiP scores, peak counts, MACS2/HOMER R QC plots
  (`skip_peak_qc = false`), deepTools fingerprint/profile/heatmap, and
  read distribution across TSS.
- **Mitochondrial filtering / blacklist:** confirm `blacklist` include-
  region semantics (empty disables `-L`) or `raw_blacklist` and/or
  `mito_name` (either key alone activates
  `mito::genome_blacklist_regions`; `mito_name` drops chrM unless
  `keep_mito = true`). **No control/input-sample channel is supported:**
  peak calling is treatment-only (`macs2_callpeak` passes `--treatment`
  only, with no `--control`); this is a port limitation.
- **Replicates/consensus:** DESeq2 sample-distance/PCA QC is the only
  replicate-clustering output and requires `skip_consensus_peaks = false`
  AND `skip_deseq2_qc = false` with ≥ 2 samples; consensus peak counts and
  featureCounts require `skip_consensus_peaks = false` (≥ 2 samples).
  These branches are off on the default path. Merged-replicate runs must
  set `merged_samples` and leave `skip_merge_replicates = false`.

### Configuration

All 54 `[config]` keys are listed below with defaults and units/allowed
values; see the Gated branches table for the keys that enable optional
branches and for the corresponding rule lists.

#### Reference inputs and preparation

| key | default | allowed / units / notes |
|---|---|---|
| `reference` | "test/fixtures/genome/genome.fa" | path; genome FASTA (read-only allowed) |
| `fai` | "test/fixtures/genome/genome.fa.fai" | path; FASTA index; must be writable when `prepare_reference=true` (getchromsizes writes here, never beside the input) |
| `bwa_index` | "test/fixtures/genome/genome.fa" | path prefix; BWA index files `<prefix>.{amb,ann,bwt,pac,sa}` |
| `bwa_index_src` | (empty) | path; optional `.tar.gz`; when set `ref::untar_bwa_index` unpacks it to the canonical prefix `results/genome/index/bwa/index.fa` (bwa_index ignored) |
| `gtf` | "test/fixtures/genome/genes.gtf" | path; canonical uncompressed GTF consumed by HOMER/consensus |
| `gtf_src` | (empty) | path; optional `.gz` source; `ref::gunzip_gtf` decompresses it to `gtf` |
| `gff` | (empty) | path; optional GFF3; with `gtf` empty, `ref::gffread` converts it to `results/genome/index/ref.gtf` |
| `gene_bed` | "test/fixtures/genome/gene.bed" | path; canonical gene BED (deepTools/QC) |
| `gene_bed_src` | (empty) | path; optional `.gz` source; `ref::gunzip_gene_bed` decompresses to `gene_bed` |
| `tss_bed` | "test/fixtures/genome/tss.bed" | path; canonical TSS BED (deepTools/ataqv) |
| `tss_bed_src` | (empty) | path; optional `.gz` source; `ref::gunzip_tss_bed` decompresses to `tss_bed` |
| `chrom_sizes` | "test/fixtures/genome/genome.fa.sizes" | path; chromosome sizes file |
| `blacklist` | (empty) | path; optional include-regions BED (ENCODE blacklist + chrM complement); empty disables `-L` filtering |
| `prepare_reference` | false | bool; build BWA index + chrom sizes from `reference` (also gates `ref::config_path_guard`) |
| `raw_blacklist` | (empty) | path; raw blacklist BED; with `raw_blacklist` and/or `mito_name` set, `mito::genome_blacklist_regions` builds include-regions (complement of the raw blacklist over `chrom_sizes`, or the full genome if unset) and drops chrM when `mito_name` is set unless `keep_mito=true`; either key alone activates the rule |
| `mito_name` | (empty) | string; mitochondrial contig name (e.g. `chrM`); enables mitochondrial filtering (needs `chrom_sizes`) |
| `keep_mito` | false | bool; keep mitochondrial reads when `mito_name` is set |
| `bowtie2_index` | (empty) | path prefix; Bowtie2 index (required for `aligner="bowtie2"`) |
| `chromap_index` | (empty) | path; Chromap index file (required for `aligner="chromap"`; built once by `alt::chromap_index` from `reference` or reused if newer) |
| `star_index` | (empty) | directory; STAR genome index (required for `aligner="star"`) |

#### Input, cohort and output

| key | default | allowed / units / notes |
|---|---|---|
| `out_dir` | "results" | directory; output root (relative or absolute inside/outside workdir supported) |
| `raw_dir` | "test/fixtures/raw" | directory; single-end reads `<raw_dir>/<sample>.fastq.gz`; paired mode `<sample>_1.fastq.gz`/`_2.fastq.gz` |
| `paired` | false | bool; false = single-end (default), true = paired-end branch |
| `multiqc_custom_peaks` | false | bool; emit MULTIQC_CUSTOM_PEAKS peak-count/FRiP TSVs |
| `skip_merge_replicates` | false | bool; skip merged-replicate analysis even when `merged_samples` is set (see Gated branches; default false) |
| `merged_samples` | (empty) | comma list; base names of `_REP\d+` replicate groups to merge (empty = none) |

#### Peaks, QC and resources

| key | default | allowed / units / notes |
|---|---|---|
| `macs_gsize` | "2.7e9" | float/string; MACS2 effective genome size (default `2.7e9` = GRCh37/38 @ 50 bp); empty `""` enables khmer auto-estimate at `read_length` |
| `read_length` | 50 | int; read length (bp) used as khmer k-mer size for the genome-size estimate |
| `picard_xmx_gb` | 8 | int; Picard Java heap ceiling (GB) |
| `narrow_peak` | false | bool; only `false` (broad peaks) is supported; `true` fails closed |
| `broad_cutoff` | 0.1 | float; MACS2 `--broad-cutoff` fraction (0-1) |
| `fragment_size` | 200 | int; expected fragment size (bp) |
| `fingerprint_bins` | 500000 | int; number of bins for deepTools plotFingerprint |
| `min_trimmed_reads` | 10000 | int; **unused/not ported** — accepted for upstream config compatibility only; no rule reads it, and low-depth samples are neither dropped nor failed |
| `keep_dups` | false | bool; keep duplicate reads in BAMTools filtering |
| `keep_multi_map` | false | bool; keep multi-mapping reads in BAMTools filtering |
| `save_trimmed` | false | bool; **unused/not ported** — accepted for upstream config compatibility only; `trimgalore` always publishes trimmed FASTQs regardless of this value |
| `aligner` | "bwa" | `bwa` (default), `bowtie2`, `chromap`, `star` (alternate aligners single-end only) |
| `min_reps_consensus` | 1 | int; minimum replicates for consensus peaks |
| `deseq2_vst` | true | bool; variance stabilizing transformation for DESeq2 QC |

#### Step skip flags

| key | default | allowed / units / notes |
|---|---|---|
| `skip_fastqc` | false | bool; skip raw `fastqc` (default false) |
| `skip_qc` | false | bool; upstream compatibility flag; in this port it only suppresses raw `fastqc` (same gate as `skip_fastqc`; default false) |
| `skip_trimming` | false | bool; skip `trimgalore`; aligners then read raw FASTQ (default false) |
| `skip_plot_profile` | false | bool; skip the `deeptools_plots` profile/heatmap rule (default false) |
| `skip_plot_fingerprint` | false | bool; skip `plotfingerprint`/`pe::plotfingerprint_pe` (default false) |
| `skip_multiqc` | false | bool; skip `multiqc`/`pe::multiqc_pe` (default false) |
| `skip_preseq` | true | bool; skip `qce::preseq_lcextrap` (default true; see Gated branches) |
| `skip_picard_metrics` | true | bool; skip `qce::picard_collectmultiplemetrics` (default true; see Gated branches; SE only) |
| `skip_ataqv` | true | bool; skip `qce::get_autosomes`/`qce::ataqv`/`qce::mkarv` (default true; see Gated branches; SE only) |
| `skip_igv` | true | bool; skip `qce::igv` (default true; see Gated branches) |
| `skip_consensus_peaks` | true | bool; skip consensus/featureCounts/DESeq2 branch (default true; see Gated branches) |
| `skip_peak_qc` | true | bool; skip MACS2/HOMER R QC plots (default true; see Gated branches; also requires `skip_peak_annotation = false`) |
| `skip_deseq2_qc` | true | bool; skip `cons::deseq2_qc` within the consensus branch (default true; see Gated branches) |
| `skip_peak_annotation` | false | bool; skip HOMER annotation (default HOMER rules, consensus twins and their QC plots; see Gated branches; default false) |

## Gated branches

Each non-default branch below is `[[include]]`d from `modules/` and gated
by a `when` condition on a `[config]` key (defaults and activation values are in the table).
Nothing from a gated branch runs unless its key is set, and a
`dry-run`/`run` shows exactly which branch a toggle activates.

| config key(s) | default | branch (rules) | upstream equivalent |
|---|---|---|---|
| `paired = true` | `false` | paired-end: `pe::fastqc_pe`, `pe::trimgalore_pe`, `pe::bwa_mem_pe`, `pe::bamtools_filter_pe`, `pe::pe_name_sort_remove_orphans`, `pe::bedtools_genomecov_pe`, `pe::plotfingerprint_pe`, `pe::multiqc_pe` (8) | PE input path + BAM_SORT_STATS_ORPHANS (name sort + orphan removal) |
| `aligner = "bowtie2"` / `"chromap"` / `"star"` | `bwa` | `alt::bowtie2_align` / `alt::chromap_index` + `alt::chromap_align` / `alt::star_align` (4, SE only) | BOWTIE2_ALIGN / CHROMAP_INDEX + CHROMAP_CHROMAP / STAR_ALIGN |
| `prepare_reference = true` or `aligner = "chromap"` | `false` | `ref::config_path_guard` (preflight, no output; Chromap branch is SE only) | canonical collision guard before `bwa_index` / `custom_getchromsizes` / `chromap_index` |
| `prepare_reference = true` | `false` | `ref::bwa_index`, `ref::custom_getchromsizes` (2; `bwa_index` only when `aligner = "bwa"` and `bwa_index_src = ""`) | BWA_INDEX, CUSTOM_GETCHROMSIZES (prepare_genome) |
| `macs_gsize = ""` | `2.7e9` | `ref::khmer_uniquekmers` (1) | KHMER_UNIQUEKMERS (prepare_genome — genome-size auto-estimate at `read_length`) |
| `mito_name = "chrM"` or `raw_blacklist = "<bed>"` | `""` (and `raw_blacklist = ""`) | `mito::genome_blacklist_regions` (1) | GENOME_BLACKLIST_REGIONS (mitochondrial filtering) |
| `skip_preseq = false` | `true` | `qce::preseq_lcextrap` (1) | PRESEQ_LCEXTRAP |
| `skip_picard_metrics = false` | `true` | `qce::picard_collectmultiplemetrics` (1, SE only) | PICARD_COLLECTMULTIPLEMETRICS |
| `skip_ataqv = false` | `true` | `qce::get_autosomes`, `qce::ataqv`, `qce::mkarv` (3, SE only) | GET_AUTOSOMES, ATAQV_ATAQV, ATAQV_MKARV |
| `skip_peak_qc = false` | `true` | `qce::plot_macs2_qc`, `qce::plot_homer_annotatepeaks` (2; both also require `skip_peak_annotation = false`) | PLOT_MACS2_QC, PLOT_HOMER_ANNOTATEPEAKS |
| `skip_igv = false` | `true` | `qce::igv` (1) | IGV |
| `multiqc_custom_peaks = true` | `false` | `qce::multiqc_custom_peaks` (1) | MULTIQC_CUSTOM_PEAKS |
| `skip_consensus_peaks = false` | `true` | `cons::macs2_consensus`, `cons::homer_annotatepeaks_consensus` (GTF branch, default; the GFF twin `cons::homer_annotatepeaks_consensus_gff` runs instead when `gtf` is empty and `gff` is set — the HOMER twins are mutually exclusive), `cons::subread_featurecounts` (+3 rules; needs ≥ 2 samples; both HOMER consensus rules are off when `skip_peak_annotation = true`) | MACS2_CONSENSUS_PEAKS, HOMER_ANNOTATEPEAKS, SUBREAD_FEATURECOUNTS |
| `skip_deseq2_qc = false` | `true` | `cons::deseq2_qc` (+1 rule, only when `skip_consensus_peaks = false`; needs ≥ 2 samples; +4 total with consensus) | DESEQ2_QC |
| `merged_samples = "S1,S2"` with `skip_merge_replicates = false` | `merged_samples = ""` (`skip_merge_replicates = false`) | `merge_replicates` (1 rule, one instance per declared `_REP\d+` group) plus the merged pseudo-sample instances of the downstream chain (`macs2_callpeak`, `homer_annotatepeaks`, `frip_score`, bigWig, deepTools, `plotfingerprint`, `multiqc_custom_peaks`, MultiQC, IGV; consensus and sample-list-only QC stay per declared sample) | MERGED_REPLICATE_* analysis (see [Merged-replicate analysis](#merged-replicate-analysis)) |
| `gtf_src` / `gff` (with `gtf` empty) / `gene_bed_src` / `tss_bed_src` / `bwa_index_src` | see Configuration | `ref::gunzip_gtf` / `ref::gffread` / `ref::gunzip_gene_bed` / `ref::gunzip_tss_bed` / `ref::untar_bwa_index` (5), plus the GFF HOMER twins `homer_annotatepeaks_gff` (annotation on) / `cons::homer_annotatepeaks_consensus_gff` (annotation and consensus on) (2) | GUNZIP_GTF, GFFREAD, GUNZIP_GENE_BED, GUNZIP_TSS_BED, UNTAR_BWA_INDEX, HOMER_ANNOTATEPEAKS (prepare_genome) |
| `skip_peak_annotation = true` | `false` | turns off HOMER annotation (`homer_annotatepeaks`/GFF twin and the consensus HOMER twins), which also suppresses `qce::plot_homer_annotatepeaks` and (by its gate) `qce::plot_macs2_qc` | `params.skip_peak_annotation` |

Where an upstream branch runs by default (`--save_reference`, ataqv,
Picard metrics, IGV, consensus/DESeq2, R QC plots), this port ships it
**off** so the default plan stays the minimal main path; enabling a
branch normally takes one config flag (the consensus/DESeq2 branch also
needs `skip_deseq2_qc = false`, and merged replicates need declared
`_REP\d+` samples plus `merged_samples`). See
[Known divergences](#known-divergences).

**Verification scope**: the default single-end `aligner=bwa` path (15 rules, 29 rule instances on the fixture cohort) is live-verified. The non-default branches (38 non-default rule names, including `merge_replicates`) are ported and executed offline with deterministic stubs in `test/run_branches.py` and `test/test_audit_fixes.py` (see Test; the `config_path_guard` branch, for example, is exercised in `test/test_audit_fixes.py`); they are not part of the default live run. Enable them with their config keys, e.g. `oxo-flow run main.oxoflow --arg skip_picard_metrics=false --arg skip_igv=false`; a per-run profile can be passed with `--profile <name>` using a profile file you provide.

## Fidelity

Ported with upstream defaults: `aligner=bwa`, single-end, `narrow_peak=false`
(broad peaks), treatment-only peak calling (no control samples). One row per
upstream process; steps not ported are listed with reasons. `when`-gated
rules carry the gate in the Notes column.

| Upstream process | oxo-flow rule | Tool (version) | Notes |
|---|---|---|---|
| FASTQC | `fastqc` / `pe::fastqc_pe` | fastqc 0.11.9 | identical command (`--quiet --threads`); PE variant in the paired branch |
| TRIMGALORE | `trimgalore` / `pe::trimgalore_pe` | trim-galore 0.6.7 | identical command (`--fastqc --cores 8 --gzip`); PE variant uses `--paired` + `_val_1/2` outputs |
| FASTQ_FASTQC_UMITOOLS_TRIMGALORE (UMITOOLS_EXTRACT) | — | — | **not ported** — dead code at 2.1.2: the workflow hardcodes `with_umi=false`, the branch can never fire |
| BWA_MEM | `bwa_mem` / `pe::bwa_mem_pe` | bwa 0.7.17, samtools 1.16.1 | `-M -R '@RG...'` with expanded `SM` (strips `_T[0-9]*` suffix in both SE/PE), secondary-alignment filter `-F 0x0100`; `envs/bwa-samtools.yaml`; trimmed/raw and prebuilt/tar index selection |
| BOWTIE2_ALIGN | `alt::bowtie2_align` | bowtie2 2.4.5, samtools 1.16.1 | `bowtie2 -x/-U --threads` with read-group flags → SAM→BAM filter; when `aligner = "bowtie2"` |
| CHROMAP_INDEX | `alt::chromap_index` | chromap 0.2.3 | declared single index builder from `config.reference` into `config.chromap_index` (reuses an existing index at least as new as the reference; builds in per-rule scratch and publishes atomically); when `aligner = "chromap"` |
| CHROMAP_CHROMAP | `alt::chromap_align` | chromap 0.2.3, samtools 1.16.1 | `-l 2000 --Tn5-shift --low-mem`; consumes the declared `config.chromap_index` output from `alt::chromap_index` and stages `{sample}.sam` in per-rule scratch; when `aligner = "chromap"` |
| STAR_ALIGN | `alt::star_align` | star 2.6.1d | identical (EndToEnd, `--alignIntronMax 1`, unsorted BAM); when `aligner = "star"` |
| BAM_SORT_STATS_SAMTOOLS (SAMTOOLS_SORT + SAMTOOLS_INDEX + SAMTOOLS_STATS + SAMTOOLS_FLAGSTAT + SAMTOOLS_IDXSTATS) | `samtools_sort_stats` / `pe::pe_name_sort_remove_orphans` | samtools 1.17 | identical commands, folded into one rule (same env); PE adds name sort → `bampe_rm_orphan.py --only_fr_pairs` → coordinate sort (upstream BAM_SORT_STATS_ORPHANS) |
| PICARD_MERGESAMFILES_LIBRARY | `picard_mergesamfiles` / `pe::bwa_mem_pe` | picard 3.0.0 | upstream symlink branch for single-library samples replicated; absolute-safe source resolution so an absolute `config.out_dir` links to the real path (not `$PWD/$abs`); multi-library merge (actual MergeSamFiles) not expressible — no library source in oxo-flow |
| BAM_MARKDUPLICATES_PICARD (PICARD_MARKDUPLICATES + SAMTOOLS_INDEX + SAMTOOLS_STATS + SAMTOOLS_FLAGSTAT + SAMTOOLS_IDXSTATS) | `picard_markduplicates` | picard 3.0.0, samtools 1.17 | identical commands (`--ASSUME_SORTED --REMOVE_DUPLICATES false`, `XMX` heap sizing); combined conda env |
| BAMTOOLS_FILTER + SAMTOOLS_INDEX + BAM_STATS_SAMTOOLS (SAMTOOLS_STATS + SAMTOOLS_FLAGSTAT + SAMTOOLS_IDXSTATS) | `bamtools_filter` / `pe::bamtools_filter_pe` | bamtools 2.5.2, samtools 1.17 | identical (`-F 0x004`, conditional `-F 0x0400` when `keep_dups=false`, `-q 1` when `keep_multi_map=false`, optional `-L blacklist`, `assets/bamtools_filter_{se,pe}.json`); PE adds `-f 0x001 -F 0x0008` |
| MACS2_CALLPEAK | `macs2_callpeak` | macs2 2.2.7.1 | identical (`--keep-dup all --nomodel --broad --broad-cutoff 0.1`, `gsize` from config, `--format BAM` for single-end / `--format BAMPE` for paired-end per upstream `meta.single_end ? 'BAM' : 'BAMPE'`) |
| HOMER_ANNOTATEPEAKS | `homer_annotatepeaks` / `homer_annotatepeaks_gff` / `cons::homer_annotatepeaks_consensus` / `cons::homer_annotatepeaks_consensus_gff` | homer 4.11 | identical (`-gid -gtf`); complementary GTF vs GFFREAD-derived `ref.gtf` twins; consensus variants annotate the consensus BED, when `skip_consensus_peaks = false` and `skip_peak_annotation = false` (default) |
| FRIP_SCORE | `frip_score` | bedtools 2.30.0, samtools 1.17 | identical (intersectBed `-f 0.20`, flagstat `mapped` fraction); flagstat staged in per-rule scratch (no undeclared sidecar beside the input BAM), numeric mapped-count validation |
| BEDTOOLS_GENOMECOV | `bedtools_genomecov` / `pe::bedtools_genomecov_pe` | bedtools 2.30.0 | identical (`-bg -scale 1e6/reads -fs fragment_size`, sort); PE uses `-pc` instead of `-fs` (upstream) |
| UCSC_BEDGRAPHTOBIGWIG | `ucsc_bedgraphtobigwig` | ucsc-bedgraphtobigwig 445 | identical |
| BIGWIG_PLOT_DEEPTOOLS (COMPUTEMATRIX scale-regions + reference-point, PLOTPROFILE, PLOTHEATMAP) | `deeptools_plots` | deeptools 3.5.1 | identical args (regionBodyLength 1000, ±3000, `--missingDataAsZero --skipZeros --smartLabels`) |
| MERGED_LIBRARY_DEEPTOOLS_PLOTFINGERPRINT | `plotfingerprint` / `pe::plotfingerprint_pe` | deeptools 3.5.1 | identical (`--extendReads fragment_size`); PE omits `--extendReads` (upstream); MultiQC 1.13 parses both raw-counts and qcmetrics outputs (narrowed search pattern, see Known divergences) |
| MULTIQC | `multiqc` / `pe::multiqc_pe` | multiqc 1.13 | upstream mechanism replicated in private scratch: `multiqc_config.yml` plus a `results -> config.out_dir` symlink, `multiqc -f .`; config `path_filters` adapted to this port's `./results/` layout and work for relative or absolute out_dir; PE adds the PE fastqc/trimgalore patterns |
| BWA_INDEX | `ref::bwa_index` | bwa 0.7.17 | identical (`bwa index -p`); when `prepare_reference = true` and `aligner = "bwa"` with `bwa_index_src = ""` (default false — port takes pre-built indexes) |
| CUSTOM_GETCHROMSIZES / CUSTOM_GENOME_FASTA_INDEX (prepare_genome) | `ref::custom_getchromsizes` | samtools 1.17 (envs/samtools.yaml pin) | `samtools faidx` on a scratch symlink to `config.reference` (never writes beside a read-only reference), `cut -f 1,2` into `config.fai` and `config.chrom_sizes`; when `prepare_reference = true` |
| GENOME_BLACKLIST_REGIONS (mitochondrial filtering) | `mito::genome_blacklist_regions` | bedtools 2.30.0 | sortBed/complementBed over `config.raw_blacklist` (or full genome when unset), then optional chrM drop (`config.mito_name`, `keep_mito`); when either `mito_name` or `raw_blacklist` is set; consumed via `-L` by `bamtools_filter` |
| PRESEQ_LCEXTRAP | `qce::preseq_lcextrap` | preseq 3.1.2 | identical (`-verbose -bam -seed 1`; `-pe` when paired); when `skip_preseq = false` |
| PICARD_COLLECTMULTIPLEMETRICS | `qce::picard_collectmultiplemetrics` | picard 3.0.0 | identical (4 metrics + 4 PDFs into `picard_metrics/{,pdf}/`; SE only); when `skip_picard_metrics = false` |
| GET_AUTOSOMES + ATAQV_ATAQV + ATAQV_MKARV | `qce::get_autosomes`, `qce::ataqv`, `qce::mkarv` | python 3.8.3, ataqv 1.3.1 | identical commands (`--ignore-read-groups`, mitochondrial-reference-name when `mito_name`; mkarv HTML index with absolute-safe json links for absolute `out_dir`); when `skip_ataqv = false` (SE only) |
| PLOT_MACS2_QC / PLOT_HOMER_ANNOTATEPEAKS | `qce::plot_macs2_qc` / `qce::plot_homer_annotatepeaks` | `envs/r-macs2-qc.yaml` | scripts copied verbatim from upstream `bin/`; when `skip_peak_qc = false` and `skip_peak_annotation = false` |
| MULTIQC_CUSTOM_PEAKS | `qce::multiqc_custom_peaks` | multiqc headers | identical count/FRiP TSVs (`assets/multiqc/` headers copied verbatim); when `multiqc_custom_peaks = true` (port-only switch; upstream always emits) |
| IGV | `qce::igv` | python 3.8.3 | `igv_files_to_session.py` copied verbatim, `--path_prefix '../../'`; when `skip_igv = false`; per-sample tracks from `config.samples_list`, merged tracks only when `merged_samples` is set and the merge branch is on, consensus BED only when `skip_consensus_peaks = false` (one `mLb_*` set — see below) |
| MACS2_CONSENSUS_PEAKS | `cons::macs2_consensus` | `envs/macs2-consensus.yaml` | `sort + mergeBed -c 2,3,4,5,6,7,8,9 -o collapse...` → `macs2_merged_expand.py --min_replicates` → BED/SAF/UpSet plot (bin scripts verbatim); when `skip_consensus_peaks = false`, needs ≥ 2 samples |
| SUBREAD_FEATURECOUNTS | `cons::subread_featurecounts` | subread 2.0.1 | identical (`-F SAF -O --fracOverlap 0.2 -s 0`, `-p` when paired); when `skip_consensus_peaks = false` |
| DESEQ2_QC | `cons::deseq2_qc` | `envs/deseq2.yaml` | `deseq2_qc.r` verbatim (`--id_col 1 --count_col 7`, `--vst TRUE` when `deseq2_vst`); when `skip_consensus_peaks = false` and `skip_deseq2_qc = false` |
| PICARD_MERGESAMFILES / BAM_MARKDUPLICATES_PICARD / BAM_BEDGRAPH_BIGWIG_BEDTOOLS_UCSC / BAM_PEAKS_CALL_QC_ANNOTATE_MACS2_HOMER / BED_CONSENSUS_QUANTIFY_QC_BEDTOOLS_FEATURECOUNTS_DESEQ2 (aliased `MERGED_REPLICATE_*`) | `merge_replicates` + the same downstream rules | picard 3.0.0, samtools 1.17, macs2 2.2.7.1, homer 4.11, bedtools 2.30.0, deepTools 3.5.1 | **ported** via oxo-flow `input_groups`: `merge_replicates` folds per-replicate BAMs by base id (`_REP\d+$` suffix), re-runs MarkDuplicates with `--REMOVE_DUPLICATES true` on the merged set (plus metrics), and writes the merged BAM to the canonical `{sample}.mLb.clN.sorted.bam` path; the regular chain then runs on merged AND per-replicate inputs (equivalent commands via oxo-flow). when `skip_merge_replicates = false` (default) and `merged_samples` is non-empty; see "Merged-replicate analysis" below for semantics and deviations |
| INPUT_CHECK (samplesheet_check) | — | — | **not ported** — pipeline plumbing; oxo-flow provides native `[[sample_groups]]` declaration + `validate` |
| DUMP_SOFTWARE_VERSIONS | — | — | **not ported** — pipeline plumbing; oxo-flow has native version/audit mechanisms |
| PREPARE_GENOME: GFFREAD, GUNZIP, UNTAR | `ref::gffread` / `ref::gunzip_gtf` / `ref::gunzip_gene_bed` / `ref::gunzip_tss_bed` / `ref::untar_bwa_index` | gffread 0.12.1 / gzip 1.13 (envs/core.yaml) / tar 1.34 | **ported** (when-gated): GFF3→GTF (upstream GFFREAD, `--keep-exon-attrs -F -T`, GTF written to `results/genome/index/ref.gtf` and declared by the GFF HOMER twins), `.gz` decompression (upstream GUNZIP semantics: `gzip -cd` — not `gunzip`, which preserves original group ownership), index tarball unpacking to the canonical declared prefix `results/genome/index/bwa/index.fa.{amb,ann,bwt,pac,sa}` (archive names/layouts normalized; declared inputs of `bwa_mem`/`bwa_mem_pe`). Activated by `gtf_src` / `gff` / `gene_bed_src` / `tss_bed_src` / `bwa_index_src` |
| PREPARE_GENOME: KHMER_UNIQUEKMERS | `ref::khmer_uniquekmers` | khmer 3.0.0a3 | **ported** — genome-size auto-estimate at `params.read_length`, wired into MACS2_CALLPEAK exactly as upstream (`if (!params.macs_gsize)` → khmer → `--gsize`); activate with `macs_gsize = ""` (upstream semantics: empty value = estimate); when gate `config.macs_gsize == ''` |

### Known divergences

- **Branches that upstream runs by default ship OFF here**: ataqv,
  Picard metrics, IGV, consensus peaks/DESeq2 and the R QC plots all run on
  the upstream default path; this port gates them behind
  `skip_ataqv`/`skip_picard_metrics`/`skip_igv`/`skip_consensus_peaks`/
  `skip_peak_qc` (default `true` = off) so the default plan stays the
  minimal main path. `skip_preseq = true` matches the upstream default
  (preseq is off there too). Enabling a branch normally takes one config
  flag; the consensus/DESeq2 branch also needs `skip_deseq2_qc = false`,
  and merged-replicate analysis needs declared `_REP\d+` samples plus a
  non-empty `merged_samples`. The live-verified run covers only this
  15-rule default path.
- **No control/input-sample channel**: `macs2_callpeak` passes
  `--treatment` only and never `--control`; peak calling is treatment-only.
  Configure treatment samples only; there is no control-sample input or
  config key.
- **`min_trimmed_reads` is inert (not ported)**: accepted in `[config]`
  (default `10000`) for upstream config compatibility, but no rule reads
  it; samples with fewer trimmed reads are neither dropped nor failed.
- **`save_trimmed` is inert; trimmed FASTQs are always published**:
  accepted in `[config]` (default `false`) for upstream config
  compatibility, but `trimgalore` / `pe::trimgalore_pe` unconditionally
  publish trimmed FASTQs as alignment inputs
  (`results/trimgalore/{sample}_trimmed.fq.gz`, or
  `{sample}_1_val_1.fq.gz` / `{sample}_2_val_2.fq.gz` for paired-end);
  setting `save_trimmed = false` does not remove them.
- **Reference inputs**: upstream builds/derives the reference from
  `--genome` (iGenomes) at runtime; this port consumes pre-built files
  (`reference`, `fai`, `bwa_index` prefix, `gtf`, `gene_bed`, `tss_bed`,
  `chrom_sizes`, optional `blacklist`). `prepare_reference = true` instead
  generates the BWA index, FASTA `.fai` and chrom sizes from the FASTA (the
  fixture already ships them, so the rules report up-to-date there).
  `ref::custom_getchromsizes` runs `samtools faidx` on a symlink in per-rule
  scratch and publishes to `config.fai`/`config.chrom_sizes`, so a read-only
  `reference` directory is never mutated; set `fai` to a writable path when
  referencing a read-only FASTA. `ref::config_path_guard` runs first (before
  `bwa_index`, `custom_getchromsizes`, or `chromap_index` can declare/roll
  back an output) and fails closed if canonicalized `fai`, `chrom_sizes`, or
  `chromap_index` resolves to `config.reference` (including relative/absolute,
  symlink, or hard-link equivalents) or if two outputs resolve to the same
  path. A `bwa_index_src` tarball takes precedence
  over `bwa_index`: `untar_bwa_index` publishes the canonical
  `results/genome/index/bwa/index.fa.*` prefix and `bwa_mem`/`bwa_mem_pe`
  declare and read it.
- **ataqv and Picard metrics are SE-only**: both rules consume the
  single-end filtered `mLb.clN` BAM; the paired-end variants (over the
  `mLb.flT` orphan-removed BAM) are not ported — with `paired=true` the
  rules are skipped even when their `skip_*` gates are off.
- **Alternative aligners are single-end only** (`when` adds
  `!config.paired`): the paired branch is bwa-only, matching upstream's
  paired alignment options. Misconfigurations (e.g. `paired=true` with
  `aligner="star"`) surface as validation warnings via missing inputs.
  For Chromap, `alt::chromap_index` is a declared single-instance producer of
  `config.chromap_index` (input `config.reference`); `alt::chromap_align`
  declares that index as an input and stages `{sample}.sam` in per-rule
  scratch, so per-sample alignment instances never race to build or mutate the
  index or share a SAM path.
- **BWA read group**: both `bwa_mem` and `bwa_mem_pe` build the read group
  with `SM` expanded (a trailing `_T[0-9]*` suffix is stripped from the
  sample) via a double-quoted `RG` variable
  (`@RG\tID:{sample}\tSM:<expanded>\tPL:ILLUMINA\tLB:{sample}\tPU:1`) and
  pass `-R "$RG"`; the paired branch emits the full read group rather than
  upstream's minimal `@RG\tID:{sample}\tSM:{sample}`.
- **Gated inputs and skip flags are explicit contracts**: `bwa_mem`,
  `bwa_mem_pe` and the alternative aligners use the engine's alternative-input
  mode (`optional = "any"`) to accept trimmed (default) or raw
  (`skip_trimming = true`) FASTQ and pre-built or tar-extracted BWA indexes;
  each shell selects from config and validates the chosen files fail-closed.
  `multiqc` / `multiqc_pe` declare only unconditional core outputs as inputs
  and order every conditional producer (fastqc/trimgalore, deepTools plots,
  preseq, Picard metrics, ataqv, HOMER/QC plots, consensus/DESeq2, merged
  replicates, alternative aligners, custom peaks) through `depends_on` — a
  closed gate counts as satisfied and an open gate must complete, so every
  `skip_*` combination stays DAG-satisfiable.
- **Mitochondrial/blacklist filter ordering**: `bamtools_filter` and
  `bamtools_filter_pe` depend on `mito::genome_blacklist_regions` and fail
  closed if the configured `-L` BED is missing or empty. Duplicate and
  multi-mapper filtering follow the upstream `keep_dups` / `keep_multi_map`
  toggles (`-F 0x0400` / `-q 1` are omitted when the corresponding flag is
  true) in both SE and PE branches.
- **Per-rule scratch for sort/orphan steps**: `samtools_sort_stats` and
  `pe::pe_name_sort_remove_orphans` use `mktemp -d` scratch directories for
  `samtools sort -T` and name-sort/orphan intermediates, clear declared
  outputs before running, and fail closed when any declared output is empty.
- **Broad peaks only (`narrow_peak` rejected)**: `macs2_callpeak` and every
  downstream consumer are broadPeak-only. `narrow_peak = true` is rejected
  fail-closed by the `macs2_callpeak` shell with a clear error (no silent
  broad output under a narrow config); upstream's narrowPeak branch is not
  ported.
- **MultiQC config**: `path_filters`/`module_order` were trimmed to the
  ported steps; preseq/featureCounts/ataqv/DESeq2 sections appear when
  their branches are enabled (the PE MultiQC adds the PE fastqc/trimgalore
  logs). Report comment points at the upstream pipeline. MultiQC runs in
  private scratch with a `results -> config.out_dir` symlink so the
  `./results` path filters apply identically for relative, absolute and
  external out_dir.
- **MultiQC 1.13 plotFingerprint search pattern (compatibility shim)**:
  pinned MultiQC 1.13 parses deeptools outputs with content-based search
  patterns by default; its `deeptools/plotFingerprintOutRawCounts` parser
  expects the `#plotFingerprint --outRawCounts` header. The pre-existing
  `sp` override `fn: "*plotFingerprint*"` also matched
  `*.plotFingerprint.qcmetrics.txt`, so MultiQC 1.13 fed the qcmetrics file
  to the raw-counts parser and crashed
  (`ValueError: could not convert string to float: 'S2.mLb.clN'`), which
  strict mode correctly surfaced. This port narrows that override to
  `fn: "*plotFingerprint.raw.txt"`; the default content-based
  `deeptools/plotFingerprintOutQualityMetrics` pattern still finds the
  qcmetrics file. Real MultiQC 1.13 then exits 0 with both the Fingerprint
  plot (raw counts) and Fingerprint quality metrics sections in the report.
  No plotFingerprint outputs are excluded — `deeptools_plotfingerprint`
  still runs and produces both declared files; only the raw-counts search
  pattern is narrowed (verified with MultiQC 1.13 and the live
  deepTools 3.5.1 fixture result tree).
- **`macs_gsize`**: upstream keys it off the read-length genome block and
  auto-estimates via khmer when the value is empty; the port exposes it
  as `config.macs_gsize` (default `2.7e9`, the upstream GRCh37/38 @ 50 bp
  value). Setting `macs_gsize = ""` ports the upstream empty-value
  semantics: `ref::khmer_uniquekmers` estimates the size from the FASTA
  at `config.read_length` (upstream KHMER_UNIQUEKMERS) and macs2_callpeak
  reads it into `--gsize`. Divergence: upstream additionally consults the
  read-length keyed genome table (e.g. a non-empty `macs_gsize` there
  overrides khmer); the port uses the explicit `config.macs_gsize` value
  or the khmer estimate, nothing else.
- **IGV session lists one merged `mLb_*` track set**: upstream separates
  per-replicate and merged-replicate bigWigs/peaks into two IGV track sets
  (`mLb_*` vs `mLb_clN_*`); this port's `igv` rule lists per-sample tracks
  from `config.samples_list`, adds merged tracks only when
  `config.merged_samples` is set and `skip_merge_replicates` is off, and
  includes the consensus BED only when `skip_consensus_peaks` is off
  (ordered via `depends_on` on `cons::macs2_consensus`; a stale consensus
  directory is never read when the branch is off).
- **featureCounts is unstranded**: `-s 0` is passed explicitly (the
  upstream default); a `[SCI-FEATURECOUNTS-STRAND]` preflight hint may
  appear for the gated rule — informational.
- **`size_factors/` stays in the workdir**: upstream DESeq2_QC publishes
  the `size_factors` directory; the port leaves it in the rule workdir
  (not declared as an output) — documented, not lost.
- **Shared utility env**: `qce::multiqc_custom_peaks`
  (`modules/qc_extra.oxoflow`) runs in `envs/core.yaml` (coreutils, gawk,
  grep, gzip, sed, tar — the utility env replacing upstream's shell-only
  ubuntu:20.04 container); the rule is gated off by default
  (`multiqc_custom_peaks = false`).
- **Dry-run prints benign `input ✗` lines on the default plan**:
  `{sample}.mLb.clN.sorted.bam` is declared as an output of both
  `bamtools_filter` (per-sample chain, runs) and `merge_replicates`
  (merged-replicate chain, off with the default empty `merged_samples`),
  so a dry-run with no files on disk reports that path unresolved for
  20 instances (per-sample consumers such as `macs2_callpeak`,
  `bedtools_genomecov`, `frip_score`, `plotfingerprint`, their transitive
  bigWig/peak consumers, and gated-off `pe::`/`qce::` copies).
  `oxo-flow dry-run` still exits 0; a real run resolves the files.
- **Consensus branch needs ≥ 2 samples**: upstream filters the peak
  channel to `size() > 1`; with one sample the consensus rules would
  produce degenerate output.

## Merged-replicate analysis

Upstream's `MERGED_REPLICATE_*` branch (default ON) folds per-replicate
libraries into one merged BAM per sample and drives the whole downstream
chain (re-marking duplicates with `--REMOVE_DUPLICATES true`; bigWig,
MACS2/HOMER, consensus/DESeq2) from it. This port implements the same analysis with
oxo-flow's `input_groups` primitive — a declared pattern plus `group_by`
that folds matching files the same way `groupTuple()` does.

**How to use it** — declare replicate samples with the upstream `_REP\d+`
suffix convention (`S1_REP1`, `S1_REP2`, …) in your samplesheet, then pass
the base names of the replicate groups through `merged_samples` so the
MultiQC/IGV aggregation rules wait for the merged files:

```bash
# samples_replicates.csv: name,samples rows — one group per sample is fine
#   cohort,S1_REP1
#   cohort,S1_REP2
#   cohort,S2_REP1
#   cohort,S2_REP2
oxo-flow run main.oxoflow -j 4 \
    --samples @test/fixtures/samples_replicates.csv \
    --arg merged_samples=S1,S2
```

The merge is gated by `skip_merge_replicates` (default `false` = ON,
matching upstream) AND a non-empty `merged_samples` — both are needed for
the merged chain to run, so a plain samplesheet with the default config
never instantiates it. With no `_REP\d+` samples the `merge_replicates`
rule instantiates nothing and the default plan is untouched.

**Engine requirements**: oxo-flow >= 0.36.1 (tested floor; validated on
0.38.0, CI-pinned; originally validated on 0.36.1+b6702d36). The port relies on `optional = "any"` alternative inputs
(0.16.0), `input_groups` (0.17.0), the `optional = "any"` when-gated-producer
pruning fix (0.21.2), and `expand_inputs` gather-pruning behavior (0.32.0);
older engines are unsupported. `input_groups` is active on supported engines:
when `merged_samples` is non-empty and `skip_merge_replicates=false`,
`merge_replicates` and the merged downstream instances run; with an empty
`merged_samples` no merged pseudo-sample instance is created.

**What happens**: `merge_replicates` folds the per-replicate filtered BAMs
(`{sample}_REP{rep}.mLb.clN.sorted.bam`) by base id and writes the merged
BAM with `MarkDuplicates --REMOVE_DUPLICATES true` re-run on the merged set,
plus index, MarkDuplicates metrics and samtools stats, to the canonical
`results/bwa/merged_library/{sample}.mLb.clN.sorted.bam` path — the same
location the per-sample chain writes — so the regular chain's rules
(`macs2_callpeak`, `homer_annotatepeaks`, `frip_score`,
`bedtools_genomecov`, `ucsc_bedgraphtobigwig`, `deeptools_plots`,
`plotfingerprint`, `multiqc_custom_peaks`, and the PE equivalents) run on
the merged BAM with their identical commands, exactly like upstream's
`MERGED_REPLICATE_CALL_ANNOTATE_PEAKS` / `..._BAM_BEDGRAPH_BIGWIG` /
`..._PLOT_DEEPTOOLS` chain. `multiqc`/`igv` aggregate both the
per-replicate and the merged files (upstream does the same; see the
MultiQC/IGV divergences). At `samtools_sort_stats` time
`scripts/merge_scope.sh` writes per-key allow markers (declared samples plus
active `merged_samples`) and prunes stale artifacts for keys no longer
allowed; merged-capable `input_groups` rules depend on `samtools_sort_stats`
and gate on those markers, so setting `skip_merge_replicates=true` or
narrowing `merged_samples` in a reused workdir never consumes stale merged
pseudo-samples.

**Deviations from upstream** (all documented, none change the default
non-merge path):

- **Single-replicate groups are merged too**: upstream keeps only groups
  with ≥ 2 replicates (`groupTuple()` `size() > 1`); `input_groups`
  instantiates every group it finds, so a lone `S1_REP1` still produces a
  merged `S1` BAM (MergeSamFiles handles a single input fine). Declare
  `_REP\d+` names only when you intend the merge.
- **Merged naming uses the library suffix (`mLb`), not `mRp`**: upstream
  names merged-replicate files `{id}.mRp.clN.sorted.bam`; here the merged
  BAM reuses the canonical `{sample}.mLb.clN.sorted.bam` name, which is
  what lets the regular chain consume it unchanged.
- **One consensus analysis (merged pseudo-samples excluded)**: upstream runs
  the consensus/DESeq2 chain twice (per-replicate/library and
  merged-replicate peak sets). Here the `cons::*` rules are driven by the
  declared `config.samples_list` (configured sample/replicate names, never a
  directory glob), so the derived merged pseudo-samples in
  `config.merged_samples` are excluded from the consensus BED,
  featureCounts matrix and DESeq2 QC — avoiding double-counting the same
  libraries. Merged pseudo-samples still feed MACS2/HOMER, FRiP, gene
  coverage/bigWigs, deepTools plots, plotFingerprint, `multiqc_custom_peaks`,
  MultiQC and IGV; they are excluded from the consensus/featureCounts/DESeq2
  matrix and from `plot_macs2_qc` / `plot_homer_annotatepeaks` / `mkarv`,
  which are driven by `config.samples_list` only.
- **Do not mix a plain sample with its replicate base**: declaring both
  `S1` and `S1_REP1` makes `bamtools_filter` and `merge_replicates` write
  the same `S1.mLb.clN.sorted.bam` — a declared-sample conflict (the
  duplicate would be caught at validation). Use `_REP` names OR the plain
  name for one sample, never both.

## Test

```bash
bash test/run.sh
```

Runs `oxo-flow validate`, `lint` and `dry-run` against the fixture cohort
(sample selection comes from `[[sample_groups]]`), a debug pass asserting no
literal `{wildcards}` leak into expanded commands, `test/check_contract.py`
(offline strict-mode/pipeline/output guards, metadata schema + scope/
rule_count consistency, off-by-default gates and README/metadata claims),
and the executed evidence layer `test/run_branches.py`: the repo is copied
into a temp sandbox, deterministic boundary stubs sit on `PATH` behind a
fake conda wrapper, and the real engine runs the default path, core skip
flags (executed) and the full skip-matrix plans (dry-run), gated branches
(paired, aligners, khmer, prepare_reference, gunzip/GFF twins,
mito/blacklist, IGV, ataqv/mkarv, consensus/DESeq2, merged replicates),
stale-output/failure/rerun cases and numeric/structural assertions;
`test/test_audit_fixes.py` adds abs-path, scratch/FRiP and config-path-guard
(dependency-injection) checks. Stubs
validate their inputs and log invocations; they do not implement the
bioinformatics algorithms.

The suite needs `oxo-flow`, `bash` and `python3`; it runs offline, uses
temporary directories and does not delete pre-existing `results/`.
**Non-destructive:** `test/run.sh` backs up existing `results/`,
`.oxo-flow/` and `logs/` to a sibling backup and restores them on exit
(including on failure); if any restore step fails the backup is kept and
reported and the suite exits nonzero. `test/preserve_outputs_test.sh`
exercises nested/invalid paths, backup and restore failure injection
(including the real `test/run.sh`) and runs first. CI pins oxo-flow v0.38.0
with SHA-256 verification.

## Source

Upstream: **[nf-core/atacseq](https://github.com/nf-core/atacseq)** @
`2.1.2` (commit `1a1dbe52ffbd82256c941a032b0e22abbd925b8a`), MIT license.
Created 2026-08-15; this workflow may lag behind upstream releases.
Upstream attribution in [NOTICE.md](NOTICE.md).

## License

Apache-2.0. Copyright (c) 2026 oxo-flow-community. Upstream
(nf-core/atacseq) is MIT — see [NOTICE.md](NOTICE.md) and `LICENSE.upstream`.
