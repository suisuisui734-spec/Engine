import hashlib
import io
import tarfile
import tempfile
import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from engine_imagefs_bootstrap import BootstrapError, install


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
