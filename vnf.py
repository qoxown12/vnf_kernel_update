"""Offline VNF updates for Debian 12. Never initiates a reboot."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile

KERNEL = "linux-image-amd64"
CA = "ca-certificates"
BOOT = Path("/boot")
MODULES = Path("/lib/modules")
GRUB_DEFAULTS = Path("/etc/default/grub")
GRUB_CONFIG = BOOT / "grub/grub.cfg"
GRUB_MENU = GRUB_DEFAULTS.parent / "grub.d/zzzz-vnf-kernel-menu.cfg"
MENU_SETTINGS = (
    "# Managed by the offline VNF kernel installer.\n"
    "GRUB_TIMEOUT_STYLE=menu\n"
    "GRUB_TIMEOUT=10\n"
    "GRUB_RECORDFAIL_TIMEOUT=10\n"
)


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


def dpkg_query(*args, admindir=None):
    options = [f"--admindir={admindir}"] if admindir is not None else []
    return run("dpkg-query", *options, *args)


def installed(name, admindir=None):
    status, version = dpkg_query("-W", "-f=${Status}\t${Version}", name, admindir=admindir).split("\t")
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
    admindir = None
    apt_options = []
    if args.target_status is not None:
        admindir = work / "target-dpkg"
        admindir.mkdir()
        status = admindir / "status"
        shutil.copyfile(args.target_status, status)
        apt_options = [
            "-o", f"Dir::State::status={status}",
            "-o", f"Dir::State::extended_states={admindir}/extended_states",
            "-o", "Dir::Cache::pkgcache=",
            "-o", "Dir::Cache::srcpkgcache=",
        ]
    baseline = dpkg_query("-W", admindir=admindir)
    require(baseline, "The dpkg package status is empty")
    subprocess.run(["apt-get", "update", "--error-on=any"], check=True)
    if not args.packages:
        args.packages = []
        for name in (KERNEL, CA):
            policy = run("apt-cache", *apt_options, "policy", name)
            match = re.search(r"^\s+Candidate: (\S+)$", policy, re.M)
            require(match and match[1] != "(none)", f"No APT candidate for {name}")
            args.packages.append(f"{name}={match[1]}")
        print("APT candidates:", " ".join(args.packages), flush=True)
    targets = {}
    for spec in args.packages:
        name, _, version = spec.partition("=")
        require(re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", name) and version and name not in targets,
                "Specify unique package=version arguments")
        old = installed(name, admindir)
        subprocess.run(["dpkg", "--compare-versions", version, "ge", old], check=True)
        targets[name] = version
    (work / "partial").mkdir()
    subprocess.run(["apt-get", *apt_options, "-o", f"Dir::Cache::archives={work}/", "--download-only", "--assume-yes",
                    "--no-remove", "install", *args.packages], check=True)
    files = sorted(work.glob("*.deb"))
    require(files, "No updates downloaded")
    manifest = {"targets": targets, "baseline": baseline,
                "files": {p.name: digest(p) for p in files}}
    info = work / "manifest.json"
    info.write_text(json.dumps(manifest))
    validate(work, admindir)
    subprocess.run(offline_apt(work, apt_options, simulate=True), check=True)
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


def validate(work, admindir=None):
    info = json.loads((work / "manifest.json").read_text())
    files = sorted(work.glob("*.deb"))
    require(files and {p.name: digest(p) for p in files} == info["files"], "Invalid package set")
    packages = dict(metadata(p) for p in files)
    require(len(packages) == len(files), "Duplicate package")
    for name, version in info["targets"].items():
        require((packages[name] if name in packages else installed(name, admindir)) == version,
                "Missing target " + name)
    images = [n.removeprefix("linux-image-") for n in packages
              if re.fullmatch(r"linux-image-[0-9][\w.+-]*-amd64", n)]
    require(len(images) <= 1, "Ambiguous target kernel")
    if KERNEL in packages:
        require(images, "Missing kernel image")
    return info, packages, images[0] if images else None


def offline_apt(work, options=(), simulate=False):
    empty = work / "empty"
    empty.mkdir(exist_ok=True)
    (empty / "sources.list").touch()
    (empty / "lists").mkdir(exist_ok=True)
    (empty / "archives").mkdir(exist_ok=True)
    mode = ["-s"] if simulate else []
    # APT 2.6 must acquire local debs to resolve paths for dpkg. Empty
    # sources, lists and cache limit acquisition to the explicit files.
    return ["apt-get", *mode, "--no-remove", *options,
            "-o", "APT::Get::Download=true",
            "-o", f"Dir::Etc::sourcelist={empty}/sources.list",
            "-o", f"Dir::Etc::sourceparts={empty}",
            "-o", f"Dir::State::lists={empty}/lists",
            "-o", f"Dir::Cache::archives={empty}/archives",
            "-o", "Dir::Cache::pkgcache=",
            "-o", "Dir::Cache::srcpkgcache=",
            "install", *sorted(work.glob("*.deb"))]


def kernel_files(release):
    installed("linux-image-" + release)
    for prefix in ("vmlinuz-", "initrd.img-"):
        path = BOOT / (prefix + release)
        require(path.is_file() and path.stat().st_size, f"Missing or empty {path}. Do not reboot")
    require((MODULES / release).is_dir(), f"Missing modules for {release}. Do not reboot")


def grub_entries(cfg):
    run("grub-script-check", cfg)
    config = cfg.read_text()
    # Debian's grub-mkconfig closes each generated entry at its opening indentation.
    entries = {}
    for match in re.finditer(r"^([ \t]*)menuentry[ \t]+[^\n]*\{\n(.*?)^\1\}[ \t]*$", config, re.M | re.S):
        kernels, initrds = [], []
        for line in match[2].splitlines():
            fields = line.split(maxsplit=1)
            if len(fields) != 2:
                continue
            command, operands = fields
            if command in ("linux", "linuxefi", "linux16"):
                paths = shlex.split(operands, comments=True)
                if paths:
                    kernels.append(Path(paths[0]).name)
            if command in ("initrd", "initrdefi", "initrd16"):
                initrds.extend(Path(item).name for item in shlex.split(operands, comments=True))
        if len(kernels) == 1 and kernels[0].startswith("vmlinuz-"):
            release = kernels[0].removeprefix("vmlinuz-")
            if "initrd.img-" + release in initrds:
                entries[match.start()] = release
    return config, entries


def grub_assignments(config, name):
    return {v.strip("\"'") for v in re.findall(rf"^[ \t]*set[ \t]+{name}=(\S+)", config, re.M)}


def grub_default(config):
    defaults = grub_assignments(config, "default")
    require("0" in defaults and defaults <= {"0", "${next_entry}", "$next_entry"},
            "GRUB default is saved or custom. Review the configured boot selection")
    env = GRUB_CONFIG.with_name("grubenv")
    if env.exists():
        require(not re.search(r"^next_entry=.+", run("grub-editenv", env, "list"), re.M),
                "GRUB has a one-time next_entry. Review it before proceeding")


def grub_preflight(previous):
    for tool in ("grub-mkconfig", "grub-script-check", "grub-editenv"):
        require(shutil.which(tool), f"Missing {tool}")
    require(GRUB_DEFAULTS.is_file() and GRUB_CONFIG.is_file() and not GRUB_CONFIG.is_symlink(),
            "A standard Debian GRUB2 setup is required")
    require(not GRUB_MENU.is_symlink() and (not GRUB_MENU.exists() or GRUB_MENU.is_file()),
            f"Managed settings must be a regular file: {GRUB_MENU}")
    kernel_files(previous)
    config, entries = grub_entries(GRUB_CONFIG)
    grub_default(config)
    require(previous in entries.values(), "Running kernel has no complete GRUB recovery entry")


def validate_grub(cfg, release, previous):
    config, entries = grub_entries(cfg)
    grub_default(config)
    first = re.search(r"^(menuentry|submenu)[ \t]", config, re.M)
    require(first and entries.get(first.start()) == release,
            f"GRUB default entry lacks the kernel/initrd pair for {release}. Do not reboot")
    require(previous in entries.values(), f"Missing GRUB entry for previous kernel {previous}. Do not reboot")
    require(grub_assignments(config, "timeout_style") == {"menu"}
            and grub_assignments(config, "timeout") == {"10"},
            "Generated GRUB menu is not set to 10 seconds. Check site settings before reboot")


def backup_grub():
    backup = Path(tempfile.mkdtemp(prefix="vnf-grub-backup.", dir=GRUB_CONFIG.parent))
    shutil.copy2(GRUB_CONFIG, backup / "grub.cfg")
    shutil.copy2(GRUB_DEFAULTS, backup / "default-grub")
    if GRUB_MENU.exists():
        shutil.copy2(GRUB_MENU, backup / GRUB_MENU.name)
    print(f"GRUB backup: {backup}", flush=True)
    return backup


def configure_grub(release, previous, backup=None):
    kernel_files(release)
    grub_preflight(previous)
    backup = backup or backup_grub()
    previous_menu = backup / GRUB_MENU.name
    GRUB_MENU.parent.mkdir(exist_ok=True, mode=0o755)
    with tempfile.TemporaryDirectory(prefix=".vnf-menu.", dir=GRUB_MENU.parent) as menu_temp:
        staged = Path(menu_temp) / GRUB_MENU.name
        staged.write_text(MENU_SETTINGS)
        staged.chmod(0o644)
        staged.replace(GRUB_MENU)
        try:
            with tempfile.TemporaryDirectory(prefix=".vnf-grub.", dir=GRUB_CONFIG.parent) as grub_temp:
                candidate = Path(grub_temp) / "grub.cfg"
                run("grub-mkconfig", "-o", candidate)
                validate_grub(candidate, release, previous)
                candidate.chmod(GRUB_CONFIG.stat().st_mode & 0o777)
                candidate.replace(GRUB_CONFIG)
        except BaseException:
            if previous_menu.exists():
                shutil.copy2(previous_menu, staged)
                staged.replace(GRUB_MENU)
            else:
                GRUB_MENU.unlink()
            raise


def boot(release, previous):
    kernel_files(release)
    kernel_files(previous)
    validate_grub(GRUB_CONFIG, release, previous)
    print(f"GRUB menu: 10 seconds. Default: {release}. Previous kernel: {previous}.")
    if shutil.which("dkms"):
        print(run("dkms", "status"))


def operate(args, work):
    info, packages, image = unpack(args.archive, args.sha256, work)
    print(json.dumps(packages, indent=2))
    backup = None
    if args.action in ("check", "install"):
        before = json.loads(args.before.read_text())
        current = snapshot()
        # Traffic isolation can change addresses and routes after the baseline.
        require(all(before[k] == current[k] for k in ("kernel", "packages")), "State changed since capture. Review and collect again")
        require(before["packages"] == info["baseline"],
                "Build and target package lists differ. Export /var/lib/dpkg/status from this VNF and "
                "rebuild with --target-status")
        if image:
            grub_preflight(current["kernel"])
        subprocess.run(offline_apt(work, simulate=True), check=True)
        if args.action == "check":
            print("CHECK PASSED. Offline installation plan verified.", flush=True)
            return
        require(args.traffic_safe, "Confirm backup, console and traffic isolation first")
        if image:
            backup = backup_grub()
        subprocess.run(offline_apt(work), check=True)
        require(not run("dpkg", "--audit"), "Package configuration incomplete")
        run("apt-get", "check")
    for name, version in (packages | info["targets"]).items():
        require(installed(name) == version, "Version mismatch: " + name)
    if CA in packages:
        require(Path("/etc/ssl/certs/ca-certificates.crt").stat().st_size, "Empty CA bundle")
    if image:
        previous = (json.loads(args.before.read_text())["kernel"] if args.action == "verify"
                    else platform.release())
        if args.action in ("install", "configure-boot"):
            configure_grub(image, previous, backup)
        boot(image, previous)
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
    if CA in packages and not args.tls and sys.stdin.isatty():
        host = input("Enter an HTTPS hostname reachable from this VNF: ").strip()
        if host:
            args.tls.append(host)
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
    for action in ("build", "check", "install", "check-boot", "configure-boot", "verify"):
        p = sub.add_parser(action)
        p.add_argument("archive", type=Path)
        if action == "build":
            p.add_argument("--target-status", type=Path, help="dpkg status exported from the target VNF")
            p.add_argument("packages", nargs="*", metavar="package=version")
            continue
        p.add_argument("sha256")
        if action in ("check", "install", "verify"):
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
