#!/usr/bin/env python3
"""Provision a Bionic ImageFS from local archives or the pinned upstream endpoints.

Upstream does not publish SHA-256 digests for imagefs_bionic.txz or extras.tzst.
For upstream downloads this tool therefore relies on HTTPS/TLS to the allow-listed
GameNative hosts, computes local SHA-256 values, and records that limitation in
imagefs-provenance.json. For offline/local archives, explicit trusted digests are
required. The proprietary redirect.tzst shim is intentionally not downloaded.
"""
from __future__ import annotations

import argparse
import hashlib
import json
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
from typing import BinaryIO

BASE_URL = "https://downloads.gamenative.app/imagefs_bionic.txz"
EXTRAS_URL = "https://downloads.gamenative.app/container_files/extras.tzst"
ALLOWED_DOWNLOAD_HOSTS = {
    "downloads.gamenative.app",
    "pub-9fcd5294bd0d4b85a9d73615bf98f3b5.r2.dev",
}
USER_AGENT = "Engine-ImageFS-Bootstrap/0.3 (+https://github.com/suisuisui734-spec/Engine)"
MAX_ARCHIVE_BYTES = 8 * 1024 * 1024 * 1024
MAX_UNPACKED_BYTES = 24 * 1024 * 1024 * 1024
MAX_MEMBERS = 500_000
CHUNK_SIZE = 1024 * 1024


class BootstrapError(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_download_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_DOWNLOAD_HOSTS:
        raise BootstrapError(f"Unapproved ImageFS download URL: {url}")


def download_archive(url: str, destination: Path, label: str) -> tuple[int, str, str]:
    validate_download_url(url)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() or destination.is_symlink():
        raise BootstrapError(f"Download destination already exists; refusing to overwrite: {destination}")
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.engine-download-",
        suffix=".part",
        dir=destination.parent,
    )
    os.close(fd)
    temporary = Path(temporary_name)
    digest = hashlib.sha256()
    count = 0
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            final_url = response.geturl()
            validate_download_url(final_url)
            length_header = response.headers.get("Content-Length")
            expected_length = int(length_header) if length_header else None
            if expected_length is not None and (expected_length <= 0 or expected_length > MAX_ARCHIVE_BYTES):
                raise BootstrapError(f"{label} has an invalid or excessive Content-Length.")
            with temporary.open("wb") as out:
                while True:
                    block = response.read(CHUNK_SIZE)
                    if not block:
                        break
                    count += len(block)
                    if count > MAX_ARCHIVE_BYTES:
                        raise BootstrapError(f"{label} exceeded the 8 GiB download-size limit.")
                    out.write(block)
                    digest.update(block)
                    if expected_length:
                        percent = min(100, int(count * 100 / expected_length))
                        print(f"\r[{label}] download {percent:3d}%", end="", flush=True)
                    else:
                        print(f"\r[{label}] downloaded {count // (1024 * 1024)} MiB", end="", flush=True)
        if count == 0:
            raise BootstrapError(f"{label} download is empty.")
        if expected_length is not None and count != expected_length:
            raise BootstrapError(f"{label} download was truncated: expected {expected_length}, got {count}.")
        # Create the final name without replacing an existing caller-owned file.
        # A hard link is atomic and fails if destination appeared during download.
        os.link(temporary, destination)
        temporary.unlink()
        print()
        return count, digest.hexdigest(), final_url
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def validate_archive(archive: tarfile.TarFile) -> list[tarfile.TarInfo]:
    members = archive.getmembers()
    if not members or len(members) > MAX_MEMBERS:
        raise BootstrapError("Archive is empty or contains too many entries.")
    total = 0
    seen_paths: set[str] = set()
    entry_types: dict[str, str] = {}
    for member in members:
        path = PurePosixPath(member.name)
        normalized = str(path)
        if not path.parts or normalized in ("", "."):
            raise BootstrapError(f"Empty or root archive path: {member.name}")
        if path.is_absolute() or ".." in path.parts:
            raise BootstrapError(f"Unsafe archive path: {member.name}")
        # Reject aliases such as "usr//bin" and "usr/./bin" rather than
        # allowing multiple spellings of the same extraction target.
        canonical_name = member.name[:-1] if member.isdir() and member.name.endswith("/") else member.name
        if canonical_name != normalized:
            raise BootstrapError(f"Non-canonical archive path: {member.name}")
        if normalized in seen_paths:
            raise BootstrapError(f"Duplicate archive path: {member.name}")
        seen_paths.add(normalized)
        if member.isdev() or member.isfifo():
            raise BootstrapError(f"Special files are not allowed: {member.name}")
        if not (member.isdir() or member.isfile() or member.issym() or member.islnk()):
            raise BootstrapError(f"Unsupported archive entry type: {member.name}")
        kind = "directory" if member.isdir() else "other"
        entry_types[normalized] = kind
        if member.isfile():
            total += member.size
            if member.size < 0 or total > MAX_UNPACKED_BYTES:
                raise BootstrapError("Archive exceeds the unpacked-size safety limit.")

    # Extraction must not depend on member ordering: a regular file or link
    # cannot also be an ancestor of another archive member.
    for name, kind in entry_types.items():
        path = PurePosixPath(name)
        for index in range(1, len(path.parts)):
            ancestor = str(PurePosixPath(*path.parts[:index]))
            if ancestor in entry_types and entry_types[ancestor] != "directory":
                raise BootstrapError(
                    f"Archive path has a non-directory parent: {ancestor} (needed by {name})"
                )
    return members


