import io
import json
import lzma
import os
import tarfile
import tempfile
import unittest
from pathlib import Path

from scripts.build_runtime import (
    BuildError,
    extract_proton_prefix_pack,
    safe_archive_extract,
    stage_component_files,
    validate_elf64_architecture,
)


class SafeArchiveExtractTests(unittest.TestCase):
    def test_strips_macos_appledouble_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive_path = root / "payload.tar"
            with tarfile.open(archive_path, "w") as archive:
                for name, payload in (("bin/box64", b"runtime"), ("bin/._box64", b"finder"), ("__MACOSX/._box64", b"finder")):
                    info = tarfile.TarInfo(name)
                    info.size = len(payload)
                    archive.addfile(info, io.BytesIO(payload))
            destination = root / "out"
            safe_archive_extract(archive_path, destination, root)
            self.assertEqual((destination / "bin/box64").read_bytes(), b"runtime")
            self.assertFalse((destination / "bin/._box64").exists())
            self.assertFalse((destination / "__MACOSX").exists())


class StageComponentFilesTests(unittest.TestCase):
    def test_stages_profile_mapping_and_preserves_executable_mode(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            component = root / "component"
            (component / "bin").mkdir(parents=True)
            payload = component / "bin" / "box64"
            payload.write_bytes(b"fake-box64")
            payload.chmod(0o660)
            (component / "profile.json").write_text(
                json.dumps({
                    "type": "Box64",
                    "files": [{"source": "bin/box64", "target": "${bindir}/box64"}],
                }),
                encoding="utf-8",
            )
            spec = {"category": "box64", "id": "test"}
            overlay = root / "overlay"
            staged = stage_component_files(component, overlay, spec)
            installed = overlay / "usr" / "bin" / "box64"
            self.assertTrue(installed.is_file())
            self.assertTrue(os.access(installed, os.X_OK))
            self.assertEqual(installed.read_bytes(), b"fake-box64")
            self.assertEqual(staged[0]["target"], "usr/bin/box64")

    def test_resolves_localbin_template(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            component = root / "component"
            component.mkdir()
            payload = component / "box64"
            payload.write_bytes(b"fake-box64")
            payload.chmod(0o660)
            (component / "profile.json").write_text(
                json.dumps({
                    "files": [{"source": "box64", "target": "${localbin}/box64"}],
                }),
                encoding="utf-8",
            )
            overlay = root / "overlay"
            stage_component_files(
                component,
                overlay,
                {"category": "box64", "id": "localbin-test"},
            )
            installed = overlay / "usr" / "local" / "bin" / "box64"
            self.assertTrue(installed.is_file())
            self.assertTrue(os.access(installed, os.X_OK))

    def test_rejects_target_path_traversal(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            component = root / "component"
            component.mkdir()
            (component / "payload").write_text("data", encoding="utf-8")
            (component / "profile.json").write_text(
                json.dumps({
                    "files": [{"source": "payload", "target": "../../outside"}],
                }),
                encoding="utf-8",
            )
            with self.assertRaises(BuildError):
                stage_component_files(
                    component,
                    root / "overlay",
                    {"category": "test", "id": "unsafe"},
                )

    def test_rejects_component_source_escape(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            component = root / "component"
            component.mkdir()
            outside = root / "outside"
            outside.write_text("secret", encoding="utf-8")
            (component / "link").symlink_to(outside)
            (component / "profile.json").write_text(
                json.dumps({
                    "files": [{"source": "link", "target": "usr/bin/unsafe"}],
                }),
                encoding="utf-8",
            )
            with self.assertRaises(BuildError):
                stage_component_files(
                    component,
                    root / "overlay",
                    {"category": "test", "id": "unsafe"},
                )



class ProtonPrefixPackTests(unittest.TestCase):
    def _make_pack(self, pack: Path, entries: list[tuple[str, str, bytes | str | None]]) -> None:
        with tarfile.open(pack, "w:xz") as archive:
            for name, kind, payload in entries:
                info = tarfile.TarInfo(name)
                if kind == "dir":
                    info.type = tarfile.DIRTYPE
                    info.mode = 0o755
                    archive.addfile(info)
                elif kind == "file":
                    data = payload if isinstance(payload, bytes) else str(payload or "").encode()
                    info.size = len(data)
                    info.mode = 0o600
                    archive.addfile(info, io.BytesIO(data))
                elif kind == "symlink":
                    info.type = tarfile.SYMTYPE
                    info.linkname = str(payload)
                    archive.addfile(info)
                else:
                    raise AssertionError(kind)

    def test_extracts_known_prefix_and_links(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pack = root / "prefixPack.txz"
            self._make_pack(pack, [
                (".wine", "dir", None),
                (".wine/dosdevices", "dir", None),
                (".wine/drive_c", "dir", None),
                (".wine/system.reg", "file", b"system"),
                (".wine/user.reg", "file", b"user"),
                (".wine/userdef.reg", "file", b"userdef"),
                (".wine/dosdevices/c:", "symlink", "../drive_c"),
                (".wine/dosdevices/z:", "symlink", "/"),
            ])
            target = root / "template"
            manifest = extract_proton_prefix_pack(pack, target)
            self.assertTrue((target / ".wine/system.reg").is_file())
            self.assertEqual(os.readlink(target / ".wine/dosdevices/c:"), "../drive_c")
            self.assertEqual(os.readlink(target / ".wine/dosdevices/z:"), "/")
            self.assertEqual(manifest["regular_file_count"], 3)
            self.assertEqual(len(manifest["symlinks"]), 2)

    def test_rejects_archive_path_traversal(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pack = root / "prefixPack.txz"
            self._make_pack(pack, [(".wine", "dir", None), ("../escape", "file", b"no")])
            with self.assertRaises(BuildError):
                extract_proton_prefix_pack(pack, root / "template")

    def test_rejects_unapproved_symlink(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pack = root / "prefixPack.txz"
            self._make_pack(pack, [
                (".wine", "dir", None),
                (".wine/system.reg", "file", b"system"),
                (".wine/user.reg", "file", b"user"),
                (".wine/userdef.reg", "file", b"userdef"),
                (".wine/dosdevices/c:", "symlink", "../drive_c"),
                (".wine/dosdevices/z:", "symlink", "/"),
                (".wine/dosdevices/escape", "symlink", "../../outside"),
            ])
            with self.assertRaises(BuildError):
                extract_proton_prefix_pack(pack, root / "template")


class ElfArchitectureTests(unittest.TestCase):
    def _write_header(self, path: Path, machine: int, elf_class: int = 2, endian: int = 1) -> None:
        header = bytearray(20)
        header[:4] = b"\x7fELF"
        header[4] = elf_class
        header[5] = endian
        header[18:20] = machine.to_bytes(2, "little")
        path.write_bytes(header)

    def test_accepts_aarch64_box64(self):
        with tempfile.TemporaryDirectory() as temp:
            elf = Path(temp) / "box64"
            self._write_header(elf, 183)
            self.assertEqual(validate_elf64_architecture(elf, 183, "Box64"), 183)

    def test_accepts_x86_64_wine(self):
        with tempfile.TemporaryDirectory() as temp:
            elf = Path(temp) / "wine"
            self._write_header(elf, 62)
            self.assertEqual(validate_elf64_architecture(elf, 62, "Proton Wine"), 62)

    def test_rejects_wrong_architecture_and_class(self):
        with tempfile.TemporaryDirectory() as temp:
            elf = Path(temp) / "wrong-arch"
            self._write_header(elf, 62)
            with self.assertRaises(BuildError):
                validate_elf64_architecture(elf, 183, "Box64")
            self._write_header(elf, 183, elf_class=1)
            with self.assertRaises(BuildError):
                validate_elf64_architecture(elf, 183, "Box64")

    def test_rejects_non_elf_file(self):
        with tempfile.TemporaryDirectory() as temp:
            elf = Path(temp) / "not-elf"
            elf.write_bytes(b"not an executable")
            with self.assertRaises(BuildError):
                validate_elf64_architecture(elf, 183, "Box64")


if __name__ == "__main__":
    unittest.main()
