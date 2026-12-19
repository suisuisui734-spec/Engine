import io
import tarfile
import unittest

from scripts import engine_imagefs_bootstrap as bootstrap


def make_archive(entries):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name, kind, value in entries:
            info = tarfile.TarInfo(name)
            if kind == "file":
                data = value or b"x"
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
            elif kind == "dir":
                info.type = tarfile.DIRTYPE
                archive.addfile(info)
            elif kind == "fifo":
                info.type = tarfile.FIFOTYPE
                archive.addfile(info)
            elif kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = value
                archive.addfile(info)
            elif kind == "hardlink":
                info.type = tarfile.LNKTYPE
                info.linkname = value
                archive.addfile(info)
    stream.seek(0)
    return tarfile.open(fileobj=stream, mode="r:")


class ArchiveValidationTests(unittest.TestCase):
    def assert_rejected(self, entries):
        with make_archive(entries) as archive:
            with self.assertRaises(bootstrap.BootstrapError):
                bootstrap.validate_archive(archive)

    def test_accepts_normal_tree(self):
        with make_archive([("usr", "dir", None), ("usr/bin/tool", "file", b"ELF")]) as archive:
            self.assertEqual(len(bootstrap.validate_archive(archive)), 2)

    def test_rejects_parent_traversal(self):
        self.assert_rejected([("../escape", "file", b"x")])

    def test_rejects_absolute_path(self):
        self.assert_rejected([("/tmp/escape", "file", b"x")])

    def test_rejects_duplicate_member(self):
        self.assert_rejected([("usr/tool", "file", b"a"), ("usr/tool", "file", b"b")])

    def test_rejects_file_used_as_parent(self):
        self.assert_rejected([
            ("usr", "file", b"x"),
            ("usr/bin/tool", "file", b"ELF"),
        ])

    def test_rejects_child_before_file_parent(self):
        self.assert_rejected([
            ("usr/bin/tool", "file", b"ELF"),
            ("usr", "file", b"x"),
        ])

    def test_rejects_noncanonical_path_alias(self):
        self.assert_rejected([("usr//bin/tool", "file", b"x")])

    def test_rejects_fifo(self):
        self.assert_rejected([("dev/fifo", "fifo", None)])

    def test_rejects_empty_archive(self):
        self.assert_rejected([])

    def test_rejects_member_count_limit(self):
        old = bootstrap.MAX_MEMBERS
        bootstrap.MAX_MEMBERS = 1
        try:
            self.assert_rejected([("a", "file", b"x"), ("b", "file", b"x")])
        finally:
            bootstrap.MAX_MEMBERS = old

    def test_rejects_expanded_size_limit(self):
        old = bootstrap.MAX_UNPACKED_BYTES
        bootstrap.MAX_UNPACKED_BYTES = 1
        try:
            self.assert_rejected([("large", "file", b"xx")])
        finally:
            bootstrap.MAX_UNPACKED_BYTES = old

    def test_extract_rejects_escaping_symlink(self):
        with self.subTest("data filter rejects escaping symlink"):
            import tempfile
            from pathlib import Path
            with tempfile.TemporaryDirectory() as tmp:
                archive_path = Path(tmp) / "bad.tar"
                with tarfile.open(archive_path, "w") as archive:
                    info = tarfile.TarInfo("escape")
                    info.type = tarfile.SYMTYPE
                    info.linkname = "../../outside"
                    archive.addfile(info)
                with self.assertRaises(bootstrap.BootstrapError):
                    bootstrap.safe_extract(archive_path, Path(tmp), zstd_compressed=False)
                self.assertFalse((Path(tmp).parent / "outside").exists())


if __name__ == "__main__":
    unittest.main()
