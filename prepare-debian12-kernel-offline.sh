#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ ${1:-} == --help || ${1:-} == -h ]]; then
    printf 'Usage: sudo bash %s [output-directory] [--target-status FILE] [package=version ...]\n' "$0"
    exit 0
fi

source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
output_dir=./output
if (( $# )) && [[ $1 != --* ]]; then
    output_dir=$1
    shift
fi
build_options=()
if [[ ${1:-} == --target-status ]]; then
    if (( $# < 2 )); then
        printf 'Specify a dpkg status file after --target-status.\n' >&2
        exit 2
    fi
    build_options=(--target-status "$2")
    shift 2
fi
mkdir -p -- "$output_dir"
output_dir=$(cd -- "$output_dir" && pwd -P)
stage=$(mktemp -d -- "$output_dir/.vnf-build.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
bundle_name=vnf-kernel-offline-update
bundle_dir="$stage/$bundle_name"
mkdir -- "$bundle_dir"

python3 "$source_dir/vnf.py" build "${build_options[@]}" "$bundle_dir/vnf.tar.gz" "$@"
cp -- "$source_dir/"{vnf.py,update-kernel.sh,README.md} "$bundle_dir/"
archive="vnf-kernel-$(date +%Y%m%d%H%M%S).tar.gz"
tar -C "$stage" -czf "$stage/$archive" "$bundle_name"
(cd -- "$stage" && sha256sum -- "$archive" > "$archive.sha256")
# Publish without overwriting a bundle created in the same second.
mv -nT -- "$stage/$archive" "$output_dir/$archive"
if [[ -e $stage/$archive ]]; then
    printf 'Archive already exists: %s\n' "$output_dir/$archive" >&2
    exit 1
fi
if ! mv -nT -- "$stage/$archive.sha256" "$output_dir/$archive.sha256" ||
    [[ -e $stage/$archive.sha256 ]]; then
    rm -- "$output_dir/$archive"
    printf 'Could not publish checksum: %s\n' "$output_dir/$archive.sha256" >&2
    exit 1
fi
printf 'Archive: %s\nChecksum: %s.sha256\n' "$output_dir/$archive" "$output_dir/$archive"
