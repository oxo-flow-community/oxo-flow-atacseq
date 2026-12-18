#!/usr/bin/env bash
# Merge-scope gate + stale-artifact cleanup for merged-replicate mode.
#
# input_groups discovers files on disk as well as live producer outputs, so a
# reused workdir can still contain merged pseudo-sample artifacts from an
# earlier run (e.g. S1.mLb.clN.*): when merge_replicates is disabled or
# config.merged_samples is narrowed, those files would otherwise instantiate
# input_groups consumers again.  samtools_sort_stats calls this helper before
# any merged-capable rule can run (those rules depend_on samtools_sort_stats
# and gate on the per-sample marker file with wc_lines):
#
#   * allowed = config.samples_list (declared samples) + active merged_samples
#     (empty when skip_merge_replicates=true);
#   * .oxo-flow/merge_scope/<key>.ok is rewritten atomically for every
#     allowed key; markers for keys no longer allowed are removed;
#   * files under {out_dir} whose basename carries a sample key
#     (<key>.mLb.* / <key>.FRiP.txt / <key>.ataqv.json) and whose key is not
#     allowed are removed (consensus/deseq2/igv/multiqc trees and global
#     macs2 plot-QC prefix files are never touched).
#
# Concurrent samtools_sort_stats instances execute this idempotently: markers
# are written via per-PID temp files + mv -f, and rm -f ignores already-gone
# stale files.

merge_scope_prepare() {
    out_dir="$1"
    samples_csv="$2"
    merged_csv="$3"
    scope_dir="${4:-.oxo-flow/merge_scope}"
    mkdir -p "$scope_dir"
    allowed=" "

    for key in $(printf '%s' "$samples_csv" | tr ',' ' '); do
        [ -n "$key" ] || continue
        allowed="$allowed$key "
        printf '1\n' > "$scope_dir/$key.ok.tmp.$$"
        mv -f "$scope_dir/$key.ok.tmp.$$" "$scope_dir/$key.ok"
    done
    for key in $(printf '%s' "$merged_csv" | tr ',' ' '); do
        [ -n "$key" ] || continue
        allowed="$allowed$key "
        printf '1\n' > "$scope_dir/$key.ok.tmp.$$"
        mv -f "$scope_dir/$key.ok.tmp.$$" "$scope_dir/$key.ok"
    done

    for marker in "$scope_dir"/*.ok; do
        [ -e "$marker" ] || continue
        key=$(basename "$marker" .ok)
        case "$allowed" in
            *" $key "*) ;;
            *) rm -f "$marker" ;;
        esac
    done

    printf '%s\n' $allowed > "$scope_dir/scope.txt.tmp.$$"
    mv -f "$scope_dir/scope.txt.tmp.$$" "$scope_dir/scope.txt"

    if [ ! -d "$out_dir" ]; then
        return 0
    fi
    scan_file="$scope_dir/scan.tmp.$$"
    find "$out_dir" \( -type f -o -type l \) \
        ! -path "*/consensus/*" \
        ! -path "*/deseq2/*" \
        ! -path "*/igv/*" \
        ! -path "*/multiqc/*" > "$scan_file"
    while IFS= read -r f; do
        base=$(basename "$f")
        case "$base" in
            consensus_peaks.*|macs2_peak.*|macs2_annotatePeaks.*)
                continue ;;
            *.mLb.*)
                key="${base%%.mLb.*}" ;;
            *.FRiP.txt)
                key="${base%.FRiP.txt}" ;;
            *.ataqv.json)
                key="${base%.ataqv.json}" ;;
            *)
                continue ;;
        esac
        [ -n "$key" ] || continue
        case "$allowed" in
            *" $key "*) ;;
            *) rm -f -- "$f" ;;
        esac
    done < "$scan_file"
    rm -f "$scan_file"
}
