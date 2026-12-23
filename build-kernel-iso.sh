#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C
umask 077

usage() {
    printf 'Usage: bash %s VNF-BUNDLE.tar.gz [OUTPUT.iso]\n' "$0"
    printf 'Requires the bundle checksum, Python 3.11, genisoimage and isoinfo on the builder.\n'
}
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

if [[ ${1:-} == --help || ${1:-} == -h ]]; then usage; exit 0; fi
[[ $# == 1 || $# == 2 ]] || { usage >&2; exit 2; }
for tool in python3 genisoimage isoinfo; do
    command -v "$tool" >/dev/null || die "Missing $tool on the ISO builder."
done

archive=$(realpath -- "$1")
[[ -f $archive && $archive == *.tar.gz && -f $archive.sha256 ]] ||
    die 'Provide the VNF .tar.gz and its .tar.gz.sha256 file in the same directory.'
output=$(realpath -m -- "${2:-${archive%.tar.gz}.iso}")
[[ $output == *.iso ]] || die 'Output name must end with .iso.'
[[ ! -e $output && ! -L $output && ! -e $output.sha256 && ! -L $output.sha256 ]] ||
    die "An ISO or checksum already exists for $output."
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
output_dir=$(dirname -- "$output")
mkdir -p -- "$output_dir"
work=$(mktemp -d -- "$output_dir/.vnf-iso.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
media="$work/media"
mkdir -- "$media"

python3 - "$archive" "$media" <<'PY'
import hashlib
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tarfile

archive, media = map(Path, sys.argv[1:])


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check(path):
    sidecar = path.with_name(path.name + ".sha256")
    match = re.fullmatch(r"([0-9a-fA-F]{64})  ([^\r\n]+)\n?", sidecar.read_text())
    if not match or match[2] != path.name or match[1].lower() != digest(path):
        raise SystemExit(f"ERROR: Checksum mismatch for {path.name}")


check(archive)
root_names = {"vnf-kernel-offline-update", "vnf-kernel-offline"}
expected = {"README.md", "update-kernel.sh", "vnf.py", "vnf.tar.gz", "vnf.tar.gz.sha256"}
root = None
copied = set()
with tarfile.open(archive, "r:gz") as bundle:
    for entry in bundle:
        path = PurePosixPath(entry.name)
        if not path.parts or path.parts[0] not in root_names:
            raise SystemExit(f"ERROR: Unexpected bundle entry {entry.name!r}")
        root = root or path.parts[0]
        if path.parts == (root,) and entry.isdir():
            continue
        if (len(path.parts) != 2 or path.parts[0] != root or not entry.isfile()
                or path.name not in expected or path.name in copied):
            raise SystemExit(f"ERROR: Unexpected bundle entry {entry.name!r}")
        with (media / path.name).open("xb") as target:
            shutil.copyfileobj(bundle.extractfile(entry), target)
        copied.add(path.name)
if copied != expected:
    raise SystemExit("ERROR: Incomplete VNF bundle")
check(media / "vnf.tar.gz")
PY

cp -- "$source_dir/INSTALL-ISO.md" "$media/"
(cd -- "$media" && sha256sum -- ./* > SHA256SUMS)
iso_name=$(basename -- "$output")
image="$work/$iso_name"
genisoimage -quiet -R -J -V VNF_KERNEL_UPDATE -o "$image" "$media"

# Read the ISO filesystem back and verify every staged file.
for file in "$media"/*; do
    expected=$(sha256sum -- "$file")
    actual=$(isoinfo -R -i "$image" -x "/${file##*/}" | sha256sum)
    [[ ${actual%% *} == ${expected%% *} ]] || die "ISO read-back failed for ${file##*/}."
done
(cd -- "$work" && sha256sum -- "$iso_name" > "$iso_name.sha256")
mv -nT -- "$image" "$output"
[[ ! -e $image ]] || die "ISO already exists: $output"
if ! mv -nT -- "$image.sha256" "$output.sha256" || [[ -e $image.sha256 ]]; then
    rm -- "$output"
    die "Could not publish checksum: $output.sha256"
fi
printf 'ISO: %s\nChecksum: %s.sha256\n' "$output" "$output"
