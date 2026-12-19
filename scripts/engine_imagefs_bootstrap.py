#!/usr/bin/env python3
"""Install a separately obtained Bionic ImageFS archive after explicit SHA-256 verification.

The upstream base archive currently has no published digest in the pinned source.
This tool therefore requires the caller to provide a digest from a trusted channel.
It never downloads an archive or silently trusts an unverified checksum.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

MAX_ARCHIVE_BYTES = 8 * 1024 * 1024 * 1024
MAX_UNPACKED_BYTES = 24 * 1024 * 1024 * 1024
MAX_MEMBERS = 500_000


class BootstrapError(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_archive(archive: tarfile.TarFile) -> list[tarfile.TarInfo]:
    members = archive.getmembers()
    if not members or len(members) > MAX_MEMBERS:
        raise BootstrapError("Archive is empty or contains too many entries.")
    total = 0
    seen_paths: set[str] = set()
    for member in members:
        path = PurePosixPath(member.name)
        normalized = str(path)
        if normalized in seen_paths:
            raise BootstrapError(f"Duplicate archive path: {member.name}")
        seen_paths.add(normalized)
        if path.is_absolute() or ".." in path.parts:
            raise BootstrapError(f"Unsafe archive path: {member.name}")
        if not path.parts and not member.isdir():
            raise BootstrapError(f"Empty archive path: {member.name}")
        if member.isdev() or member.isfifo():
            raise BootstrapError(f"Special files are not allowed: {member.name}")
        if not (member.isdir() or member.isfile() or member.issym() or member.islnk()):
            raise BootstrapError(f"Unsupported archive entry type: {member.name}")
        if member.isfile():
            total += member.size
            if member.size < 0 or total > MAX_UNPACKED_BYTES:
                raise BootstrapError("Archive exceeds the unpacked-size safety limit.")
    return members


def check_root(root: Path) -> None:
    for relative in ("usr", "usr/bin", "usr/lib"):
        target = root / relative
        if not target.is_dir() or target.is_symlink():
            raise BootstrapError(f"ImageFS is incomplete or unsafe: missing real directory {relative}/")


def install(archive_path: Path, expected_sha256: str, destination: Path) -> None:
    if len(expected_sha256) != 64 or any(c not in "0123456789abcdefABCDEF" for c in expected_sha256):
        raise BootstrapError("--sha256 must be exactly 64 hexadecimal characters.")
    if not archive_path.is_file() or archive_path.is_symlink():
        raise BootstrapError("Archive must be an existing regular file, not a symlink.")
    if archive_path.stat().st_size == 0 or archive_path.stat().st_size > MAX_ARCHIVE_BYTES:
        raise BootstrapError("Archive is empty or exceeds the 8 GiB download-size limit.")
    actual = sha256_file(archive_path)
    if actual.lower() != expected_sha256.lower():
        raise BootstrapError(f"SHA-256 mismatch: expected {expected_sha256.lower()}, got {actual}")

    destination = destination.absolute()
    parent = destination.parent
    parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() or destination.is_symlink():
        raise BootstrapError(f"Destination already exists; refusing to overwrite: {destination}")

    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.engine-stage-", dir=parent))
    try:
        try:
            with tarfile.open(archive_path, mode="r:*") as tar:
                validate_archive(tar)
                # Python's data filter rejects links and paths that escape the extraction root.
                tar.extractall(path=staging, filter="data")
        except (tarfile.TarError, OSError, ValueError) as exc:
            raise BootstrapError(f"Could not safely extract ImageFS archive: {exc}") from exc
        check_root(staging)
        if destination.exists() or destination.is_symlink():
            raise BootstrapError(f"Destination appeared during installation: {destination}")
        os.replace(staging, destination)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path, help="local imagefs_bionic.txz archive")
    parser.add_argument("--sha256", required=True, help="trusted SHA-256 digest for the archive")
    parser.add_argument("--destination", required=True, type=Path, help="new ImageFS directory; must not exist")
    args = parser.parse_args()
    try:
        install(args.archive, args.sha256, args.destination)
    except (BootstrapError, OSError) as exc:
        print(f"ENGINE IMAGEFS BOOTSTRAP ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"[OK] Bionic ImageFS installed: {args.destination.absolute()}")
    print("[OK] Archive digest verified and root skeleton validated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
