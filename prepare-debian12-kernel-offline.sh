#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ ${1:-} == --help || ${1:-} == -h ]]; then
    printf 'Usage: sudo bash %s [output-directory] [package=version ...]\n' "$0"
    exit 0
fi

source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
output_dir=${1:-./output}
if (( $# )); then shift; fi
mkdir -p -- "$output_dir"
output_dir=$(cd -- "$output_dir" && pwd -P)
stage=$(mktemp -d -- "$output_dir/.vnf-build.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
mkdir -- "$stage/vnf-kernel-offline"
bundle_dir="$stage/vnf-kernel-offline"

python3 "$source_dir/vnf.py" build "$bundle_dir/vnf.tar.gz" "$@"
cp -- "$source_dir/"{vnf.py,install-kernel.sh,README.md} "$bundle_dir/"
archive="vnf-kernel-amd64-$(date -u +%Y%m%dT%H%M%SZ)-${stage##*.}.tar.gz"
tar -C "$stage" -czf "$stage/$archive" vnf-kernel-offline
(cd -- "$stage" && sha256sum -- "$archive" > "$archive.sha256")
mv -- "$stage/$archive" "$stage/$archive.sha256" "$output_dir/"
printf 'Archive: %s\nChecksum: %s.sha256\n' "$output_dir/$archive" "$output_dir/$archive"
