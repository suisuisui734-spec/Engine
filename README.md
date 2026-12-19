# Engine — Independent Android PC Runtime

**Engine is its own runtime project.** Amphora Engine is only a conceptual reference for a compact, modular runtime; Engine does not copy Amphora's source, branding, package layout, or implementation.

This repository builds a **runtime-only ARM64/Bionic payload**, not an APK. The current milestone adds an Engine-owned host launcher and an ImageFS overlay generated from the pinned component package profiles.

## Runtime components

The MediaTek/Mali-G57 profile currently selects pinned upstream Bionic components:

- Box64 for x86_64 user-mode translation on ARM64.
- WOWBox64 for WoW64 support.
- Proton for the Windows compatibility layer.
- DXVK and VKD3D-Proton as optional graphics translation layers.

The launcher/store UI, online accounts, cloud saves, game files, game prefixes, and Android APK are excluded. No Adreno-only Turnip driver is selected.

## What the archive contains

The output is Engine-Runtime-Lite-arm64-bionic-mali-g57.tar.zst. Its internal layout includes:

- runtime/bin/engine — Engine's POSIX preflight and launch command.
- runtime/imagefs-overlay/ — files staged according to upstream WCP profile source/target mappings.
- runtime/imagefs-overlay-manifest.json — target paths and SHA-256 values for staged files.
- runtime/components/ — original component payloads and package profiles.
- runtime/runtime-manifest.json — exact upstream component IDs, source hashes, and profile metadata.
- runtime/licenses/gamenative/ — upstream GameNative license and third-party notices.

The build validates that Box64 is staged as an executable at usr/bin/box64. Conflicting component target paths are rejected instead of silently overwriting one another.

## What is still required on Android

This is not yet a self-booting game runtime. These pieces remain host requirements or follow-up implementation work:

1. A compatible Bionic ImageFS base. It is not bundled in this archive.
2. A functioning Android display server/bridge and input bridge.
3. An audio bridge such as a working PulseAudio endpoint.
4. Host Vulkan validation before enabling DXVK or VKD3D-Proton.
5. End-to-end testing on real ARM64/Mali hardware.

The Engine launcher intentionally refuses to run when ImageFS, Box64, Wine/Proton, the game executable, or a display endpoint is missing. A successful preflight checks paths and configuration only; it is not proof that a particular game is compatible.

## Mali policy

Keep the Android vendor/system graphics stack. Do not use Turnip on Mali. DXVK and VKD3D-Proton are optional and must only be enabled after the host Vulkan bridge is verified. Otherwise, use a WineD3D/OpenGL path when supported by the selected Wine build. This repository does not claim measured FPS or confirmed game compatibility on Mali-G57.

## Build

GitHub Actions builds on push to main and on manual dispatch. It runs launcher and builder tests, downloads the pinned upstream manifest and component packages, validates package paths and archive members, stages the ImageFS overlay, and creates a Zstandard archive plus SHA-256 checksum.

Local requirements: Python 3.12+, GNU tar, xz, zstd, POSIX shell.

```sh
python3 -m unittest discover -s tests -p 'test_*.py'
sh tests/test_engine_runtime.sh
python3 scripts/build_runtime.py --profile profiles/mediatek-mali-g57.json --output-dir dist
```

Build outputs are written to dist/. Binary third-party components are downloaded at build time; they are not committed to this repository.

## Launcher interface

After preparing a compatible ImageFS, copy the contents of runtime/imagefs-overlay/ into its root. First validate the separately prepared ImageFS and install only the files listed in the overlay manifest:

```sh
runtime/bin/engine-imagefs doctor --imagefs /path/to/imagefs
runtime/bin/engine-imagefs install-overlay \
  --imagefs /path/to/imagefs \
  --overlay runtime/imagefs-overlay

runtime/bin/engine doctor \
  --imagefs /path/to/imagefs \
  --box64 /path/to/imagefs/usr/bin/box64 \
  --wine /path/to/proton/bin/wine \
  --game /path/to/game.exe \
  --display :0
```

The Wine/Proton executable path must point to the selected component's actual executable under its unpacked package directory and match the `binPath` metadata. The ImageFS overlay installer does not pretend the Proton package itself is a complete ImageFS. A working display endpoint must already be provided by the Android host. The PulseAudio endpoint can be passed with --pulse; without an audio bridge, the game may run without sound. Use launch instead of doctor only after all host bridges are working.

## Sources and licensing

Component versions and package URLs are resolved against the pinned GameNative manifest revision in profiles/mediatek-mali-g57.json. Each package's source SHA-256 is included in runtime-manifest.json. The corresponding upstream GameNative license and THIRD_PARTY_NOTICES are bundled in the runtime archive; individual component license/profile files are preserved as packaged.

GameNative source: https://github.com/utkarshdalal/GameNative  
Pinned manifest: https://github.com/utkarshdalal/GameNative/blob/2ff40e1829e9002b90af8fc2a211ec580a62446d/manifest.json

The Engine build scripts are MIT-licensed. That license does not relicense GameNative or any downloaded third-party binary.