def safe_extract(archive_path: Path, destination: Path, *, zstd_compressed: bool) -> None:
    raw_tar: Path | None = None
    tar_path = archive_path
    try:
        if zstd_compressed:
            if shutil.which("zstd") is None:
                raise BootstrapError("The zstd command is required to extract extras.tzst.")
            # Never create a predictable sidecar next to a caller-owned archive:
            # that path may already contain user data. Use a unique temporary file
            # and remove only the file created by this invocation.
            fd, raw_name = tempfile.mkstemp(
                prefix=".engine-imagefs-extras-",
                suffix=".tar",
                dir=destination,
            )
            os.close(fd)
            raw_tar = Path(raw_name)
            # Stream decompression into the staging area with a hard byte cap.
            # Checking tar member sizes after decompression is too late to prevent
            # a compressed archive bomb from exhausting the host filesystem.
            with raw_tar.open("wb") as out, tempfile.TemporaryFile() as error_log:
                process = subprocess.Popen(
                    ["zstd", "-q", "-d", "-c", str(archive_path)],
                    stdout=subprocess.PIPE,
                    stderr=error_log,
                )
                written = 0
                try:
                    assert process.stdout is not None
                    while True:
                        block = process.stdout.read(CHUNK_SIZE)
                        if not block:
                            break
                        written += len(block)
                        if written > MAX_UNPACKED_BYTES:
                            process.terminate()
                            process.wait()
                            raise BootstrapError(
                                "Decompressed archive exceeds the unpacked-size safety limit."
                            )
                        out.write(block)
                    return_code = process.wait()
                    if return_code != 0:
                        error_log.seek(0)
                        detail = error_log.read().decode("utf-8", "replace")[-1200:]
                        raise BootstrapError(
                            f"Could not decompress {archive_path.name}: {detail or return_code}"
                        )
                finally:
                    if process.poll() is None:
                        process.terminate()
                        process.wait()
                    if process.stdout is not None:
                        process.stdout.close()
            tar_path = raw_tar

        with tarfile.open(tar_path, mode="r:*") as tar:
            members = validate_archive(tar)
            # Allow shared directory entries, but never let the companion archive
            # replace a file or link already installed by the base filesystem.
            for member in members:
                target = destination.joinpath(*PurePosixPath(member.name).parts)
                if target.exists() or target.is_symlink():
                    if member.isdir() and target.is_dir() and not target.is_symlink():
                        continue
                    raise BootstrapError(f"Companion archive would overwrite existing path: {member.name}")
            tar.extractall(path=destination, filter="data")
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode("utf-8", "replace")[-1200:] if exc.stderr else str(exc)
        raise BootstrapError(f"Could not decompress {archive_path.name}: {detail}") from exc
    except (tarfile.TarError, OSError, ValueError) as exc:
        raise BootstrapError(f"Could not safely extract {archive_path.name}: {exc}") from exc
    finally:
        if raw_tar is not None:
            raw_tar.unlink(missing_ok=True)


