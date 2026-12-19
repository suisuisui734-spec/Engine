# Android-native ImageFS Provisioner Contract

Status: implementation contract for the separate Android APK. This specification is not an implementation and does not claim that Android-native archive extraction is already shipped.

## Why this boundary exists

The runtime's `engine_imagefs_bootstrap.py` is a developer/desktop provisioning tool. It requires Python 3.12+ and the external `zstd` command, neither of which may be assumed to exist on Android. The APK must not attempt to execute this script as its installation path.

The Android host owns download, decompression, extraction, progress reporting, cancellation, and atomic activation. Keep this code in the future APK repository (or a dedicated Android installer library), not in the runtime payload.

## Required archive pipeline

The provisioner handles these two inputs:

- Bionic base: `https://downloads.gamenative.app/imagefs_bionic.txz`
- Companion extras: `https://downloads.gamenative.app/container_files/extras.tzst`

Only HTTPS is permitted. Validate the initial URL and every redirect against the existing allow-list in `engine_imagefs_bootstrap.py`. Reject redirects to any other host or scheme. Do not include the proprietary `redirect.tzst` payload.

The Android implementation must use an in-process archive/decompression library or NDK-built native library. It must not depend on a shell `tar`, `xz`, `zstd`, Python, Termux, or root access. The selected library and its license must be recorded in the APK's third-party notices.

## Safety requirements

1. Download into a unique temporary file in app-private storage. Never overwrite a caller-owned file.
2. Enforce the current limits: 8 GiB maximum per compressed archive, 24 GiB maximum expanded data, and 500,000 archive members. Reject empty archives and truncated downloads.
3. If the server supplies Content-Length, show byte-based percentage; otherwise show indeterminate progress plus transferred bytes.
4. Support cancellation. Cancellation or process death must leave no active/partially installed ImageFS directory.
5. Extract into a unique staging directory on the same filesystem as the final destination.
6. Reject absolute paths, traversal components, duplicate paths, device nodes, FIFOs, unsupported entry types, and links that escape the staging root. Validate hardlinks and symlinks before activation.
7. For the extras archive, allow an existing directory to be shared only when it is a real directory; reject replacement of any existing file or link.
8. Do not follow pre-existing symlinks in the destination tree. The final destination must not exist before activation.
9. Verify the base skeleton (`usr/`, `usr/bin/`, `usr/lib/`) and validate the optional helper payload before activation.
10. Write `engine-imagefs-provenance.json` with archive sizes, locally computed SHA-256 digests, final URLs, timestamp, and integrity mode.
11. Activate with an atomic same-filesystem rename only after all checks pass. On any error, remove staging and temporary downloads.
12. Never describe locally computed hashes as publisher authentication.

## Integrity statement

The upstream endpoints currently do not publish independent SHA-256 digests for these two archives. The Android provisioner therefore has the same trust model as the desktop bootstrapper: HTTPS/TLS to the allow-listed upstream endpoint, plus locally computed hashes for later corruption detection. It must display this limitation in diagnostics and preserve it in provenance metadata. A future independently published signed checksum/manifest may strengthen this model, but must not be fabricated.

## Host-facing API

Expose a small asynchronous operation from the APK installer layer:

- `provisionImageFs(destination, onProgress, cancellation)`
- Progress fields: `phase`, `bytesReceived`, `totalBytes?`, `percent?`, `entriesExtracted`, `bytesExpanded`.
- Phases: `download-base`, `download-extras`, `extract-base`, `extract-extras`, `validate`, `activate`, `complete`.
- Completion returns the canonical ImageFS path and parsed provenance metadata.
- Failure returns a typed error; it must never return success merely because downloads completed.

After provisioning, the host must run `engine-imagefs doctor --imagefs DESTINATION`, install the verified runtime overlay, install the prefix template, and then run `engine doctor`. ImageFS provisioning alone does not make a game launch-ready.

## Acceptance tests

- Both archive formats decompress on arm64-v8a Android without invoking external executables.
- Hostile path, duplicate-entry, escaping-link, special-file, oversized archive, truncated download, and redirect-host tests fail closed.
- Cancellation during either download and either extraction phase leaves no active ImageFS.
- A second installation refuses to overwrite an existing ImageFS.
- A valid installation writes provenance and passes Engine's ImageFS doctor.
- Test on a real Android ARM64 device; desktop CI alone does not satisfy device acceptance.
