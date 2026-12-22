# oxo-flow-atacseq — ATAC-seq: peak calling and QC

<!-- oxo-flow-badges:start -->
[![oxo-flow](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-atacseq-rating.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
[![live](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-atacseq-live.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
[![upstream](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-atacseq-upstream.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
<!-- oxo-flow-badges:end -->

[![CI](https://github.com/oxo-flow-community/oxo-flow-atacseq/actions/workflows/ci.yml/badge.svg)](https://github.com/oxo-flow-community/oxo-flow-atacseq/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)

> ⇄ Official port of [`nf-core/atacseq`](https://github.com/nf-core/atacseq) @ `2.1.2` — same tools, same versions, same commands. Part of the [oxo-flow-community catalog](https://oxo-flow-community.github.io/).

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
is the scope of the fleet's live-verified run. Upstream branches
that are off the main path — paired-end, alternative aligners
(Bowtie2/Chromap/STAR), prepare_genome convenience rules, reference
preparation, mitochondrial filtering, consensus peaks / DESeq2, preseq,
Picard metrics, ataqv, IGV, R QC plots — are ported as **when-gated
branches** (see [Gated branches](#gated-branches)); each activates only
when its config key is set, so the default plan is unchanged. The
gated branches are not exercised by the default live test; they are
covered offline by `validate`, `lint`, `dry-run` and CI.

## Installation

### 1. Install oxo-flow

Requires **oxo-flow >= 0.36.1** (tested floor; validated on 0.38.0, CI-pinned; originally validated on 0.36.1+b6702d36). The port uses `optional = "any"` alternative inputs, `input_groups`, and `expand_inputs`/when-gated planning behavior; older engines are unsupported. Recommended — prebuilt release binary:

```bash
curl -fL -o oxo-flow.tar.gz \
  https://github.com/Traitome/oxo-flow/releases/latest/download/oxo-flow-latest-x86_64-unknown-linux-gnu.tar.gz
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

> The port does **not** auto-do what upstream `prepare_genome` does on the default config: reference/annotation files must be pre-built **uncompressed** GTF/BED/FASTA and **unpacked** index files. The convenience branches are available when you need them — set `gtf` to a `.gz` source? Leave it canonical and point `gtf_src` at the archive. The khmer genome-size estimate is on independently: set `macs_gsize = ""` to auto-estimate from the FASTA at `read_length` (default `2.7e9` = GRCh37/38 @ 50 bp — see Fidelity).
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

**Tools**: every rule runs in a **pinned conda env** under `envs/*.yaml`
(tool versions mirror the upstream biocontainers tags, e.g. macs2 2.2.7.1,
fastqc 0.11.9; multi-tool containers are decomposed into exactly the tools
each rule invokes), which requires conda/mamba at runtime — the engine
creates the envs on first use, and the bench pre-builds them login-side.

## Usage

```bash
# 1. install oxo-flow (see Installation)
# 2. prepare data: <raw_dir>/<sample>.fastq.gz (single-end), see fixtures/
# 3. preview the plan
oxo-flow dry-run main.oxoflow
# 4. run
oxo-flow run main.oxoflow -j 8
# 5. run a subset
oxo-flow run main.oxoflow -t multiqc --samples first:1
```

Sample names are declared in `[[sample_groups]]` (`S1`, `S2` in the
fixture set) — add your own names there or point `raw_dir` at your data.
Pipeline behaviour is tuned through `[config]`: `macs_gsize` (default
`2.7e9`; `""` = khmer auto-estimate), `broad_cutoff`, `fragment_size`,
`min_trimmed_reads`, `out_dir`, and the `skip_*` toggles (`skip_fastqc`,
`skip_qc`, `skip_trimming`, `skip_plot_profile`, `skip_plot_fingerprint`,
`skip_multiqc`, `skip_peak_annotation`). All can be overridden on the CLI.
`narrow_peak` is accepted only as `false` — the port is broadPeak-only and
`macs2_callpeak` fails closed when `narrow_peak = true`.

## Gated branches

Each non-default branch below is `[[include]]`d from `modules/` and gated
by a `when` condition on a `[config]` key (defaults in parentheses).
Nothing from a gated branch runs unless its key is set, and a
`dry-run`/`run` shows exactly which branch a toggle activates.

| config key(s) | branch (rules) | upstream equivalent |
|---|---|---|
| `paired = true` | paired-end: `pe::fastqc_pe`, `pe::trimgalore_pe`, `pe::bwa_mem_pe`, `pe::bamtools_filter_pe`, `pe::pe_name_sort_remove_orphans`, `pe::bedtools_genomecov_pe`, `pe::plotfingerprint_pe`, `pe::multiqc_pe` (8) | PE input path + BAM_SORT_STATS_ORPHANS (name sort + orphan removal) |
| `aligner = "bowtie2"` / `"chromap"` / `"star"` | `alt::bowtie2_align` / `alt::chromap_index` + `alt::chromap_align` / `alt::star_align` (4, SE only) | BOWTIE2_ALIGN / CHROMAP_INDEX + CHROMAP_CHROMAP / STAR_ALIGN |
| `prepare_reference = true` or `aligner = "chromap"` | `ref::config_path_guard` (preflight, no output) | canonical collision guard before `bwa_index` / `custom_getchromsizes` / `chromap_index` |
| `prepare_reference = true` | `ref::bwa_index`, `ref::custom_getchromsizes` (2) | BWA_INDEX, CUSTOM_GETCHROMSIZES (prepare_genome) |
| `macs_gsize = ""` | `ref::khmer_uniquekmers` (1) | KHMER_UNIQUEKMERS (prepare_genome — genome-size auto-estimate at `read_length`) |
| `mito_name = "chrM"` or `raw_blacklist = "<bed>"` | `mito::genome_blacklist_regions` (1) | GENOME_BLACKLIST_REGIONS (mitochondrial filtering) |
| `skip_preseq = false` | `qce::preseq_lcextrap` (1) | PRESEQ_LCEXTRAP |
| `skip_picard_metrics = false` | `qce::picard_collectmultiplemetrics` (1) | PICARD_COLLECTMULTIPLEMETRICS |
| `skip_ataqv = false` | `qce::get_autosomes`, `qce::ataqv`, `qce::mkarv` (3) | GET_AUTOSOMES, ATAQV_ATAQV, ATAQV_MKARV |
| `skip_peak_qc = false` | `qce::plot_macs2_qc`, `qce::plot_homer_annotatepeaks` (2) | PLOT_MACS2_QC, PLOT_HOMER_ANNOTATEPEAKS |
| `skip_igv = false` | `qce::igv` (1) | IGV |
| `multiqc_custom_peaks = true` | `qce::multiqc_custom_peaks` (1) | MULTIQC_CUSTOM_PEAKS |
| `skip_consensus_peaks = false` | `cons::macs2_consensus`, `cons::homer_annotatepeaks_consensus`, `cons::homer_annotatepeaks_consensus_gff`, `cons::subread_featurecounts`, `cons::deseq2_qc` (5, needs ≥ 2 samples) | MACS2_CONSENSUS_PEAKS, HOMER_ANNOTATEPEAKS, SUBREAD_FEATURECOUNTS, DESEQ2_QC |
| `gtf_src` / `gff` (with `gtf` empty) / `gene_bed_src` / `tss_bed_src` / `bwa_index_src` | `ref::gunzip_gtf` / `ref::gffread` / `ref::gunzip_gene_bed` / `ref::gunzip_tss_bed` / `ref::untar_bwa_index` (5), plus the GFF HOMER twins `homer_annotatepeaks_gff` / `cons::homer_annotatepeaks_consensus_gff` (2) | GUNZIP_GTF, GFFREAD, GUNZIP_GENE_BED, GUNZIP_TSS_BED, UNTAR_BWA_INDEX, HOMER_ANNOTATEPEAKS (prepare_genome) |
| `skip_peak_annotation = true` | turns the default HOMER annotation rules off | `params.skip_peak_annotation` |

Where an upstream branch runs by default (`--save_reference`, ataqv,
Picard metrics, IGV, consensus/DESeq2, R QC plots), this port ships it
**off** so the default plan stays the minimal main path; enabling it is
one config flag. See [Known divergences](#known-divergences).

**Live-tested scope**: the fleet's live evidence (the badge on this
page) covers the default single-end `aligner=bwa` path — 15 rules,
29 rule instances on the fixture cohort. The 38 non-default rule names
(the branches in the table above plus `merge_replicates` for the
`_REP\d+` merged-replicate analysis) are ported and validated offline
(`validate`, `lint`, `dry-run`, CI, and the executed stub-branch tests in
`test/run_branches.py`), not part of the default live run;
enable them with their config keys (for example
`oxo-flow run main.oxoflow --arg skip_picard_metrics=false
--arg skip_igv=false`, or a per-run profile staged by your deployment —
the bench host keeps its cluster profile at `profiles/bench-slurm.toml`,
which is not committed to this repository) and expect them to be
exercised by that run rather than the default evidence.

## Source

Upstream: **[nf-core/atacseq](https://github.com/nf-core/atacseq)** @
`2.1.2` (commit `1a1dbe52ffbd82256c941a032b0e22abbd925b8a`), MIT license.
Created 2026-08-15; this workflow may lag behind upstream releases.
Upstream attribution in [NOTICE.md](NOTICE.md).

## Fidelity

Ported with upstream defaults: `aligner=bwa`, single-end, `narrow_peak=false`
(broad peaks), no control. One row per upstream process; steps not ported are
listed with reasons. `when`-gated rules carry the gate in the Notes column.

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
| HOMER_ANNOTATEPEAKS | `homer_annotatepeaks` / `homer_annotatepeaks_gff` / `cons::homer_annotatepeaks_consensus` / `cons::homer_annotatepeaks_consensus_gff` | homer 4.11 | identical (`-gid -gtf`); complementary GTF vs GFFREAD-derived `ref.gtf` twins; consensus variants annotate the consensus BED, when `skip_consensus_peaks = false` |
| FRIP_SCORE | `frip_score` | bedtools 2.30.0, samtools 1.17 | identical (intersectBed `-f 0.20`, flagstat `mapped` fraction); flagstat staged in per-rule scratch (no undeclared sidecar beside the input BAM), numeric mapped-count validation |
| BEDTOOLS_GENOMECOV | `bedtools_genomecov` / `pe::bedtools_genomecov_pe` | bedtools 2.30.0 | identical (`-bg -scale 1e6/reads -fs fragment_size`, sort); PE uses `-pc` instead of `-fs` (upstream) |
| UCSC_BEDGRAPHTOBIGWIG | `ucsc_bedgraphtobigwig` | ucsc-bedgraphtobigwig 445 | identical |
| BIGWIG_PLOT_DEEPTOOLS (COMPUTEMATRIX scale-regions + reference-point, PLOTPROFILE, PLOTHEATMAP) | `deeptools_plots` | deeptools 3.5.1 | identical args (regionBodyLength 1000, ±3000, `--missingDataAsZero --skipZeros --smartLabels`) |
| MERGED_LIBRARY_DEEPTOOLS_PLOTFINGERPRINT | `plotfingerprint` / `pe::plotfingerprint_pe` | deeptools 3.5.1 | identical (`--extendReads fragment_size`); PE omits `--extendReads` (upstream); MultiQC 1.13 parses both raw-counts and qcmetrics outputs (narrowed search pattern, see Known divergences) |
| MULTIQC | `multiqc` / `pe::multiqc_pe` | multiqc 1.13 | upstream mechanism replicated in private scratch: `multiqc_config.yml` plus a `results -> config.out_dir` symlink, `multiqc -f .`; config `path_filters` adapted to this port's `./results/` layout and work for relative or absolute out_dir; PE adds the PE fastqc/trimgalore patterns |
| BWA_INDEX | `ref::bwa_index` | bwa 0.7.17 | identical (`bwa index -p`); when `prepare_reference = true` (default false — port takes pre-built indexes) |
| CUSTOM_GETCHROMSIZES / CUSTOM_GENOME_FASTA_INDEX (prepare_genome) | `ref::custom_getchromsizes` | samtools 1.17 (envs/samtools.yaml pin) | `samtools faidx` on a scratch symlink to `config.reference` (never writes beside a read-only reference), `cut -f 1,2` into `config.fai` and `config.chrom_sizes`; when `prepare_reference = true` |
| GENOME_BLACKLIST_REGIONS (mitochondrial filtering) | `mito::genome_blacklist_regions` | bedtools 2.30.0 | sortBed/complementBed over `config.raw_blacklist`, then optional chrM drop (`config.mito_name`, `keep_mito`); when `mito_name`/`raw_blacklist` set; consumed via `-L` by `bamtools_filter` |
| PRESEQ_LCEXTRAP | `qce::preseq_lcextrap` | preseq 3.1.2 | identical (`-verbose -bam -seed 1`; `-pe` when paired); when `skip_preseq = false` |
| PICARD_COLLECTMULTIPLEMETRICS | `qce::picard_collectmultiplemetrics` | picard 3.0.0 | identical (5 metrics + PDFs into `picard_metrics/{,pdf}/`); when `skip_picard_metrics = false` |
| GET_AUTOSOMES + ATAQV_ATAQV + ATAQV_MKARV | `qce::get_autosomes`, `qce::ataqv`, `qce::mkarv` | python 3.8.3, ataqv 1.3.1 | identical commands (`--ignore-read-groups`, mitochondrial-reference-name when `mito_name`; mkarv HTML index with absolute-safe json links for absolute `out_dir`); when `skip_ataqv = false` |
| PLOT_MACS2_QC / PLOT_HOMER_ANNOTATEPEAKS | `qce::plot_macs2_qc` / `qce::plot_homer_annotatepeaks` | `envs/r-macs2-qc.yaml` | scripts copied verbatim from upstream `bin/`; when `skip_peak_qc = false` |
| MULTIQC_CUSTOM_PEAKS | `qce::multiqc_custom_peaks` | multiqc headers | identical count/FRiP TSVs (`assets/multiqc/` headers copied verbatim); when `multiqc_custom_peaks = true` (port-only switch; upstream always emits) |
| IGV | `qce::igv` | python 3.8.3 | `igv_files_to_session.py` copied verbatim, `--path_prefix '../../'`; when `skip_igv = false`; per-sample tracks from `config.samples_list`, merged tracks only when `merged_samples` is set and the merge branch is on, consensus BED only when `skip_consensus_peaks = false` (one `mLb_*` set — see below) |
| MACS2_CONSENSUS_PEAKS | `cons::macs2_consensus` | `envs/macs2-consensus.yaml` | `sort + mergeBed -c 2,3,4,5,6,7,8,9 -o collapse...` → `macs2_merged_expand.py --min_replicates` → BED/SAF/UpSet plot (bin scripts verbatim); when `skip_consensus_peaks = false`, needs ≥ 2 samples |
| SUBREAD_FEATURECOUNTS | `cons::subread_featurecounts` | subread 2.0.1 | identical (`-F SAF -O --fracOverlap 0.2 -s 0`, `-p` when paired); when `skip_consensus_peaks = false` |
| DESEQ2_QC | `cons::deseq2_qc` | `envs/deseq2.yaml` | `deseq2_qc.r` verbatim (`--id_col 1 --count_col 7`, `--vst TRUE` when `deseq2_vst`); when `skip_consensus_peaks = false` and `skip_deseq2_qc = false` |
| PICARD_MERGESAMFILES / BAM_MARKDUPLICATES_PICARD / BAM_BEDGRAPH_BIGWIG_BEDTOOLS_UCSC / BAM_PEAKS_CALL_QC_ANNOTATE_MACS2_HOMER / BED_CONSENSUS_QUANTIFY_QC_BEDTOOLS_FEATURECOUNTS_DESEQ2 (aliased `MERGED_REPLICATE_*`) | `merge_replicates` + the same downstream rules | picard 3.0.0, samtools 1.17, macs2 2.2.7.1, homer 4.11, bedtools 2.30.0, deepTools 3.5.1 | **ported** via oxo-flow `input_groups`: `merge_replicates` folds per-replicate BAMs by base id (`_REP\d+$` suffix), re-runs MarkDuplicates with `--REMOVE_DUPLICATES true` on the merged set (plus metrics), and writes the merged BAM to the canonical `{sample}.mLb.clN.sorted.bam` path; the regular chain then runs on merged AND per-replicate inputs (same commands as upstream). when `skip_merge_replicates = false` (default); see "Merged-replicate analysis" below for semantics and deviations |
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
  (preseq is off there too). Enabling a branch is a single config flag;
  the fleet's live-verified run covers only this 15-rule default path.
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
  pattern is narrowed (verified on the host with MultiQC 1.13 and the live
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

Runs `oxo-flow validate` + `lint` + `dry-run` (sample selection comes
from the workflow's `[[sample_groups]]` declaration) against the fixture
data; a debug pass additionally asserts that no literal `{wildcards}` leak
into expanded commands. `test/check_contract.py` adds offline checks for
strict-mode coverage and pipeline/output guards (including
`mito::genome_blacklist_regions`, the HOMER GFF twins, skip/dependency
contracts, narrow_peak rejection, and pinned envs), metadata schema +
`scope`/`rule_count` consistency with the resolved workflow, the
off-by-default branch gates and the README/docs claims.

**Absolute `out_dir` support**: `config.out_dir` works relative or absolute,
inside or outside the run workdir, through real engine plans and runs.
- Every `input_groups` rule in `main.oxoflow` (`merge_replicates`,
  `macs2_callpeak`, `homer_annotatepeaks`, `homer_annotatepeaks_gff`,
  `frip_score`, `bedtools_genomecov`, `ucsc_bedgraphtobigwig`,
  `deeptools_plots`, `plotfingerprint`), `modules/paired.oxoflow`
  (`pe::bedtools_genomecov_pe`, `pe::plotfingerprint_pe`) and
  `modules/qc_extra.oxoflow` (`qce::multiqc_custom_peaks`) uses a
  zero-width `**/` prefix (`**/{config.out_dir}/...`). Engine 0.38.0 (and
  0.36.1) splits an absolute config-expanded `input_groups` pattern into a
  scan root and relative tail, then matches only that tail against absolute
  producer output strings, so on a clean tree it silently drops all
  `input_groups` rules from the plan (59 rules / 15 runnable instead of 81 /
  29) while still reporting the plan runnable. The leading `**/` matches zero
  directories for relative paths and the leading `/` for absolute ones,
  restoring the full 81-rule (163-rule merged-replicate) plan with absolute
  and relative out_dir on both engines. The default relative plan is
  unchanged; the `**/` prefix and the resulting clean-tree plan are covered
  by `test/test_audit_fixes.py` and `test/check_contract.py`.
- `picard_mergesamfiles` and `qce::mkarv` resolve absolute inputs safely (no
  `$PWD//abs` dangling symlinks).
- `multiqc` / `pe::multiqc_pe` run in private scratch with the config staged
  locally and a `results -> config.out_dir` symlink so the config's
  `./results` `path_filters` match absolute/external out_dir too; stale
  `multiqc_data`/`multiqc_plots` are cleared by `cd`-ing into
  `{config.out_dir}/multiqc` and removing relative names (an absolute
  `rm -rf` outside the workdir is blocked by engine preflight E011).
- `qce::mkarv` works with `skip_ataqv=false` and absolute out_dir (both
  engines; stub-executed run verifies `html/index.html` and absolute json
  symlinks). Full default (`--rerun`) and `skip_ataqv=false` runs with
  absolute out_dir inside and outside the workdir were executed with real
  engine 0.38.0 and 0.36.1 using deterministic boundary stubs: all affected
  rules ran (MACS2/HOMER/intersectBed counts, peak/FRiP/bigWig/ataqv/mkarv/
  MultiQC outputs present and numeric FRiP asserted).
- Upstream engine boundary (still worth an engine fix): `input_groups`
  absolute-pattern producer matching (issue #425 handled disk scans only) and
  E011 rejecting legitimate recursive cleanup of a user-chosen out_dir
  outside the workdir. The workflow works around both; no silent truncation
  remains.

`test/run_branches.py` is the executed evidence layer: it copies the repo
into a temp sandbox, puts deterministic boundary stubs on `PATH` behind a
fake `conda` wrapper, and runs the real engine (`--skip-env-setup`) through
the default path, each core skip flag individually + the combined skip run,
the full 64-combination core skip matrix for SE and paired, all skip/opt-in
gates via defaults and opt-in runs (including `skip_merge_replicates=true`)
and stale merged-sample pruning when disabling/narrowing merged mode, paired
defaults and paired opt-in/SE-only gates, merged-replicate membership +
MarkDuplicates `--REMOVE_DUPLICATES true`, merged-mode exclusion of
`plot_macs2_qc` / `plot_homer_annotatepeaks` / `mkarv`, IGV with/without
consensus (and stale-consensus handling), tar-only BWA index, GFF HOMER
twins, `narrow_peak` rejection, mito/blacklist ordering, stale-symlink
retargeting, failure injection, recovery and stale-output reruns, alternative
aligners, khmer, prepare_reference and gunzip branches. Stubs validate their
selected inputs, write the declared outputs, and log the invocation for
structural/numeric assertions. `test/test_audit_fixes.py` adds the executed
audit-fix checks (read-only reference staging, MACS2 BAM/BAMPE, keep_dups /
keep_multi_map flags, declared Chromap index, per-rule sort/orphan scratch,
absolute `out_dir` symlink rules and FRiP scratch-only flagstat) and
old-logic mutation cases that restore the pre-fix shell behavior and
confirm the new assertions reject it. See `test/run.sh` for details.

## License

Apache-2.0. Copyright (c) 2026 oxo-flow-community. Upstream
(nf-core/atacseq) is MIT — see [NOTICE.md](NOTICE.md) and `LICENSE.upstream`.