def check_root(root: Path, require_extras: bool) -> None:
    for relative in ("usr", "usr/bin", "usr/lib"):
        target = root / relative
        if not target.is_dir() or target.is_symlink():
            raise BootstrapError(f"ImageFS is incomplete or unsafe: missing real directory {relative}/")
    if require_extras:
        # These are the executable payloads GameNative marks executable after
        # extracting extras.tzst. Some upstream builds omit individual helpers,
        # so validate and chmod each one when present instead of requiring all.
        expected = (
            "generate_interfaces_file.exe",
            "Steamless/Steamless.CLI.exe",
            "opt/mono-gecko-offline/wine-mono-11.0.0-x86.msi",
        )
        for name in expected:
            path = root / name
            if path.exists() or path.is_symlink():
                if not path.is_file() or path.is_symlink():
                    raise BootstrapError(f"Unsafe extras payload entry: {name}")
                path.chmod(0o755)


def _check_local_archive(path: Path, digest: str, label: str) -> str:
    if len(digest) != 64 or any(c not in "0123456789abcdefABCDEF" for c in digest):
        raise BootstrapError(f"{label} SHA-256 must be exactly 64 hexadecimal characters.")
    if not path.is_file() or path.is_symlink():
        raise BootstrapError(f"{label} must be an existing regular file, not a symlink.")
    if path.stat().st_size == 0 or path.stat().st_size > MAX_ARCHIVE_BYTES:
        raise BootstrapError(f"{label} is empty or exceeds the 8 GiB download-size limit.")
    actual = sha256_file(path)
    if actual.lower() != digest.lower():
        raise BootstrapError(f"{label} SHA-256 mismatch: expected {digest.lower()}, got {actual}")
    return actual


def install(
    archive_path: Path,
    expected_sha256: str,
    destination: Path,
    extras_archive: Path | None = None,
    extras_sha256: str | None = None,
) -> None:
    base_digest = _check_local_archive(archive_path, expected_sha256, "Base ImageFS")
    extras_digest = None
    if (extras_archive is None) != (extras_sha256 is None):
        raise BootstrapError("--extras-archive and --extras-sha256 must be supplied together.")
    if extras_archive is not None:
        extras_digest = _check_local_archive(extras_archive, extras_sha256 or "", "extras.tzst")

    _install_archives(
        archive_path,
        destination,
        base_digest,
        extras_archive,
        extras_digest,
        integrity_mode="caller-provided-sha256",
        base_url=None,
        extras_url=None,
    )


