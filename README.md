# Engine — Independent Android PC Runtime

**Engine is its own runtime project.** Amphora Engine is only a conceptual reference for a compact, modular runtime; Engine does not copy Amphora's source, branding, package layout, or implementation.

This repository builds a **runtime-only ARM64/Bionic payload**, not an APK. The current milestone adds an Engine-owned host launcher and an ImageFS overlay generated from the pinned component package profiles.

## Runtime components

The MediaTek/Mali-G57 profile currently selects pinned upstream Bionic components:

- Box64 for x86_64 user-mode translation on ARM64.
- WOWBox64 for WoW64 support.
- Proton for the Windows compatibility layer.
- DXVK and VKD3D-Proton as optional graphics translation layers.

The launcher/store UI, online accounts, cloud saves, game files, game-specific prefixes, and Android APK are excluded. A default Proton prefix template is included. No Adreno-only Turnip driver is selected.

## What the archive contains

The output is Engine-Runtime-Lite-arm64-bionic-mali-g57.tar.zst. Its internal layout includes:

- runtime/bin/engine — Engine's POSIX preflight and launch command.
- runtime/bin/engine-imagefs — verified ImageFS overlay and Proton prefix installer.
- runtime/bin/engine-imagefs-bootstrap — Bionic ImageFS base/extras downloader and safe extractor; requires Python 3.12+ and `zstd` on the provisioning host.
- runtime/imagefs-overlay/ — files staged according to upstream WCP profile source/target mappings.
- runtime/imagefs-overlay-manifest.json — target paths and SHA-256 values for staged files.
- runtime/components/ — extracted component payloads and package profiles. The original Proton prefixPack archive is removed after extraction.
- runtime/proton-prefix-template/.wine/ — expanded default prefix template.
- runtime/proton-prefix-template/proton-prefix-template.sha256 — integrity list for all regular prefix files.
- runtime/proton-prefix-template-manifest.json — prefix provenance and approved symlink metadata.
- runtime/runtime-manifest.json — exact upstream component IDs, source hashes, and profile metadata.
- runtime/licenses/gamenative/ — upstream GameNative license and third-party notices.

The build validates that Box64 is ELF64 AArch64 and the selected Proton Wine launcher is ELF64 x86_64. It also verifies the Wine symlink resolves inside its component package. `runtime-manifest.json` records the upstream Bionic ImageFS and companion-payload URLs as unverified external dependencies; they are not included. Conflicting component target paths are rejected instead of silently overwriting one another.

The machine-readable Android host integration contract is in `docs/android-host-contract.json`; the detailed lifecycle and acceptance requirements are in `docs/ANDROID_HOST_CONTRACT.md`. The contract keeps the future APK separate from this runtime repository and defines the handoff points without pretending the Android bridges already exist.

## What is still required on Android

This is not yet a self-booting game runtime. These pieces remain host requirements or follow-up implementation work:

1. A compatible Bionic ImageFS base plus its extras companion payload. Provision it on demand with `runtime/bin/engine-imagefs-bootstrap --download-upstream --destination IMAGEFS`; the large archive is not bundled. The upstream publishes no independent SHA-256 for the base or extras archive, so upstream mode relies on allow-listed HTTPS/TLS and records locally computed hashes plus that integrity caveat. `redirect.tzst` remains excluded because its notice identifies proprietary code.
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

After preparing a compatible ImageFS, validate it and install the files listed in the overlay manifest with the bundled installer:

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

The `--proton-component` option points to the extracted Proton component root; the installer creates the matching `/opt/proton-...` link used by the upstream Bionic layout, and the launcher verifies it before launch. Engine resolves its `bin/wine` and guest library paths. The prefix installer verifies every regular prefix file against `proton-prefix-template/proton-prefix-template.sha256` and refuses to overwrite an existing prefix. The original compressed prefixPack archive is removed after extraction, while the source package and prefix archive hashes remain recorded. A working display endpoint must already be provided by the Android host. The PulseAudio endpoint can be passed with --pulse; without an audio bridge, the game may run without sound. `--box64-lib` may be repeated to add x86_64 guest library directories; Android ARM64 directories are kept in `LD_LIBRARY_PATH` and Proton x86_64 libraries are kept out of the native loader path. Use launch instead of doctor only after all host bridges are working.

## Sources and licensing

Component versions and package URLs are resolved against the pinned GameNative manifest revision in profiles/mediatek-mali-g57.json. Each package's source SHA-256 is included in runtime-manifest.json. The corresponding upstream GameNative license and THIRD_PARTY_NOTICES are bundled in the runtime archive; individual component license/profile files are preserved as packaged.

GameNative source: https://github.com/utkarshdalal/GameNative  
Pinned manifest: https://github.com/utkarshdalal/GameNative/blob/2ff40e1829e9002b90af8fc2a211ec580a62446d/manifest.json

The Engine build scripts are MIT-licensed. That license does not relicense GameNative or any downloaded third-party binary.


## Bionic ImageFS provisioning

The bundled ImageFS bootstrap supports both local, caller-verified archives and a one-command upstream download:

```sh
python3 scripts/engine_imagefs_bootstrap.py \
  --download-upstream \
  --destination /path/to/new-imagefs
```

This bundled tool downloads the Bionic base archive from the pinned GameNative distribution endpoint and `extras.tzst` from its pinned container-files endpoint, then extracts both into a staging directory and atomically activates the result. Run it on-device only if Python 3.12+ and `zstd` are available; otherwise run it on a compatible provisioning host and transfer the resulting ImageFS. It requires Python 3.12+, the `zstd` command, and network access. Download progress is printed for both archives. The destination must not already exist.

**Integrity caveat:** the pinned upstream source does not publish independent SHA-256 values for either archive. In upstream-download mode, HTTPS/TLS authenticates the download endpoint and Engine records locally computed hashes in `engine-imagefs-provenance.json`; those local hashes detect later corruption but are not independent publisher signatures. For offline provisioning, pass local archives with explicit trusted digests:

```sh
python3 scripts/engine_imagefs_bootstrap.py \
  --archive /path/to/imagefs_bionic.txz \
  --sha256 <trusted-base-sha256> \
  --extras-archive /path/to/extras.tzst \
  --extras-sha256 <trusted-extras-sha256> \
  --destination /path/to/new-imagefs
```

The installer validates archive paths, duplicate entries, links, special files, member counts and unpacked-size limits; verifies local digests when supplied; extracts the Zstandard companion with the host `zstd` utility; checks the Bionic `usr/bin` and `usr/lib` skeleton; and restores executable modes for known helper files when present. Failed extraction removes staging data and does not activate a partial ImageFS.

`redirect.tzst` is intentionally not downloaded or bundled. The pinned GameNative notices identify its `libredirect.so` component as proprietary and all-rights-reserved. Engine must implement any required compatibility behavior independently or obtain separate redistribution permission. This milestone provisions the Bionic base and extras only; it does not yet provide an Android-native installer, display/input bridge, audio bridge, or a successful game-launch test.
