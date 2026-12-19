import hashlib
import io
import json
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import engine_imagefs_bootstrap as bootstrap
from engine_imagefs_bootstrap import (BASE_URL, EXTRAS_URL, BootstrapError, install, install_from_upstream, validate_download_url)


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
            # A predictable sidecar used by older code must never be overwritten
            # or removed while extracting the caller-owned archive.
            sidecar = base / "extras.tzst.tar"
            sidecar.write_bytes(b"user-owned-data")
            destination = base / "imagefs"
            install(archive, base_digest, destination, extras, extras_digest)
            self.assertEqual(sidecar.read_bytes(), b"user-owned-data")
            helper = destination / "generate_interfaces_file.exe"
            self.assertEqual(helper.read_bytes(), b"helper")
            self.assertTrue(helper.stat().st_mode & 0o100)
            self.assertTrue((destination / "engine-imagefs-provenance.json").is_file())

    @unittest.skipUnless(shutil.which("zstd"), "zstd command is unavailable")
    def test_zstd_decompression_is_bounded_before_tar_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            tar_path = base / "oversized.tar"
            with tarfile.open(tar_path, "w") as tar:
                payload = b"x" * 4096
                info = tarfile.TarInfo("usr/bin/large")
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))
            compressed = base / "oversized.tzst"
            subprocess.run(
                ["zstd", "-q", "-f", str(tar_path), "-o", str(compressed)],
                check=True,
            )
            destination = base / "staging"
            destination.mkdir()
            with patch.object(bootstrap, "MAX_UNPACKED_BYTES", 64):
                with self.assertRaisesRegex(BootstrapError, "Decompressed archive exceeds"):
                    bootstrap.safe_extract(compressed, destination, zstd_compressed=True)
            self.assertFalse(any(destination.iterdir()))

    @unittest.skipUnless(shutil.which("zstd"), "zstd command is unavailable")
    def test_upstream_download_flow_installs_both_archives_and_provenance(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            destination = base / "imagefs"
            cache = base / "cache"

            def fake_download(url, target, label):
                if url == BASE_URL:
                    digest = self.make_archive(target)
                elif url == EXTRAS_URL:
                    tar_path = base / "extras.tar"
                    with tarfile.open(tar_path, "w") as tar:
                        payload = b"upstream-helper"
                        info = tarfile.TarInfo("generate_interfaces_file.exe")
                        info.size = len(payload)
                        tar.addfile(info, io.BytesIO(payload))
                    subprocess.run(
                        ["zstd", "-q", "-f", str(tar_path), "-o", str(target)],
                        check=True,
                    )
                    digest = hashlib.sha256(target.read_bytes()).hexdigest()
                else:
                    raise AssertionError(f"Unexpected upstream URL: {url}")
                return target.stat().st_size, digest, url

            with patch("engine_imagefs_bootstrap.download_archive", side_effect=fake_download):
                install_from_upstream(destination, cache)

            helper = destination / "generate_interfaces_file.exe"
            self.assertTrue(helper.is_file())
            self.assertTrue(helper.stat().st_mode & 0o100)
            provenance = json.loads(
                (destination / "engine-imagefs-provenance.json").read_text(encoding="utf-8")
            )
            self.assertEqual(provenance["base_archive"]["source_url"], BASE_URL)
            self.assertEqual(provenance["extras_archive"]["source_url"], EXTRAS_URL)
            self.assertEqual(
                provenance["integrity_mode"],
                "https-tls-only-upstream-no-published-sha256",
            )
            self.assertFalse(cache.exists() and any(cache.iterdir()))

    def test_download_uses_unique_temp_file_and_preserves_caller_sidecar(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            destination = base / "imagefs.txz"
            sidecar = base / "imagefs.txz.part"
            sidecar.write_bytes(b"user-owned-data")

            class FakeResponse(io.BytesIO):
                headers = {"Content-Length": "7"}

                def geturl(self):
                    return BASE_URL

            with patch("engine_imagefs_bootstrap.urllib.request.urlopen", return_value=FakeResponse(b"payload")):
                size, digest, final_url = bootstrap.download_archive(
                    BASE_URL, destination, "test"
                )

            self.assertEqual(size, 7)
            self.assertEqual(digest, hashlib.sha256(b"payload").hexdigest())
            self.assertEqual(final_url, BASE_URL)
            self.assertEqual(destination.read_bytes(), b"payload")
            self.assertEqual(sidecar.read_bytes(), b"user-owned-data")

    def test_download_refuses_existing_destination_without_overwriting(self):
        with tempfile.TemporaryDirectory() as temp:
            destination = Path(temp) / "imagefs.txz"
            destination.write_bytes(b"caller-owned-data")
            with patch("engine_imagefs_bootstrap.urllib.request.urlopen") as urlopen:
                with self.assertRaisesRegex(bootstrap.BootstrapError, "already exists"):
                    bootstrap.download_archive(BASE_URL, destination, "base")
                urlopen.assert_not_called()
            self.assertEqual(destination.read_bytes(), b"caller-owned-data")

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
