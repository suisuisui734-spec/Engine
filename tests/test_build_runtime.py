import json
import os
import tempfile
import unittest
from pathlib import Path

from scripts.build_runtime import BuildError, stage_component_files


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


if __name__ == "__main__":
    unittest.main()