def install_from_upstream(destination: Path, cache_dir: Path | None = None) -> None:
    destination = destination.absolute()
    parent = destination.parent
    parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() or destination.is_symlink():
        raise BootstrapError(f"Destination already exists; refusing to overwrite: {destination}")
    if cache_dir is not None:
        cache_dir = cache_dir.absolute()
        cache_dir.mkdir(parents=True, exist_ok=True)
    workspace = Path(tempfile.mkdtemp(prefix=".engine-imagefs-download-", dir=cache_dir))
    try:
        base_path = workspace / "imagefs_bionic.txz"
        extras_path = workspace / "extras.tzst"
        print("[1/4] Downloading official Bionic base ImageFS over HTTPS.")
        base_size, base_digest, base_final_url = download_archive(BASE_URL, base_path, "base")
        print(f"[OK] base: {base_size} bytes; SHA-256 {base_digest}")
        print("[2/4] Downloading official extras.tzst over HTTPS.")
        extras_size, extras_digest, extras_final_url = download_archive(EXTRAS_URL, extras_path, "extras")
        print(f"[OK] extras: {extras_size} bytes; SHA-256 {extras_digest}")
        _install_archives(
            base_path,
            destination,
            base_digest,
            extras_path,
            extras_digest,
            integrity_mode="https-tls-only-upstream-no-published-sha256",
            base_url=base_final_url,
            extras_url=extras_final_url,
        )
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def _install_archives(
    base_archive: Path,
    destination: Path,
    base_digest: str,
    extras_archive: Path | None,
    extras_digest: str | None,
    *,
    integrity_mode: str,
    base_url: str | None,
    extras_url: str | None,
) -> None:
    destination = destination.absolute()
    parent = destination.parent
    parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() or destination.is_symlink():
        raise BootstrapError(f"Destination already exists; refusing to overwrite: {destination}")
    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.engine-stage-", dir=parent))
    try:
        print("[3/4] Extracting base ImageFS.")
        safe_extract(base_archive, staging, zstd_compressed=False)
        if extras_archive is not None:
            print("[4/4] Extracting extras.tzst.")
            safe_extract(extras_archive, staging, zstd_compressed=True)
        check_root(staging, require_extras=extras_archive is not None)
        provenance = {
            "schema": 1,
            "base_archive": {
                "name": "imagefs_bionic.txz",
                "sha256": base_digest,
                "source_url": base_url,
            },
            "extras_archive": None if extras_digest is None else {
                "name": "extras.tzst",
                "sha256": extras_digest,
                "source_url": extras_url,
            },
            "integrity_mode": integrity_mode,
            "upstream_sha256_published": False if integrity_mode.startswith("https-tls-only") else None,
            "redirect_tzst_included": False,
            "note": (
                "TLS authenticated the upstream download; the upstream pinned source does not publish "
                "an independent SHA-256. Local hashes provide corruption detection for later reuse, "
                "not independent publisher authentication."
                if integrity_mode.startswith("https-tls-only")
                else "Caller supplied trusted SHA-256 values."
            ),
        }
        (staging / "engine-imagefs-provenance.json").write_text(
            json.dumps(provenance, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        if destination.exists() or destination.is_symlink():
            raise BootstrapError(f"Destination appeared during installation: {destination}")
        os.replace(staging, destination)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    print(f"[OK] Bionic ImageFS installed atomically: {destination}")
    print("[OK] Base structure validated.")
    if extras_archive is not None:
        print("[OK] extras.tzst contents validated and executable modes restored.")
    print("[NOTE] redirect.tzst is not included; it is a separately licensed proprietary shim.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--download-upstream", action="store_true", help="download the pinned upstream base and extras over HTTPS")
    source.add_argument("--archive", type=Path, help="local imagefs_bionic.txz archive")
    parser.add_argument("--sha256", help="trusted SHA-256 for the local base archive")
    parser.add_argument("--extras-archive", type=Path, help="optional local extras.tzst archive")
    parser.add_argument("--extras-sha256", help="trusted SHA-256 for local extras.tzst")
    parser.add_argument("--destination", required=True, type=Path, help="new ImageFS directory; must not exist")
    parser.add_argument("--cache-dir", type=Path, help="optional parent directory for temporary downloads")
    args = parser.parse_args()
    try:
        if args.download_upstream:
            if args.sha256 or args.extras_archive or args.extras_sha256:
                raise BootstrapError("Local archive checksum options cannot be combined with --download-upstream.")
            install_from_upstream(args.destination, args.cache_dir)
        else:
            if not args.sha256:
                raise BootstrapError("--sha256 is required with --archive.")
            install(args.archive, args.sha256, args.destination, args.extras_archive, args.extras_sha256)
    except (BootstrapError, OSError, ValueError) as exc:
        print(f"ENGINE IMAGEFS BOOTSTRAP ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
