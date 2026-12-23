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
bundle_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
archive="$bundle_dir/vnf.tar.gz"
cd -- "$bundle_dir"
sha=$(awk '$2 == "vnf.tar.gz" {print $1}' vnf.tar.gz.sha256)
[[ $sha =~ ^[a-fA-F0-9]{64}$ ]] || die 'Invalid bundle checksum file.'
[[ -f vnf.py && -f $archive ]] || die 'Extract the VNF kit before running the installer.'
engine=(python3 "$bundle_dir/vnf.py")

state_root=/var/lib/vnf-kernel-offline
mkdir -p -- "$state_root"
[[ ! -L $state_root && $(stat -c '%u:%a' -- "$state_root") == 0:700 ]] ||
    die "Expected a root-owned state directory (0700): $state_root"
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
