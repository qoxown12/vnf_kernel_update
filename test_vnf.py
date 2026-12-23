import argparse
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import vnf


class Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.tar = self.root / "test.tar.gz"
        self.work = self.root / "work"
        self.work.mkdir()

    def archive(self, entries):
        with tarfile.open(self.tar, "w:gz") as tar:
            for name, data in entries:
                member = tarfile.TarInfo(name)
                member.size = len(data)
                tar.addfile(member, io.BytesIO(data))

    def test_escape(self):
        self.archive([("../escape.deb", b"x")])
        with self.assertRaises(ValueError):
            vnf.unpack(self.tar, vnf.digest(self.tar), self.work)
        self.assertFalse((self.root / "escape.deb").exists())

    def test_bad_hash(self):
        self.archive([])
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            vnf.unpack(self.tar, "bad", self.work)

    def test_modified_package(self):
        self.archive([("manifest.json", b'{"files":{}}'), ("x.deb", b"changed")])
        with self.assertRaisesRegex(ValueError, "package set"):
            vnf.unpack(self.tar, vnf.digest(self.tar), self.work)

    def test_real_deb(self):
        src = self.root / "src"
        (src / "DEBIAN").mkdir(parents=True)
        (src / "DEBIAN/control").write_text(
            "Package: vnf-test-only\nVersion: 1\nArchitecture: all\n"
            "Maintainer: Test <test@example.org>\nDescription: test\n")
        deb = self.root / "test.deb"
        vnf.run("dpkg-deb", "--build", src, deb)
        manifest = {"files": {deb.name: vnf.digest(deb)}, "targets": {"vnf-test-only": "1"}}
        self.archive([("manifest.json", json.dumps(manifest).encode()), (deb.name, deb.read_bytes())])
        self.assertEqual(vnf.unpack(self.tar, vnf.digest(self.tar), self.work)[1], manifest["targets"])
        vnf.run(*vnf.offline_apt(self.work, simulate=True))

    @unittest.skipUnless(os.geteuid() == 0, "An isolated dpkg install requires root")
    def test_offline_apt_installs_local_deb(self):
        # Use an isolated dpkg database, root filesystem and APT configuration.
        dpkg_root = self.root / "sysroot"
        admindir = dpkg_root / "var/lib/dpkg"
        apt_config_dir = self.root / "empty-config"
        logs = self.root / "logs"
        for directory in (admindir, apt_config_dir, logs):
            directory.mkdir(parents=True)
        (admindir / "status").touch()
        config = self.root / "apt.conf"
        config.write_text(f'Dir::Etc::parts "{apt_config_dir}";\n'
                          f'Dir::Etc::main "{apt_config_dir / "apt.conf"}";\n')
        src = self.root / "src"
        (src / "DEBIAN").mkdir(parents=True)
        (src / "DEBIAN/control").write_text(
            "Package: vnf-offline-install-test\nVersion: 1\nArchitecture: all\n"
            "Maintainer: Test <test@example.org>\nDescription: temporary test\n"
        )
        payload = Path("usr/share/vnf-offline-install-test/marker")
        (src / payload).parent.mkdir(parents=True)
        (src / payload).write_text("local package\n")
        vnf.run("dpkg-deb", "--build", src, self.work / "test.deb")
        options = ["-o", f"Dir::State::status={admindir}/status",
                   "-o", f"Dir::State::extended_states={self.root}/extended_states",
                   "-o", f"Dir::Log={logs}", "-o", "APT::Sandbox::User=root",
                   "-o", f"DPkg::Options::=--root={dpkg_root}", "--assume-yes"]
        env = dict(os.environ, APT_CONFIG=str(config), LC_ALL="C")
        result = subprocess.run(vnf.offline_apt(self.work, options), env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((dpkg_root / payload).read_text(), "local package\n")
        self.assertEqual(vnf.installed("vnf-offline-install-test", admindir), "1")

    def test_build_uses_exported_target_dependency_state(self):
        status = self.root / "exported.status"
        status.write_text(
            "Package: vnf-test-only\nStatus: install ok installed\nVersion: 1\n"
            "Architecture: all\nMaintainer: Test <test@example.org>\nDescription: test\n\n"
            "Package: vnf-target-dependency\nStatus: install ok installed\nVersion: 1\n"
            "Architecture: all\nMaintainer: Test <test@example.org>\nDescription: test\n"
        )
        src = self.root / "src"
        (src / "DEBIAN").mkdir(parents=True)
        (src / "DEBIAN/control").write_text(
            "Package: vnf-test-only\nVersion: 2\nArchitecture: all\n"
            "Depends: vnf-target-dependency (= 1)\n"
            "Maintainer: Test <test@example.org>\nDescription: test\n"
        )
        deb = self.root / "test.deb"
        vnf.run("dpkg-deb", "--build", src, deb)
        args = argparse.Namespace(target_status=status, packages=["vnf-test-only=2"], archive=self.tar)
        run = vnf.subprocess.run

        def simulate_download(command, **kwargs):
            if command[0:2] == ["apt-get", "update"]:
                return
            if "--download-only" in command:
                self.assertIn(f"Dir::State::status={self.work}/target-dpkg/status", command)
                shutil.copyfile(deb, self.work / deb.name)
                return
            return run(command, **kwargs)

        with patch("vnf.subprocess.run", side_effect=simulate_download):
            vnf.build(args, self.work)
        with tarfile.open(self.tar) as archive:
            manifest = json.load(archive.extractfile("manifest.json"))
        self.assertEqual(manifest["baseline"], "vnf-target-dependency\t1\nvnf-test-only\t1")

    def simulate(self, action, baseline="a", safe=False, kernel=None, apt_error=None):
        before = self.root / "before"
        state = {"packages": "a", "kernel": "old", "failed": ""}
        vnf.save(before, state)
        args = argparse.Namespace(action=action, archive=self.tar, sha256="", before=before,
                                  after=self.root / "after", traffic_safe=safe, service=[], tls=[])
        with patch("vnf.unpack", return_value=({"baseline": baseline, "targets": {}}, {}, kernel)), \
             patch("vnf.snapshot", return_value=state), patch("vnf.boot"), \
             patch("vnf.subprocess.run", side_effect=apt_error) as run:
            self.calls = run
            vnf.operate(args, self.work)

    def test_mismatch(self):
        with self.assertRaisesRegex(ValueError, "package lists"):
            self.simulate("install", "b", True)
        self.calls.assert_not_called()

    def test_no_approval(self):
        with self.assertRaisesRegex(ValueError, "traffic"):
            self.simulate("install")
        self.assertEqual(self.calls.call_count, 1)
        self.assertIn("-s", self.calls.call_args.args[0])

    def test_check_only(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.simulate("check")
        self.assertEqual(self.calls.call_count, 1)
        self.assertIn("-s", self.calls.call_args.args[0])
        self.assertEqual(output.getvalue().splitlines()[-1],
                         "CHECK PASSED. Offline installation plan verified.")

    def test_failed_apt_check_does_not_report_success(self):
        output = io.StringIO()
        error = subprocess.CalledProcessError(100, ["apt-get", "-s"])
        with redirect_stdout(output), self.assertRaises(subprocess.CalledProcessError):
            self.simulate("check", apt_error=error)
        self.assertNotIn("CHECK PASSED", output.getvalue())

    def test_wrong_boot(self):
        with self.assertRaisesRegex(ValueError, "running"):
            self.simulate("verify", kernel="new")


class GrubTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = self.root / "grub.cfg"
        self.defaults = self.root / "default-grub"
        self.menu = self.root / "grub.d/zzzz-vnf-kernel-menu.cfg"
        self.defaults.write_text("GRUB_DEFAULT=0\n")
        self.cfg.write_text(self.config())
        for name, path in (("GRUB_CONFIG", self.cfg), ("GRUB_DEFAULTS", self.defaults), ("GRUB_MENU", self.menu)):
            ctx = patch.object(vnf, name, path)
            ctx.start()
            self.addCleanup(ctx.stop)

    def config(self, timeout=10, initrd="new", previous=True, default="0"):
        recovery = ""
        if previous:
            recovery = """submenu 'Advanced options' {
    menuentry 'old' {
        linux /boot/vmlinuz-old
        initrd /boot/initrd.img-old
    }
}
"""
        return f"""set default="{default}"
set timeout_style=menu
set timeout={timeout}
menuentry 'new' {{
    linux /boot/vmlinuz-new
    initrd /boot/intel-ucode.img /boot/initrd.img-{initrd}
}}
{recovery}"""

    @patch("vnf.run")
    def test_default_and_previous_entries(self, run):
        vnf.validate_grub(self.cfg, "new", "old")
        run.assert_called_once_with("grub-script-check", self.cfg)

    @patch("vnf.run")
    def test_reject_invalid_menu(self, run):
        for config, error in [
            (self.config(initrd="old"), "kernel/initrd pair"),
            (self.config(previous=False), "previous kernel"),
            (self.config(timeout=30), "10 seconds"),
            (self.config(default="${saved_entry}"), "saved or custom"),
            ("submenu 'custom first item' {\n}\n" + self.config(), "default entry"),
        ]:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                self.cfg.write_text(config)
                vnf.validate_grub(self.cfg, "new", "old")

    @patch("vnf.run")
    def test_reject_next_entry(self, run):
        self.cfg.with_name("grubenv").touch()
        run.side_effect = ["", "next_entry=old"]
        with self.assertRaisesRegex(ValueError, "next_entry"):
            vnf.validate_grub(self.cfg, "new", "old")

    @patch("vnf.kernel_files")
    @patch("vnf.grub_preflight")
    @patch("vnf.run")
    def test_validate_before_replace(self, run, preflight, kernel_files):
        original = "# working config\n"
        self.cfg.write_text(original)
        self.menu.parent.mkdir()
        self.menu.write_text("# existing drop-in\n")

        def generate(candidate_content):
            def command(*args):
                if args[0] == "grub-mkconfig":
                    self.assertEqual(self.cfg.read_text(), original)
                    self.assertEqual(self.menu.read_text(), vnf.MENU_SETTINGS)
                    args[-1].write_text(candidate_content)
                return ""
            return command

        run.side_effect = generate(self.config(timeout=30))
        with self.assertRaisesRegex(ValueError, "10 seconds"):
            vnf.configure_grub("new", "old")
        self.assertEqual(self.cfg.read_text(), original)
        self.assertEqual(self.menu.read_text(), "# existing drop-in\n")

        run.side_effect = generate(self.config())
        vnf.configure_grub("new", "old")
        self.assertEqual(self.cfg.read_text(), self.config())
        self.assertEqual(self.menu.read_text(), vnf.MENU_SETTINGS)


if __name__ == "__main__":
    unittest.main()
