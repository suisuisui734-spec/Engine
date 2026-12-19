# Engine — GameNative Runtime Lite

**Status:** first runtime packaging foundation. This repository builds a runtime-only component bundle; it does not build an Android APK.

## Scope

The output is a single `Engine-Runtime-Lite-arm64-bionic-mali-g57.tar.zst` archive containing selected GameNative Bionic runtime components and their profiles:

- Box64 — x86_64 user-mode translation on ARM64.
- WOWBox64 — WoW64 support component.
- Proton — Windows compatibility layer.
- DXVK — optional Direct3D 9/10/11 to Vulkan translation.
- VKD3D-Proton — optional Direct3D 12 to Vulkan translation.

It deliberately excludes the GameNative launcher, store clients, cloud-save code, game files, game prefixes, Android APKs, and Adreno-only Turnip driver packages.

## Important runtime boundary

This is a **runtime component payload**, not a self-booting Android emulator. A compatible Android host is still responsible for process creation, PRoot/container setup, Android graphics/display/input/audio bridges, and a matching Bionic base image (ImageFS). The base image is kept separate so it can be versioned and installed independently rather than silently inflating this component pack.

The Mali-G57 profile selects the **system/vendor graphics driver path** and does not bundle Turnip. DXVK/VKD3D are included as optional components; they only work when the host exposes a Vulkan path compatible with the device. The profile must fall back to WineD3D/OpenGL when Vulkan is unavailable. This repository does not claim device-tested Mali-G57 game compatibility yet.

## Build

The GitHub Actions workflow builds on push to `main` and on manual dispatch. It fetches the pinned GameNative manifest and its selected Bionic component archives, validates their archive structure and profile files, then creates a reproducible Zstandard tarball and SHA-256 file.

Local requirements: Python 3.12+, GNU tar, xz, zstd, curl-compatible HTTPS/network access.

```bash
python3 scripts/build_runtime.py --profile profiles/mediatek-mali-g57.json --output-dir dist
```

Build output is written to `dist/`. No binary runtime components are committed to this repository; they are downloaded by the build from their upstream distribution URLs.

## Source and licensing

Runtime component versions and download URLs are resolved against the pinned GameNative `manifest.json`. See `profiles/mediatek-mali-g57.json` for the exact upstream revision and component IDs. Each downloaded archive's SHA-256 is recorded in the generated runtime manifest. Third-party component licenses and notices remain those of their upstream authors and must accompany any redistribution; see the upstream GameNative `THIRD_PARTY_NOTICES` and each package's `profile.json`.

GameNative: https://github.com/utkarshdalal/GameNative  
GameNative manifest: https://github.com/utkarshdalal/GameNative/blob/master/manifest.json  
GameNative license/notices: https://github.com/utkarshdalal/GameNative/blob/master/THIRD_PARTY_NOTICES

The build scripts in this repository are MIT-licensed. That license does not relicense the downloaded third-party components.
