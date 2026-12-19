import hashlib
import io
import shutil
import subprocess
import tarfile
import tempfile
import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from engine_imagefs_bootstrap import BootstrapError, install, validate_download_url


class ImageFsBootstrapTests(unittest.TestCase):
    def make_archive(self, path: Path, entries=None) -> str:
        entries = entries or {
            "usr": ("dir", b""),
            "usr/bin": ("dir", b""),
            "usr/lib": ("dir", b""),
            "usr/bin/probe": ("file", b"arm64"),
        }
        with tarfile.open(path, "w:xz") as tar:
            for name, (kind, payload) in entries.items():
                info = tarfile.TarInfo(name)
                if kind == "dir":
                    info.type = tarfile.DIRTYPE
                    tar.addfile(info)
                elif kind == "file":
                    info.size = len(payload)
                    tar.addfile(info, io.BytesIO(payload))
                elif kind == "symlink":
                    info.type = tarfile.SYMTYPE
                    info.linkname = payload.decode()
                    tar.addfile(info)
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def test_installs_verified_imagefs_atomically(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            archive = base / "base.txz"
            digest = self.make_archive(archive)
            destination = base / "imagefs"
            install(archive, digest, destination)
            self.assertEqual((destination / "usr/bin/probe").read_bytes(), b"arm64")

    def test_rejects_digest_mismatch_without_destination(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            archive = base / "base.txz"
            self.make_archive(archive)
            destination = base / "imagefs"
            with self.assertRaisesRegex(BootstrapError, "SHA-256 mismatch"):
                install(archive, "0" * 64, destination)
            self.assertFalse(destination.exists())

    def test_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            archive = base / "bad.txz"
            digest = self.make_archive(archive, {
                "../escape": ("file", b"bad"),
                "usr": ("dir", b""),
                "usr/bin": ("dir", b""),
                "usr/lib": ("dir", b""),
            })
            with self.assertRaisesRegex(BootstrapError, "Unsafe archive path"):
                install(archive, digest, base / "imagefs")
            self.assertFalse((base / "escape").exists())

    def test_rejects_symlink_escape(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            archive = base / "symlink.txz"
            digest = self.make_archive(archive, {
                "usr": ("dir", b""),
                "usr/bin": ("symlink", b"../../outside"),
                "usr/bin/probe": ("file", b"bad"),
                "usr/lib": ("dir", b""),
            })
            with self.assertRaises(BootstrapError):
                install(archive, digest, base / "imagefs")
            self.assertFalse((base / "outside").exists())
            self.assertFalse((base / "imagefs").exists())

    def test_rejects_duplicate_archive_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            archive = base / "duplicate.txz"
            with tarfile.open(archive, "w:xz") as tar:
                for payload in (b"one", b"two"):
                    info = tarfile.TarInfo("usr/bin/probe")
                    info.size = len(payload)
                    tar.addfile(info, io.BytesIO(payload))
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            with self.assertRaisesRegex(BootstrapError, "Duplicate archive path"):
                install(archive, digest, base / "imagefs")

    def test_installs_base_and_zstd_extras_together(self):
        if shutil.which("zstd") is None:
            self.skipTest("zstd command is unavailable")
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            archive = base / "base.txz"
            base_digest = self.make_archive(archive)
            extras_tar = base / "extras.tar"
            with tarfile.open(extras_tar, "w") as tar:
                payload = b"helper"
                info = tarfile.TarInfo("generate_interfaces_file.exe")
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))
            extras = base / "extras.tzst"
            subprocess.run(["zstd", "-q", "-f", str(extras_tar), "-o", str(extras)], check=True)
            extras_digest = hashlib.sha256(extras.read_bytes()).hexdigest()
            destination = base / "imagefs"
            install(archive, base_digest, destination, extras, extras_digest)
            helper = destination / "generate_interfaces_file.exe"
            self.assertEqual(helper.read_bytes(), b"helper")
            self.assertTrue(helper.stat().st_mode & 0o100)
            self.assertTrue((destination / "engine-imagefs-provenance.json").is_file())

    def test_requires_extras_archive_and_digest_as_pair(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            archive = base / "base.txz"
            digest = self.make_archive(archive)
            with self.assertRaisesRegex(BootstrapError, "must be supplied together"):
                install(archive, digest, base / "imagefs", base / "missing.tzst", None)

    def test_rejects_unapproved_download_host(self):
        with self.assertRaisesRegex(BootstrapError, "Unapproved"):
            validate_download_url("https://example.com/imagefs_bionic.txz")

    def test_refuses_existing_destination(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            archive = base / "base.txz"
            digest = self.make_archive(archive)
            destination = base / "imagefs"
            destination.mkdir()
            with self.assertRaisesRegex(BootstrapError, "already exists"):
                install(archive, digest, destination)


if __name__ == "__main__":
    unittest.main()
