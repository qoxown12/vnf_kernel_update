import argparse
import io
import json
from pathlib import Path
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
        vnf.run("apt-get", "-s", "--no-download", "--no-remove", "install", self.work / deb.name)

    def simulate(self, action, baseline="a", safe=False, kernel=None):
        before = self.root / "before"
        state = {"packages": "a", "kernel": "old", "failed": ""}
        vnf.save(before, state)
        args = argparse.Namespace(action=action, archive=self.tar, sha256="", before=before,
                                  after=self.root / "after", traffic_safe=safe, service=[], tls=[])
        with patch("vnf.unpack", return_value=({"baseline": baseline, "targets": {}}, {}, kernel)), \
             patch("vnf.snapshot", return_value=state), patch("vnf.boot"), \
             patch("vnf.subprocess.run") as run:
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
        self.simulate("check")
        self.assertEqual(self.calls.call_count, 1)
        self.assertIn("-s", self.calls.call_args.args[0])

    def test_wrong_boot(self):
        with self.assertRaisesRegex(ValueError, "running"):
            self.simulate("verify", kernel="new")


if __name__ == "__main__":
    unittest.main()
