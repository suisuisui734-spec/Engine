#!/usr/bin/env python3
"""Build a compact GameNative Bionic component payload (not an Android APK)."""
from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath
from typing import Any

GAME_NATIVE_REF = "2ff40e1829e9002b90af8fc2a211ec580a62446d"
GAME_NATIVE_MANIFEST = (
    "https://raw.githubusercontent.com/utkarshdalal/GameNative/"
    + GAME_NATIVE_REF
    + "/manifest.json"
)
ALLOWED_DOWNLOAD_HOSTS = {"downloads.gamenative.app"}
MAX_DOWNLOAD_BYTES = 8 * 1024 * 1024 * 1024
USER_AGENT = "Engine-Runtime-Lite/0.2 (+https://github.com/suisuisui734-spec/Engine)"


class BuildError(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_elf64_architecture(path: Path, expected_machine: int, label: str) -> int:
    """Require a little-endian ELF64 executable with the requested e_machine."""
    try:
        with path.open("rb") as stream:
            header = stream.read(20)
    except OSError as exc:
        raise BuildError(f"Cannot read {label} ELF header at {path}: {exc}") from exc
    if len(header) < 20 or header[:4] != b"\x7fELF":
        raise BuildError(f"{label} is not a valid ELF executable: {path}")
    if header[4] != 2:
        raise BuildError(f"{label} must be ELF64 (EI_CLASS=2): {path}")
    if header[5] != 1:
        raise BuildError(f"{label} must be little-endian ELF (EI_DATA=1): {path}")
    machine = int.from_bytes(header[18:20], "little")
    if machine != expected_machine:
        names = {62: "x86_64", 183: "AArch64"}
        actual = names.get(machine, f"e_machine={machine}")
        expected = names.get(expected_machine, f"e_machine={expected_machine}")
        raise BuildError(f"{label} architecture mismatch: expected {expected}, found {actual}: {path}")
    return machine


def download(url: str, destination: Path) -> int:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_DOWNLOAD_HOSTS:
        raise BuildError(f"Unapproved component download host: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".part")
    count = 0
    try:
        with urllib.request.urlopen(request, timeout=90) as response, temporary.open("wb") as out:
            length = response.headers.get("Content-Length")
            if length and int(length) > MAX_DOWNLOAD_BYTES:
                raise BuildError(f"Download is unexpectedly large: {url}")
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                count += len(block)
                if count > MAX_DOWNLOAD_BYTES:
                    raise BuildError(f"Download exceeded safety limit: {url}")
                out.write(block)
        if count == 0:
            raise BuildError(f"Empty download: {url}")
        temporary.replace(destination)
        return count
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def fetch_manifest() -> tuple[dict[str, Any], str]:
    request = urllib.request.Request(GAME_NATIVE_MANIFEST, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            raw = response.read(16 * 1024 * 1024 + 1)
    except (urllib.error.URLError, TimeoutError) as exc:
        raise BuildError(f"Could not fetch pinned GameNative manifest: {exc}") from exc
    if len(raw) > 16 * 1024 * 1024:
        raise BuildError("Upstream manifest exceeded 16 MiB.")
    try:
        manifest = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BuildError(f"Upstream manifest is not valid JSON: {exc}") from exc
    if manifest.get("version") != 1 or not isinstance(manifest.get("items"), dict):
        raise BuildError("Unsupported or malformed GameNative manifest.")
    return manifest, hashlib.sha256(raw).hexdigest()


def resolve_component(manifest: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    category = spec["category"]
    candidates = manifest["items"].get(category, [])
    matches = [item for item in candidates if str(item.get("id")) == str(spec["id"])]
    if len(matches) != 1:
        raise BuildError(
            f"Expected exactly one {category} entry with id {spec['id']!r}; "
            f"found {len(matches)}."
        )
    item = matches[0]
    if item.get("variant", "").lower() != "bionic":
        raise BuildError(f"{category}/{spec['id']} is not a Bionic component.")
    url = item.get("url", "")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_DOWNLOAD_HOSTS:
        raise BuildError(f"Component URL is not on the approved upstream host: {url}")
    return item


def safe_archive_extract(archive: Path, destination: Path, work_dir: Path) -> None:
    """Extract tar.xz/.tar.zst component payloads while rejecting unsafe members."""
    with archive.open("rb") as stream:
        magic = stream.read(8)
    raw_tar = work_dir / (archive.name + ".tar")
    if magic.startswith(b"\x28\xb5\x2f\xfd"):
        with raw_tar.open("wb") as out:
            subprocess.run(["zstd", "-q", "-d", "-c", str(archive)], check=True, stdout=out)
        tar_path = raw_tar
    elif magic.startswith(b"\xfd7zXZ\x00"):
        with raw_tar.open("wb") as out:
            subprocess.run(["xz", "-d", "-c", str(archive)], check=True, stdout=out)
        tar_path = raw_tar
    else:
        tar_path = archive

    destination.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(tar_path, mode="r:*") as tar:
            members = tar.getmembers()
            if not members:
                raise BuildError(f"Archive is empty: {archive.name}")
            # Strip macOS AppleDouble sidecars: they are Finder metadata, not
            # runtime payload, and otherwise waste space in the final bundle.
            members = [
                member for member in members
                if "__MACOSX" not in PurePosixPath(member.name).parts
                and not PurePosixPath(member.name).name.startswith("._")
            ]
            if not members:
                raise BuildError(f"Archive contains no runtime files after metadata filtering: {archive.name}")
            for member in members:
                name = PurePosixPath(member.name)
                if name.is_absolute() or ".." in name.parts:
                    raise BuildError(f"Unsafe archive path in {archive.name}: {member.name}")
                if member.isdev() or member.isfifo():
                    raise BuildError(f"Unsupported special file in {archive.name}: {member.name}")
                if member.issym() or member.islnk():
                    # Symlink targets are relative to the member's parent;
                    # hard-link targets are archive-root-relative. Permit
                    # safe internal patterns such as bin/tool -> ../lib/tool,
                    # but reject any target that escapes the component root.
                    link = PurePosixPath(member.linkname)
                    if link.is_absolute():
                        raise BuildError(
                            f"Absolute archive link in {archive.name}: "
                            f"{member.name} -> {member.linkname}"
                        )
                    if member.issym():
                        base_parts = list(PurePosixPath(member.name).parent.parts)
                        target_parts = base_parts + list(link.parts)
                    else:
                        target_parts = list(link.parts)
                    normalized_parts: list[str] = []
                    for part in target_parts:
                        if part in ("", "."):
                            continue
                        if part == "..":
                            if not normalized_parts:
                                raise BuildError(
                                    f"Archive link escapes component root in {archive.name}: "
                                    f"{member.name} -> {member.linkname}"
                                )
                            normalized_parts.pop()
                        else:
                            normalized_parts.append(part)
            if hasattr(tarfile, "data_filter"):
                tar.extractall(destination, members=members, filter="data")
            else:
                tar.extractall(destination, members=members)
    except (tarfile.TarError, OSError, subprocess.CalledProcessError) as exc:
        raise BuildError(f"Cannot safely extract {archive.name}: {exc}") from exc
    finally:
        raw_tar.unlink(missing_ok=True)


def validate_wcp(
    component_dir: Path,
    spec: dict[str, Any],
    expected_id: str,
) -> tuple[str, int]:
    profile_file = component_dir / "profile.json"
    if not profile_file.is_file():
        raise BuildError(f"{spec['category']}/{expected_id} has no profile.json.")
    try:
        package_profile = json.loads(profile_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BuildError(f"Invalid profile.json for {spec['category']}/{expected_id}: {exc}") from exc
    expected_type = spec.get("expected_type")
    if expected_type and str(package_profile.get("type", "")).lower() != expected_type.lower():
        raise BuildError(
            f"{spec['category']}/{expected_id}: expected profile type "
            f"{expected_type!r}, found {package_profile.get('type')!r}."
        )
    files = package_profile.get("files", [])
    if not isinstance(files, list):
        raise BuildError(f"{spec['category']}/{expected_id} has a malformed component file list.")

    if not files and str(package_profile.get("type", "")).lower() in {"proton", "wine"}:
        # GameNative supports Proton base packages with an empty target-file
        # list when the Wine tree and prefix pack are declared in wine metadata.
        wine = package_profile.get("proton") or package_profile.get("wine")
        if not isinstance(wine, dict):
            raise BuildError(f"{spec['category']}/{expected_id} has no Wine/Proton layout metadata.")
        for key, expected_kind in (("binPath", "dir"), ("libPath", "dir"), ("prefixPack", "file")):
            value = wine.get(key)
            if not isinstance(value, str) or not value:
                raise BuildError(f"{spec['category']}/{expected_id} is missing wine.{key}.")
            rel = PurePosixPath(value)
            if rel.is_absolute() or ".." in rel.parts:
                raise BuildError(f"Unsafe wine.{key} path in profile: {value}")
            resolved = component_dir.joinpath(*rel.parts)
            if expected_kind == "dir" and not resolved.is_dir():
                raise BuildError(f"Missing Proton {key} directory: {value}")
            if expected_kind == "file" and not resolved.is_file():
                raise BuildError(f"Missing Proton {key} file: {value}")
    elif not files:
        raise BuildError(f"{spec['category']}/{expected_id} has an empty component file list.")
    for item in files:
        source = item.get("source")
        target = item.get("target")
        if not isinstance(source, str) or not isinstance(target, str):
            raise BuildError(f"Malformed file entry in {spec['category']}/{expected_id}.")
        source_path = PurePosixPath(source)
        if source_path.is_absolute() or ".." in source_path.parts:
            raise BuildError(f"Unsafe source path in profile: {source}")
        if not (component_dir / source).is_file():
            raise BuildError(f"Missing component payload file: {source}")
        if ".." in PurePosixPath(target).parts:
            raise BuildError(f"Unsafe target path in profile: {target}")
    version_name = str(package_profile.get("versionName", expected_id))
    version_code = int(package_profile.get("versionCode", 0))
    return version_name, version_code


def directory_size(path: Path) -> int:
    total = 0
    for item in path.rglob("*"):
        if item.is_file() and not item.is_symlink():
            total += item.stat().st_size
    return total


def fetch_upstream_text(path: str, limit: int = 16 * 1024 * 1024) -> bytes:
    url = (
        "https://raw.githubusercontent.com/utkarshdalal/GameNative/"
        + GAME_NATIVE_REF
        + "/"
        + path.lstrip("/")
    )
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            data = response.read(limit + 1)
    except (urllib.error.URLError, TimeoutError) as exc:
        raise BuildError(f"Could not fetch upstream notice {path}: {exc}") from exc
    if len(data) > limit:
        raise BuildError(f"Upstream notice is unexpectedly large: {path}")
    if not data:
        raise BuildError(f"Upstream notice is empty: {path}")
    return data


def stage_component_files(
    component_dir: Path,
    overlay_dir: Path,
    spec: dict[str, Any],
) -> list[dict[str, str]]:
    """Apply WCP profile source->target mappings into a separate ImageFS overlay."""
    profile_path = component_dir / "profile.json"
    package_profile = json.loads(profile_path.read_text(encoding="utf-8"))
    files = package_profile.get("files", [])
    if not isinstance(files, list):
        raise BuildError(f"Malformed file list in {spec['category']}/{spec['id']}.")

    staged: list[dict[str, str]] = []
    component_root = component_dir.resolve(strict=True)
    overlay_root = overlay_dir.resolve()
    for entry in files:
        source = entry.get("source")
        target = entry.get("target")
        if not isinstance(source, str) or not isinstance(target, str):
            raise BuildError(f"Malformed source/target mapping in {spec['category']}/{spec['id']}.")
        source_rel = PurePosixPath(source)
        if source_rel.is_absolute() or ".." in source_rel.parts:
            raise BuildError(f"Unsafe component source path: {source}")

        # Resolve the same six path templates used by GameNative ContentsManager.
        template_roots = {
            "${libdir}": "usr/lib",
            "${system32}": "home/xuser/.wine/drive_c/windows/system32",
            "${syswow64}": "home/xuser/.wine/drive_c/windows/syswow64",
            "${localbin}": "usr/local/bin",
            "${bindir}": "usr/bin",
            "${sharedir}": "usr/share",
        }
        target_value = target.strip()
        resolved_target = None
        for token, root in template_roots.items():
            if target_value == token or target_value.startswith(token + "/"):
                suffix = target_value[len(token):].lstrip("/")
                resolved_target = PurePosixPath(root) / PurePosixPath(suffix)
                break
        if resolved_target is None:
            target_rel = PurePosixPath(target_value.lstrip("/"))
        else:
            target_rel = resolved_target
        if target_rel.is_absolute() or not target_rel.parts or ".." in target_rel.parts or any(part.startswith("$") for part in target_rel.parts):
            raise BuildError(f"Unsafe or unsupported component target path: {target}")

        source_file = (component_dir / Path(*source_rel.parts)).resolve(strict=True)
        try:
            source_file.relative_to(component_root)
        except ValueError as exc:
            raise BuildError(f"Component source escapes package directory: {source}") from exc
        if not source_file.is_file():
            raise BuildError(f"Mapped source is not a regular file: {source}")

        destination = overlay_root.joinpath(*target_rel.parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            if not destination.is_file() or sha256_file(destination) != sha256_file(source_file):
                raise BuildError(
                    f"Conflicting component target {target}; refusing silent overwrite."
                )
        else:
            shutil.copy2(source_file, destination)

        # GameNative's Box64 package uses a Bionic executable installed under
        # ${bindir} or ${localbin}. Ensure the ARM64 launcher bit survives WCP
        # extraction, whose tar mode may be 0660.
        if str(spec.get("category", "")).lower() == "box64" and destination.name == "box64":
            destination.chmod(0o755)

        staged.append(
            {
                "component": str(spec["category"]),
                "component_id": str(spec["id"]),
                "source": source,
                "target": target_rel.as_posix(),
                "sha256": sha256_file(destination),
            }
        )
    return staged



def extract_proton_prefix_pack(prefix_pack: Path, destination: Path) -> dict[str, Any]:
    """Safely expand the pinned Proton prefixPack.txz into an Engine prefix template."""
    destination.mkdir(parents=True, exist_ok=False)
    try:
        with tarfile.open(prefix_pack, mode="r:xz") as archive:
            members = archive.getmembers()
            if not members or len(members) > 10000:
                raise BuildError("Proton prefix pack is empty or has too many entries.")
            seen: set[str] = set()
            directories: list[tarfile.TarInfo] = []
            regular_files: list[tarfile.TarInfo] = []
            symlinks: list[tarfile.TarInfo] = []
            total_bytes = 0
            allowed_links = {
                ".wine/dosdevices/c:": "../drive_c",
                ".wine/dosdevices/z:": "/",
            }
            for member in members:
                member_path = PurePosixPath(member.name)
                if member_path.is_absolute() or ".." in member_path.parts:
                    raise BuildError(f"Unsafe Proton prefix member path: {member.name}")
                if not member_path.parts or member_path.parts[0] != ".wine":
                    raise BuildError(f"Unexpected Proton prefix root: {member.name}")
                normalized = member_path.as_posix().rstrip("/")
                if normalized in seen:
                    raise BuildError(f"Duplicate Proton prefix member: {normalized}")
                seen.add(normalized)
                if member.isdir():
                    directories.append(member)
                elif member.isfile():
                    if member.size < 0:
                        raise BuildError(f"Invalid file size in Proton prefix: {member.name}")
                    total_bytes += member.size
                    if total_bytes > 512 * 1024 * 1024:
                        raise BuildError("Proton prefix pack expands beyond the 512 MiB safety limit.")
                    regular_files.append(member)
                elif member.issym():
                    expected_target = allowed_links.get(normalized)
                    if expected_target is None or member.linkname != expected_target:
                        raise BuildError(f"Unexpected Proton prefix symlink: {member.name} -> {member.linkname}")
                    symlinks.append(member)
                else:
                    raise BuildError(f"Unsupported Proton prefix member type: {member.name}")
            actual_links = {PurePosixPath(member.name).as_posix().rstrip("/") for member in symlinks}
            if actual_links != set(allowed_links):
                raise BuildError("Proton prefix pack must contain exactly the expected c: and z: links.")
            if not any(m.name.rstrip("/") == ".wine" and m.isdir() for m in directories):
                raise BuildError("Proton prefix pack is missing the .wine root directory.")
            for member in sorted(directories, key=lambda item: len(PurePosixPath(item.name).parts)):
                destination.joinpath(*PurePosixPath(member.name).parts).mkdir(parents=True, exist_ok=True)
            manifest_files: list[dict[str, Any]] = []
            for member in regular_files:
                target = destination.joinpath(*PurePosixPath(member.name).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                source = archive.extractfile(member)
                if source is None:
                    raise BuildError(f"Cannot read Proton prefix member: {member.name}")
                with source, target.open("xb") as output:
                    shutil.copyfileobj(source, output, length=1024 * 1024)
                target.chmod(member.mode & 0o777)
                manifest_files.append({
                    "path": PurePosixPath(member.name).as_posix(),
                    "size": target.stat().st_size,
                    "sha256": sha256_file(target),
                })
            for member in symlinks:
                target = destination.joinpath(*PurePosixPath(member.name).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(member.linkname, target)
            for member in sorted(directories, key=lambda item: len(PurePosixPath(item.name).parts), reverse=True):
                destination.joinpath(*PurePosixPath(member.name).parts).chmod(member.mode & 0o777)
        for required in ("system.reg", "user.reg", "userdef.reg"):
            if not (destination / ".wine" / required).is_file():
                raise BuildError(f"Proton prefix template is missing .wine/{required}.")
        return {
            "format": 1,
            "root": ".wine",
            "source_archive": prefix_pack.name,
            "regular_file_count": len(regular_files),
            "directory_count": len(directories),
            "symlinks": [
                {"path": PurePosixPath(member.name).as_posix(), "target": member.linkname}
                for member in symlinks
            ],
            "expanded_bytes": total_bytes,
            "files": manifest_files,
        }
    except (tarfile.TarError, OSError, EOFError, lzma.LZMAError) as exc:
        raise BuildError(f"Cannot safely expand Proton prefix pack: {exc}") from exc


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def build(profile_path: Path, output_dir: Path) -> Path:
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    if profile.get("schema") != 1:
        raise BuildError("Unsupported runtime profile schema.")
    if profile.get("upstream", {}).get("ref") != GAME_NATIVE_REF:
        raise BuildError("Profile upstream ref does not match the pinned source revision.")

    manifest, manifest_sha = fetch_manifest()
    output_dir.mkdir(parents=True, exist_ok=True)
    archive_name = "Engine-Runtime-Lite-arm64-bionic-mali-g57.tar.zst"

    with tempfile.TemporaryDirectory(prefix="engine-runtime-") as temp_name:
        temp = Path(temp_name)
        runtime = temp / "runtime"
        downloads = temp / "downloads"
        runtime.mkdir()
        records: list[dict[str, Any]] = []

        for spec in profile["components"]:
            item = resolve_component(manifest, spec)
            source_url = item["url"]
            filename = Path(urllib.parse.urlparse(source_url).path).name
            if not filename:
                raise BuildError(f"Upstream URL has no filename: {source_url}")
            downloaded = downloads / filename
            size = download(source_url, downloaded)
            digest = sha256_file(downloaded)

            category = spec["category"]
            component_id = str(spec["id"])
            component_dir = runtime / "components" / category / component_id.replace("/", "_")
            safe_archive_extract(downloaded, component_dir, temp)

            is_profiled = spec.get("format") != "tzst"
            internal_version = None
            internal_code = None
            staged_files: list[dict[str, str]] = []
            package_profile: dict[str, Any] = {}
            if is_profiled:
                internal_version, internal_code = validate_wcp(component_dir, spec, component_id)
                package_profile = json.loads((component_dir / "profile.json").read_text(encoding="utf-8"))
                staged_files = stage_component_files(
                    component_dir,
                    runtime / "imagefs-overlay",
                    spec,
                )
            elif not any(component_dir.iterdir()):
                raise BuildError(f"Extracted {category}/{component_id} is empty.")

            wine_layout = package_profile.get("proton") or package_profile.get("wine")
            metadata = {
                "category": category,
                "manifest_id": component_id,
                "display_name": item.get("name", component_id),
                "variant": item.get("variant"),
                "source_url": source_url,
                "source_sha256": digest,
                "source_bytes": size,
                "package_filename": filename,
                "profile_type": spec.get("expected_type"),
                "profile_version_name": internal_version,
                "profile_version_code": internal_code,
                "archive_format": "tar.zst" if spec.get("format") == "tzst" else "GameNative WCP tar",
                "wine_layout": wine_layout if isinstance(wine_layout, dict) else None,
                "staged_file_count": len(staged_files),
            }
            write_json(component_dir / "engine-component.json", metadata)
            records.append(
                {
                    **metadata,
                    "extracted_bytes": directory_size(component_dir),
                    "relative_path": str(component_dir.relative_to(runtime)),
                }
            )
            print(
                f"[OK] {category}/{component_id}: "
                f"{size / (1024 * 1024):.1f} MiB download, sha256={digest[:16]}..."
            )

        # Expand the Proton prefix pack in CI so Android installation does not
        # depend on a device-side xz implementation.
        proton_record = next((row for row in records if row["category"] == "proton"), None)
        if proton_record is None:
            raise BuildError("The selected profile has no Proton component.")
        proton_component_dir = runtime / proton_record["relative_path"]
        proton_layout = proton_record.get("wine_layout") or {}
        wine_bin_rel = proton_layout.get("binPath")
        if not isinstance(wine_bin_rel, str) or not wine_bin_rel:
            raise BuildError("Proton profile does not declare wine.binPath.")
        wine_bin_path = PurePosixPath(wine_bin_rel)
        if wine_bin_path.is_absolute() or ".." in wine_bin_path.parts:
            raise BuildError(f"Unsafe Proton wine.binPath: {wine_bin_rel}")
        wine_launcher = proton_component_dir.joinpath(*wine_bin_path.parts, "wine")
        if not wine_launcher.is_file() or not os.access(wine_launcher, os.X_OK):
            raise BuildError(f"Proton Wine launcher is missing or not executable: {wine_launcher}")
        try:
            wine_resolved = wine_launcher.resolve(strict=True)
            wine_resolved.relative_to(proton_component_dir.resolve())
        except (OSError, ValueError) as exc:
            raise BuildError(f"Proton Wine launcher symlink escapes its component: {wine_launcher}") from exc
        wine_machine = validate_elf64_architecture(wine_resolved, 62, "Proton Wine")
        proton_record["wine_elf_validation"] = {
            "path": wine_launcher.relative_to(proton_component_dir).as_posix(),
            "resolved_path": wine_resolved.relative_to(proton_component_dir.resolve()).as_posix(),
            "machine": "x86_64",
            "e_machine": wine_machine,
        }

        prefix_pack_rel = proton_layout.get("prefixPack")
        if not isinstance(prefix_pack_rel, str) or not prefix_pack_rel:
            raise BuildError("Proton profile does not declare wine.prefixPack.")
        prefix_pack_path = PurePosixPath(prefix_pack_rel)
        if prefix_pack_path.is_absolute() or ".." in prefix_pack_path.parts:
            raise BuildError(f"Unsafe Proton prefixPack path: {prefix_pack_rel}")
        prefix_pack = proton_component_dir.joinpath(*prefix_pack_path.parts)
        if not prefix_pack.is_file():
            raise BuildError(f"Proton prefixPack is missing: {prefix_pack_rel}")
        prefix_template = runtime / "proton-prefix-template"
        prefix_template_manifest = extract_proton_prefix_pack(prefix_pack, prefix_template)
        prefix_template_manifest["component_id"] = proton_record["manifest_id"]
        prefix_template_manifest["source_package_sha256"] = proton_record["source_sha256"]
        prefix_pack_sha256 = sha256_file(prefix_pack)
        prefix_template_manifest["prefix_pack_sha256"] = prefix_pack_sha256
        write_json(runtime / "proton-prefix-template-manifest.json", prefix_template_manifest)

        # Emit a sha256sum-compatible list so Android can verify every regular
        # prefix file without Python or a JSON parser.
        checksum_lines = []
        for entry in prefix_template_manifest["files"]:
            relative = entry["path"]
            if not relative.startswith(".wine/") or any(ch in relative for ch in "\n\r\\"):
                raise BuildError(f"Unsupported path in generated Proton prefix: {relative!r}")
            checksum_lines.append(f"{entry['sha256']}  {relative}")
        (prefix_template / "proton-prefix-template.sha256").write_text(
            "\n".join(checksum_lines) + "\n",
            encoding="utf-8",
        )

        # The prefix archive is now expanded and verified; do not store both
        # compressed and uncompressed copies in the runtime payload.
        prefix_pack.unlink()
        proton_record["prefix_pack"] = {
            "source_path": prefix_pack_rel,
            "source_archive_sha256": prefix_pack_sha256,
            "expanded_template": "proton-prefix-template/.wine",
            "checksum_file": "proton-prefix-template/proton-prefix-template.sha256",
            "original_archive_retained": False,
        }
        proton_record["extracted_bytes"] = directory_size(proton_component_dir)
        component_metadata_path = proton_component_dir / "engine-component.json"
        component_metadata = json.loads(component_metadata_path.read_text(encoding="utf-8"))
        component_metadata["prefix_pack"] = proton_record["prefix_pack"]
        component_metadata["prefix_template_manifest_sha256"] = sha256_file(
            runtime / "proton-prefix-template-manifest.json"
        )
        write_json(component_metadata_path, component_metadata)

        overlay = runtime / "imagefs-overlay"
        overlay.mkdir(parents=True, exist_ok=True)
        box64_candidates = [
            overlay / "usr" / "bin" / "box64",
            overlay / "usr" / "local" / "bin" / "box64",
        ]
        box64_overlay = next(
            (candidate for candidate in box64_candidates
             if candidate.is_file() and (candidate.stat().st_mode & 0o111)),
            None,
        )
        if box64_overlay is None:
            raise BuildError(
                "The Box64 WCP profile did not stage an executable at "
                "the GameNative bindir/localbin destinations."
            )
        box64_machine = validate_elf64_architecture(box64_overlay, 183, "Box64")
        box64_overlay_rel = box64_overlay.relative_to(overlay).as_posix()

        # Build the authoritative manifest from the actual resolved overlay tree.
        # This avoids recording unresolved WCP tokens such as ${libdir} as install paths.
        overlay_files = []
        for overlay_file in sorted(overlay.rglob("*")):
            if overlay_file.is_symlink():
                raise BuildError(f"Symlink found in generated ImageFS overlay: {overlay_file}")
            if overlay_file.is_file():
                overlay_files.append(
                    {
                        "target": overlay_file.relative_to(overlay).as_posix(),
                        "sha256": sha256_file(overlay_file),
                    }
                )
        write_json(runtime / "imagefs-overlay-manifest.json", {
            "format": 1,
            "target": "Bionic ImageFS root",
            "files": overlay_files,
        })
        checksum_lines = [
            f"{entry['sha256']}  {entry['target']}"
            for entry in overlay_files
        ]
        (runtime / "imagefs-overlay.sha256").write_text(
            "\n".join(checksum_lines) + "\n", encoding="utf-8"
        )

        runner_source = Path(__file__).with_name("engine-runtime.sh")
        if not runner_source.is_file():
            raise BuildError("Missing scripts/engine-runtime.sh host launcher.")
        runner = runtime / "bin" / "engine"
        runner.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(runner_source, runner)
        runner.chmod(runner.stat().st_mode | 0o111)

        imagefs_installer_source = Path(__file__).with_name("engine-imagefs.sh")
        if not imagefs_installer_source.is_file():
            raise BuildError("Missing scripts/engine-imagefs.sh ImageFS overlay installer.")
        imagefs_installer = runtime / "bin" / "engine-imagefs"
        shutil.copy2(imagefs_installer_source, imagefs_installer)
        imagefs_installer.chmod(imagefs_installer.stat().st_mode | 0o111)

        imagefs_bootstrap_source = Path(__file__).with_name("engine_imagefs_bootstrap.py")
        if not imagefs_bootstrap_source.is_file():
            raise BuildError("Missing scripts/engine_imagefs_bootstrap.py ImageFS provisioning tool.")
        imagefs_bootstrap = runtime / "bin" / "engine-imagefs-bootstrap"
        shutil.copy2(imagefs_bootstrap_source, imagefs_bootstrap)
        imagefs_bootstrap.chmod(imagefs_bootstrap.stat().st_mode | 0o111)

        licenses = runtime / "licenses" / "gamenative"
        licenses.mkdir(parents=True, exist_ok=True)
        (licenses / "LICENSE").write_bytes(fetch_upstream_text("LICENSE"))
        (licenses / "THIRD_PARTY_NOTICES").write_bytes(fetch_upstream_text("THIRD_PARTY_NOTICES"))
        (licenses / "SOURCE.txt").write_text(
            "GameNative source revision: " + GAME_NATIVE_REF + "\n"
            "https://github.com/utkarshdalal/GameNative\n",
            encoding="utf-8",
        )

        runtime_profile = dict(profile)
        runtime_profile["components"] = records
        runtime_profile["upstream"]["manifest_sha256"] = manifest_sha
        runtime_profile["package_kind"] = "engine-runtime-payload-with-host-launcher"
        runtime_profile["imagefs_included"] = False
        runtime_profile["imagefs_base_source"] = {
            "filename": "imagefs_bionic.txz",
            "primary_url": "https://downloads.gamenative.app/imagefs_bionic.txz",
            "fallback_url": "https://pub-9fcd5294bd0d4b85a9d73615bf98f3b5.r2.dev/imagefs_bionic.txz",
            "upstream_source_revision": GAME_NATIVE_REF,
            "upstream_source_file": "app/src/main/java/app/gamenative/service/SteamService.kt",
            "sha256": None,
            "sha256_published_in_pinned_source": False,
            "download_and_install_implemented": True,
            "bootstrap_tool_included": True,
            "bootstrap_tool": "bin/engine-imagefs-bootstrap",
            "integrity_mode": "https-tls-only-upstream-no-published-sha256",
            "note": "The bundled bootstrap tool can download and extract the base and extras over allow-listed HTTPS, records locally computed hashes and provenance, and explicitly does not claim an independent publisher SHA-256 signature.",
            "companion_payloads": [
                {
                    "filename": "redirect.tzst",
                    "url": "https://raw.githubusercontent.com/utkarshdalal/GameNative/" + GAME_NATIVE_REF + "/app/src/main/assets/redirect.tzst",
                    "sha256": None
                },
                {
                    "filename": "extras.tzst",
                    "primary_url": "https://downloads.gamenative.app/container_files/extras.tzst",
                    "fallback_url": "https://pub-9fcd5294bd0d4b85a9d73615bf98f3b5.r2.dev/container_files/extras.tzst",
                    "sha256": None
                }
            ]
        }
        runtime_profile["imagefs_overlay_included"] = True
        runtime_profile["host_launcher_included"] = True
        runtime_profile["proton_prefix_template_included"] = True
        runtime_profile["proton_prefix_template"] = "proton-prefix-template/.wine"
        runtime_profile["proton_prefix_checksums"] = "proton-prefix-template/proton-prefix-template.sha256"
        runtime_profile["elf_validation"] = {
            "box64": {"path": box64_overlay_rel, "machine": "AArch64", "e_machine": box64_machine},
            "proton_wine": proton_record["wine_elf_validation"],
        }
        runtime_profile["self_booting"] = False
        write_json(runtime / "runtime-manifest.json", runtime_profile)
        bundled_profile = runtime / "profiles" / profile_path.name
        bundled_profile.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(profile_path, bundled_profile)

        note = """Engine Runtime Lite — modular runtime payload

Included:
- runtime/bin/engine: POSIX preflight and Box64 + Wine/Proton launcher.
- runtime/bin/engine-imagefs: verified ImageFS overlay, prefix, and Proton component-link installer.
- runtime/bin/engine-imagefs-bootstrap: Bionic ImageFS base/extras downloader and safe extractor (requires Python 3.12+ and zstd on the provisioning host).
- runtime/imagefs-overlay and imagefs-overlay.sha256: resolved target files and hashes.
- runtime/components: pinned upstream component packages and profile metadata.
- Build validates Box64 as ELF64 AArch64 and the Proton Wine launcher as ELF64 x86_64.
- runtime/proton-prefix-template/.wine: safely expanded default Proton prefix template.
- runtime/proton-prefix-template-manifest.json: prefix file hashes and approved symlink metadata.
- runtime/proton-prefix-template/proton-prefix-template.sha256: device-side sha256sum verification list.
- The original compressed prefixPack is removed after extraction to avoid duplicate storage.
- runtime/licenses/gamenative: upstream license and third-party notices.

Not included:
- Android APK or Android-native display/audio/input host.
- Bionic base ImageFS and extras archive themselves (the bundled bootstrapper provisions them on demand); proprietary redirect.tzst, game files, or a game-specific prefix.
- A promise of device compatibility or a successful game launch.

Provision a compatible Bionic ImageFS with
python3 runtime/bin/engine-imagefs-bootstrap --download-upstream --destination IMAGEFS.
The bootstrapper downloads the base and extras, validates archive paths and links, extracts into staging, and atomically activates the ImageFS. The upstream publishes no independent SHA-256 for either archive, so this mode relies on allow-listed HTTPS/TLS and records local hashes and the integrity caveat in engine-imagefs-provenance.json. For stronger offline verification, supply local archives and independently trusted SHA-256 values. Then run
runtime/bin/engine-imagefs doctor --imagefs IMAGEFS, then
runtime/bin/engine-imagefs install-overlay --imagefs IMAGEFS
--overlay runtime/imagefs-overlay, followed by
runtime/bin/engine-imagefs install-prefix --imagefs IMAGEFS
--template runtime/proton-prefix-template --proton-component
runtime/components/proton/proton-11.0-3-x86_64-3. The installer creates
/opt/proton-11.0-3-x86_64-3 and verifies the prefix. The overlay installer verifies
SHA-256 values, rejects traversal and symlink destinations, and only writes
manifest-listed files. The prefix installer verifies every regular prefix
file and the expected DOS-device links, and refuses to overwrite an existing
prefix. Then run runtime/bin/engine doctor with explicit Box64, Proton component,
game, and display paths. Use runtime-manifest.json, component manifests, and
proton-prefix-template-manifest.json for provenance.

Mali policy: retain the Android vendor/system graphics stack; never use
Turnip on Mali. Enable DXVK/VKD3D only after the host Vulkan path is verified.
A display server is required. Audio requires a separately working host bridge.
"""
        (runtime / "README.txt").write_text(note, encoding="utf-8")

        output = output_dir / archive_name
        output.unlink(missing_ok=True)
        subprocess.run(
            [
                "tar",
                "--sort=name",
                "--mtime=@0",
                "--owner=0",
                "--group=0",
                "--numeric-owner",
                "-I",
                "zstd -19 -T0",
                "-cf",
                str(output),
                "-C",
                str(temp),
                "runtime",
            ],
            check=True,
        )
        subprocess.run(["zstd", "-t", str(output)], check=True, stdout=subprocess.DEVNULL)
        subprocess.run(
            ["tar", "--zstd", "-tf", str(output)],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        digest = sha256_file(output)
        (output_dir / (archive_name + ".sha256")).write_text(
            f"{digest}  {archive_name}\n", encoding="utf-8"
        )
        summary = {
            "archive": archive_name,
            "sha256": digest,
            "compressed_bytes": output.stat().st_size,
            "component_count": len(records),
            "components": [
                {
                    "category": row["category"],
                    "id": row["manifest_id"],
                    "source_sha256": row["source_sha256"],
                }
                for row in records
            ],
            "imagefs_included": False,
            "imagefs_overlay_included": True,
            "host_launcher_included": True,
            "game_data_included": False,
            "apk_included": False,
        }
        write_json(output_dir / "build-summary.json", summary)
        print(
            f"[DONE] {output.name}: {output.stat().st_size / (1024 * 1024):.1f} MiB "
            f"compressed; sha256={digest}"
        )
        return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=Path("dist"))
    args = parser.parse_args()
    try:
        build(args.profile, args.output_dir)
    except (BuildError, OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"BUILD FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
