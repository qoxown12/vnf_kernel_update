"""Offline VNF updates for Debian 12. Never initiates a reboot."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

KERNEL = "linux-image-amd64"
CA = "ca-certificates"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def check_host():
    osinfo = platform.freedesktop_os_release()
    require(os.geteuid() == 0, "Run as root")
    require((osinfo["ID"], osinfo["VERSION_ID"], run("dpkg", "--print-architecture"))
            == ("debian", "12", "amd64"), "Requires Debian 12 amd64")
    require(not run("dpkg", "--audit"), "Resolve dpkg --audit first")
    installed(KERNEL)
    installed(CA)
    installed("linux-image-" + platform.release())


def installed(name):
    status, version = run("dpkg-query", "-W", "-f=${Status}\t${Version}", name).split("\t")
    require(status == "install ok installed", name + " is not configured")
    return version


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot():
    commands = {
        "packages": "dpkg-query -W",
        "links": "ip -br link", "addresses": "ip -br address",
        "routes": "ip -o route show table all", "routes6": "ip -6 route show table all",
        "rules": "ip rule show", "rules6": "ip -6 rule show",
        "forwarding": "sysctl net.ipv4.ip_forward net.ipv6.conf.all.forwarding",
        "failed": "systemctl --failed --no-legend --no-pager",
    }
    for cmd in ("nft -s list ruleset", "iptables-save", "ip6tables-save"):
        if shutil.which(cmd.split()[0]):
            commands[cmd.split()[0]] = cmd
    return dict(kernel=platform.release(), **{k: run(*v.split()) for k, v in commands.items()})


def metadata(path):
    values = [run("dpkg-deb", "-f", path, key) for key in ("Package", "Version", "Architecture")]
    require(values[2] in ("amd64", "all"), "Unsupported package architecture")
    return values[:2]


def build(args, work):
    targets = {}
    for spec in args.packages:
        name, _, version = spec.partition("=")
        require(re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", name) and version and name not in targets,
                "Specify unique package=version arguments")
        old = installed(name)
        subprocess.run(["dpkg", "--compare-versions", version, "ge", old], check=True)
        targets[name] = version
    subprocess.run(["apt-get", "update", "--error-on=any"], check=True)
    (work / "partial").mkdir()
    subprocess.run(["apt-get", "-o", f"Dir::Cache::archives={work}/", "--download-only", "--assume-yes",
                    "--no-remove", "install", *args.packages], check=True)
    files = sorted(work.glob("*.deb"))
    require(files, "No updates downloaded")
    manifest = {"targets": targets, "baseline": run("dpkg-query", "-W"),
                "files": {p.name: digest(p) for p in files}}
    info = work / "manifest.json"
    info.write_text(json.dumps(manifest))
    validate(work)
    with tarfile.open(args.archive, "x:gz") as tar:
        for path in [info, *files]:
            tar.add(path, arcname=path.name)
    checksum = digest(args.archive)
    args.archive.with_name(args.archive.name + ".sha256").write_text(
        f"{checksum}  {args.archive.name}\n")
    print(checksum, args.archive)


def unpack(archive, expected, work):
    require(digest(archive) == expected.lower(), "Archive SHA-256 mismatch")
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            require(member.isfile() and (member.name == "manifest.json" or
                    re.fullmatch(r"[A-Za-z0-9+._%~:-]+\.deb", member.name)),
                    "Invalid archive entry")
            with (work / member.name).open("xb") as out:
                shutil.copyfileobj(tar.extractfile(member), out)
    return validate(work)


def validate(work):
    info = json.loads((work / "manifest.json").read_text())
    files = sorted(work.glob("*.deb"))
    require(files and {p.name: digest(p) for p in files} == info["files"], "Invalid package set")
    packages = dict(metadata(p) for p in files)
    require(len(packages) == len(files), "Duplicate package")
    for name, version in info["targets"].items():
        require((packages[name] if name in packages else installed(name)) == version,
                "Missing target " + name)
    images = [n.removeprefix("linux-image-") for n in packages
              if re.fullmatch(r"linux-image-[0-9][\w.+-]*-amd64", n)]
    require(len(images) <= 1, "Ambiguous target kernel")
    if KERNEL in packages:
        require(images, "Missing kernel image")
    return info, packages, images[0] if images else None


def boot(release):
    installed("linux-image-" + release)
    for prefix in ("vmlinuz-", "initrd.img-"):
        require((Path("/boot") / (prefix + release)).stat().st_size, "Empty boot file")
    cfg = Path("/boot/grub/grub.cfg")
    run("grub-script-check", cfg)
    require("vmlinuz-" + release in cfg.read_text(), "Kernel missing in GRUB")
    print("Confirm GRUB default and recovery entry manually:", release, run("grub-editenv", "list"))
    if shutil.which("dkms"):
        print(run("dkms", "status"))


def operate(args, work):
    info, packages, image = unpack(args.archive, args.sha256, work)
    print(json.dumps(packages, indent=2))
    if args.action in ("check", "install"):
        before = json.loads(args.before.read_text())
        current = snapshot()
        # Traffic isolation can change addresses and routes after the baseline.
        require(all(before[k] == current[k] for k in ("kernel", "packages")), "State changed since capture. Review and collect again")
        require(before["packages"] == info["baseline"], "Build and target package lists differ")
        empty = work / "empty"
        empty.mkdir()
        (empty / "sources.list").touch()
        apt = ["apt-get", "--no-download", "--no-remove", "-o", f"Dir::Etc::sourcelist={empty}/sources.list",
               "-o", f"Dir::Etc::sourceparts={empty}", "install", *sorted(work.glob("*.deb"))]
        subprocess.run(apt[:1] + ["-s"] + apt[1:], check=True)
        if args.action == "check":
            return
        require(args.traffic_safe, "Confirm backup, console and traffic isolation first")
        subprocess.run(apt, check=True)
        require(not run("dpkg", "--audit"), "Package configuration incomplete")
        run("apt-get", "check")
    for name, version in (packages | info["targets"]).items():
        require(installed(name) == version, "Version mismatch: " + name)
    if CA in packages:
        require(Path("/etc/ssl/certs/ca-certificates.crt").stat().st_size, "Empty CA bundle")
    if image:
        boot(image)
    if args.action != "verify":
        print("No automatic reboot. Review boot settings and service impact.")
        return
    before = json.loads(args.before.read_text())
    after = snapshot()
    save(args.after, after)
    if image:
        require(after["kernel"] == image, "Wrong running kernel")
    for unit in args.service:
        run("systemctl", "is-active", "--", unit)
    require(CA not in packages or args.tls, "CA update requires --tls HOST")
    for host in args.tls:
        import socket
        import ssl
        context = ssl.create_default_context(cafile="/etc/ssl/certs/ca-certificates.crt")
        with socket.create_connection((host, 443), timeout=10) as sock:
            with context.wrap_socket(sock, server_hostname=host):
                pass
    changed = sorted(k for k in before.keys() | after.keys()
                     if k not in ("kernel", "packages") and before.get(k) != after.get(k))
    require(not changed, "Review differences: " + ", ".join(changed))
    require(not after["failed"], "Failed systemd units")
    print("Automated checks passed. Confirm HA, VIP and traffic manually.")


def save(path, data):
    with path.open("x") as stream:
        json.dump(data, stream, indent=2, sort_keys=True)


def main():
    os.umask(0o077)
    os.environ["LC_ALL"] = "C"
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("collect").add_argument("output", type=Path)
    for action in ("build", "check", "install", "check-boot", "verify"):
        p = sub.add_parser(action)
        p.add_argument("archive", type=Path)
        if action == "build":
            p.add_argument("packages", nargs="+", metavar="package=version")
            continue
        p.add_argument("sha256")
        if action != "check-boot":
            p.add_argument("before", type=Path)
        if action == "install":
            p.add_argument("--traffic-safe", action="store_true")
        if action == "verify":
            p.add_argument("after", type=Path)
            p.add_argument("--service", action="append", default=[])
            p.add_argument("--tls", action="append", default=[])
    args = parser.parse_args()
    check_host()
    if args.action == "collect":
        save(args.output, snapshot())
        return
    with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
        (build if args.action == "build" else operate)(args, Path(tmp))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError, tarfile.TarError) as exc:
        sys.exit(f"STOP: {exc}")
