# Engine — Independent Android PC Runtime

**Engine is its own runtime project.** Amphora Engine is only a conceptual reference for a compact, modular runtime; Engine does not copy Amphora's source, branding, package layout, or implementation.

This repository builds a **runtime-only ARM64/Bionic payload**, not an APK.

## Runtime components

The MediaTek/Mali-G57 profile currently selects pinned upstream Bionic components:
- Box64 for x86_64 user-mode translation on ARM64.
- WOWBox64 for WoW64 support.
- Proton for the Windows compatibility layer.
- DXVK and VKD3D-Proton as optional graphics translation layers.

The launcher/store UI, online accounts, cloud saves, game files, game-specific prefixes, and Android APK are excluded. A default Proton prefix template is included. No Adreno-only Turnip driver is selected.

## Runtime archive contents

The output is `Engine-Runtime-Lite-arm64-bionic-mali-g57.tar.zst`, containing:
- `runtime/bin/engine` — POSIX preflight and launch command.
- `runtime/bin/engine-imagefs` — verified ImageFS overlay and Proton prefix installer.
- `runtime/bin/engine-imagefs-bootstrap` — desktop/developer Bionic ImageFS downloader and safe extractor; requires Python 3.12+ and `zstd`.
- `runtime/imagefs-overlay/` and its SHA-256 manifest.
- `runtime/components/` — extracted component payloads and package profiles.
- `runtime/proton-prefix-template/.wine/` — expanded default prefix template and integrity list.
- `runtime/runtime-manifest.json` — upstream component IDs, source hashes, and profile metadata.
- `runtime/licenses/gamenative/` — upstream GameNative license and third-party notices.

The build validates Box64 as ELF64 AArch64 and the selected Proton Wine launcher as ELF64 x86_64. Conflicting component target paths are rejected. The original compressed Proton prefixPack archive is removed after extraction.

The Android host integration contract is in `docs/ANDROID_HOST_CONTRACT.md`; the Android-native ImageFS provisioner contract is in `docs/ANDROID_IMAGEFS_PROVISIONER.md`; a machine-readable summary is in `docs/android-host-contract.json`. These define the future APK handoff without claiming the Android host bridges already exist.

## Android readiness: not complete

This is not yet a self-booting game runtime. Required work remains:
1. **Android-native ImageFS provisioner:** the APK must download and safely extract the Bionic base and extras using an in-process/NDK archive implementation. Do not assume Python 3.12, Termux, or external `tar`, `xz`, or `zstd` executables exist on Android. The native Android implementation is specified but is **not yet implemented**.
2. Android display server and input bridge.
3. Audio bridge with a verified PulseAudio endpoint.
4. Real Vulkan/OpenGL probing before enabling DXVK or VKD3D-Proton.
5. End-to-end validation on real ARM64/Mali hardware.

The desktop bootstrapper can provision ImageFS on a compatible development host:

```sh
python3 runtime/bin/engine-imagefs-bootstrap \
  --download-upstream \
  --destination /path/to/new-imagefs
```

It downloads `imagefs_bionic.txz` and `extras.tzst` over allow-listed HTTPS, extracts to staging, validates the Bionic directory skeleton, and activates by atomic rename. It requires Python 3.12+, `zstd`, and network access. Progress is byte-based when Content-Length is available. The destination must not already exist.

**Integrity caveat:** upstream does not publish independent SHA-256 digests for either archive. The desktop bootstrapper relies on HTTPS/TLS to the allow-listed hosts and records locally computed hashes. Those hashes detect later corruption but are not independent publisher authentication. Offline mode requires caller-supplied trusted digests. The proprietary `redirect.tzst` is excluded.

## Mali policy

Use the Android vendor/system graphics stack. Do not force Turnip on Mali. Enable DXVK/VKD3D-Proton only after the actual host Vulkan path passes a probe; otherwise select WineD3D/OpenGL only when supported by the selected Wine build. No FPS or game compatibility is claimed.

## Build

GitHub Actions builds on push to `main` and on manual dispatch. It runs launcher/builder tests, downloads pinned upstream components, validates package paths and archive members, stages the ImageFS overlay, and creates a Zstandard archive plus SHA-256 checksum.

Local requirements: Python 3.12+, GNU tar, xz, zstd, POSIX shell.

```sh
python3 -m unittest discover -s tests -p 'test_*.py'
sh tests/test_engine_runtime.sh
python3 scripts/build_runtime.py --profile profiles/mediatek-mali-g57.json --output-dir dist
```

## Launcher interface

After preparing a compatible ImageFS, validate it and install the files listed in the overlay manifest:

```sh
runtime/bin/engine-imagefs doctor --imagefs /path/to/imagefs
runtime/bin/engine-imagefs install-overlay \
  --imagefs /path/to/imagefs \
  --overlay runtime/imagefs-overlay
runtime/bin/engine-imagefs install-prefix \
  --imagefs /path/to/imagefs \
  --template runtime/proton-prefix-template \
  --proton-component runtime/components/proton/proton-11.0-3-x86_64-3

runtime/bin/engine doctor \
  --imagefs /path/to/imagefs \
  --box64 /path/to/imagefs/usr/bin/box64 \
  --proton-component runtime/components/proton/proton-11.0-3-x86_64-3 \
  --game /path/to/game.exe \
  --display :0
```

The prefix installer verifies every regular prefix file against its SHA-256 list and refuses to overwrite an existing prefix. A working display endpoint must already be provided by the Android host. Audio is optional in the current CLI; without a bridge, the game may run without sound. Use `launch` only after all required host bridges are working.

## Sources and licensing

Component versions and package URLs are resolved against the pinned GameNative manifest revision in `profiles/mediatek-mali-g57.json`. The corresponding upstream license and third-party notices are bundled in the runtime archive. Individual component license/profile files are preserved as packaged.

GameNative source: https://github.com/utkarshdalal/GameNative  
Pinned manifest: https://github.com/utkarshdalal/GameNative/blob/2ff40e1829e9002b90af8fc2a211ec580a62446d/manifest.json

The Engine build scripts are MIT-licensed. That license does not relicense GameNative or any downloaded third-party binary.
