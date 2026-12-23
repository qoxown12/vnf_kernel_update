#!/usr/bin/env bash
set -euo pipefail
umask 077

usage() {
    printf 'Usage: sudo bash %s [check|install [--traffic-safe]|check-boot|configure-boot|verify [--service UNIT] [--tls HOST]]\n' "$0"
}
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

mode=${1:-check}
if [[ $mode == --help || $mode == -h ]]; then usage; exit 0; fi
if (( $# )); then shift; fi
case "$mode" in
    install) [[ $# == 0 || ( $# == 1 && $1 == --traffic-safe ) ]] || { usage >&2; exit 2; } ;;
    verify) ;;
    check|check-boot|configure-boot) [[ $# == 0 ]] || { usage >&2; exit 2; } ;;
    *) usage >&2; exit 2 ;;
esac
[[ $EUID == 0 ]] || die 'Run as root.'

state_root=/var/lib/vnf-kernel-offline
mkdir -p -- "$state_root"
[[ ! -L $state_root && $(stat -c '%u:%a' -- "$state_root") == 0:700 ]] ||
    die "Expected a root-owned state directory (0700): $state_root"
log_dir=/var/log/vnf-kernel-offline-update
mkdir -p -- "$log_dir"
[[ ! -L $log_dir && $(stat -c '%u:%a' -- "$log_dir") == 0:700 ]] ||
    die "Expected a root-owned log directory (0700): $log_dir"
timestamp() { date -u +%FT%TZ; }
log_file=$(mktemp -- "$log_dir/$(date -u +%Y%m%dT%H%M%SZ)-$mode.XXXXXXXX.log")

# Keep stdin attached to the terminal for installation and TLS prompts.
exec 7>&2 8>&1
exec > >(tee --output-error=warn -a -- "$log_file" >&8 2>&7 7>&- 8>&-) 2>&1
log_pid=$!
finish() {
    local status=$? outcome=FAILED summary
    trap - EXIT
    # Close the pipe and drain tee before writing the final result.
    exec 1>&8 2>&7 7>&- 8>&-
    if ! wait "$log_pid"; then
        printf 'ERROR: Log capture failed. Review %s\n' "$log_file" >&2
        if (( status == 0 )); then status=1; fi
    fi
    if (( status == 0 )); then outcome=PASSED; fi
    summary="$(timestamp) ${mode^^} $outcome (exit $status)"
    if ! printf '%s\n' "$summary" >> "$log_file"; then
        printf 'ERROR: Could not save final result to %s\n%s\n' "$log_file" "$summary" >&2
        if (( status == 0 )); then status=1; fi
        exit "$status"
    fi
    printf 'Log: %s\n%s\n' "$log_file" "$summary"
    exit "$status"
}
trap finish EXIT
printf '%s START %s\nLog: %s\n' "$(timestamp)" "${mode^^}" "$log_file"

bundle_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
archive="$bundle_dir/vnf.tar.gz"
cd -- "$bundle_dir"
sha=$(awk '$2 == "vnf.tar.gz" {print $1}' vnf.tar.gz.sha256)
[[ $sha =~ ^[a-fA-F0-9]{64}$ ]] || die 'Invalid bundle checksum file.'
[[ -f vnf.py && -f $archive ]] || die 'Extract the VNF kit before running the installer.'
printf 'Bundle SHA-256: %s\n' "$sha"
engine=(python3 "$bundle_dir/vnf.py")

exec 9>"$state_root/.lock"
flock -n 9 || die 'Another VNF installer is running.'
state="$state_root/$sha"
mkdir -p -- "$state"
before="$state/before.json"
case "$mode" in
    check|install)
        if [[ ! -f $before ]]; then "${engine[@]}" collect "$before" 9>&-; fi
        if [[ $mode == install && $# == 0 ]]; then
            "${engine[@]}" check "$archive" "$sha" "$before" 9>&-
            [[ -t 0 ]] || die 'Interactive input required. For unattended use, confirm traffic safety with --traffic-safe.'
            printf 'Confirm backup, console access and traffic isolation. Type YES to install: ' >&2
            read -r confirmation
            [[ $confirmation == YES ]] || die 'Installation cancelled.'
            set -- --traffic-safe
        fi
        "${engine[@]}" "$mode" "$archive" "$sha" "$before" "$@" 9>&-
        ;;
    check-boot|configure-boot)
        "${engine[@]}" "$mode" "$archive" "$sha" 9>&-
        ;;
    verify)
        [[ -f $before ]] || die "No baseline for this bundle at $before"
        after="$state/after-$(date -u +%Y%m%dT%H%M%S%NZ).json"
        printf 'Verification state: %s -> %s\n' "$before" "$after"
        "${engine[@]}" verify "$archive" "$sha" "$before" "$after" "$@" 9>&-
        ;;
esac
