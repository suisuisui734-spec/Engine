# Engine Runtime Architecture

## Project identity

Engine is an independent runtime project. Amphora Engine is only a conceptual reference for a compact, modular runtime design. Engine does not copy Amphora's source, branding, package layout, or implementation.

## Current execution model

    Android ARM64 host
      ├─ display bridge (host-provided; X11/Wayland endpoint)
      ├─ audio bridge (host-provided; optional PulseAudio endpoint)
      ├─ Android vendor graphics stack (Mali path; no Turnip)
      └─ Engine host launcher
           ├─ Bionic ImageFS (installed separately)
           ├─ Box64 (ARM64 -> x86_64 user-mode translation)
           ├─ Proton/Wine (Windows compatibility layer)
           ├─ WOW64 support component
           ├─ DXVK (optional; only after Vulkan probe)
           └─ VKD3D-Proton (optional; only after Vulkan probe)
                 └─ Windows game executable

The bundle build obtains pinned upstream component packages, validates their metadata, archive members, and ELF architectures (Box64 AArch64; Wine x86_64), produces a resolved ImageFS overlay, and ships a host launcher and SHA-256-verified overlay/prefix installers. The installer does not manufacture or bundle the separate Bionic base ImageFS. Engine does not claim that an Android display/audio host is present.

## Runtime boundary

The Bionic ImageFS base is not currently bundled. It is a separate host dependency and must be prepared for Android ARM64 before launch. The Engine launch command requires explicit paths for ImageFS, Box64, Wine/Proton, and the game executable. It refuses to launch when these required paths or the display endpoint are absent.

Mali handling is conservative:
- use the Android vendor/system driver path;
- never select Turnip for Mali;
- use DXVK/VKD3D only when the host has a working Vulkan bridge;
- otherwise use a WineD3D/OpenGL path where the selected Wine build supports it.

Audio and display are host integrations, not features provided by Box64 or Proton. Missing bridges are reported instead of being silently treated as available.

## Milestones

1. Component payload and integrity checks — implemented in the current build workflow.
2. Engine host preflight and launch contract — added as the runtime/bin/engine command.
3. ImageFS overlay and Proton prefix installation — implemented: overlay file hashes, path and symlink checks, verified prefix file hashes, and non-overwriting prefix activation.
4. Bionic base ImageFS — pending: a separately sourced, licensed, reproducible base image. The Engine bundle does not contain one.
5. Android host integration — pending: stable display/input/audio bridges and process lifecycle integration.
6. Device validation — pending: cold boot, Wine initialization, x86_64 process launch, graphics, audio, input, and sustained-load tests on target Mali hardware.

A successful archive build validates packaging only. It must not be described as a successful game run until the complete host integration passes on a real device.

## ImageFS overlay and Proton prefix installation contract

The runtime bundle's `runtime/bin/engine-imagefs` command is responsible only for applying Engine's manifest-listed component overlay to a pre-existing Bionic ImageFS root. It validates each source hash, refuses unsafe relative paths and symlinked destination ancestors, preserves executable permissions, and can be run repeatedly. It does not download, create, or replace the Bionic base filesystem. Base ImageFS provenance and licensing must be resolved before Engine can be described as self-booting.

The Proton prefix pack is expanded by the reproducible build, recorded in a JSON
provenance manifest, and emitted with a sha256sum-compatible file list inside
the template directory. The compressed prefixPack archive is removed from the
extracted Proton component tree to avoid duplicate storage; the original WCP
and prefix archive SHA-256 values remain recorded. Android installation checks
every template file hash and the exact two upstream DOS-device symlinks before
activating the default prefix.


## Binary architecture contract

The reproducible build inspects ELF64 headers before producing the runtime archive. Box64 must be little-endian AArch64 (ELF e_machine 183). The selected Proton Wine launcher must be little-endian x86_64 (e_machine 62), and its resolved symlink target must remain inside the Proton component directory. A package with the wrong ELF class, endianness, architecture, or an escaping Wine symlink is rejected before archive creation.


## Host and guest library search paths

The launcher keeps native Android/Bionic ARM64 locations in `LD_LIBRARY_PATH`. Proton's `lib` root is not appended to this native loader path because its Unix libraries are x86_64. It builds `BOX64_LD_LIBRARY_PATH` separately from x86_64 guest-library locations found in ImageFS multiarch directories and Proton's `lib/wine/x86_64-unix` folder. Extra guest paths can be supplied with repeatable `--box64-lib` arguments or the `ENGINE_BOX64_LD_LIBRARY_PATH` environment variable. ARM64 system paths such as `/system/lib64` are never appended to Box64's x86_64 library path.


## Bionic ImageFS source audit

The pinned GameNative revision (2ff40e1829e9002b90af8fc2a211ec580a62446d) downloads the Bionic base as `imagefs_bionic.txz` from `https://downloads.gamenative.app/imagefs_bionic.txz`, with fallback `https://pub-9fcd5294bd0d4b85a9d73615bf98f3b5.r2.dev/imagefs_bionic.txz`. This behavior is in `app/src/main/java/app/gamenative/service/SteamService.kt` (`downloadImageFs` and `fetchFileWithFallback`). The pinned source does not publish a SHA-256 for that archive.

Upstream `ImageFsInstaller.installGuestLibs` also deploys `redirect.tzst` from `app/src/main/assets/redirect.tzst` and `extras.tzst` from the container-files service (or a legacy asset). These are separate from the base root archive and are required by the upstream Bionic guest-library setup. The source does not publish content hashes for the Bionic base or `extras.tzst` in the pinned manifest. Engine records their source URLs in `runtime-manifest.json` for future APK/bootstrap integration, but does not silently download, redistribute, or mark these files verified. A reliable bootstrap still needs authenticated digests/provenance and a safe Android-side archive extraction path.


## Proton component activation

The pinned upstream Bionic layout exposes the selected Proton package under `/opt/<proton-version>`. `engine-imagefs install-prefix` can create this symlink together with the default prefix using `--proton-component`. Re-running against the same target is idempotent; a link or file that points elsewhere is never replaced. The launcher verifies the link before starting the Proton component.


The Proton ImageFS installer validates the template checksum and stages the prefix before creating the optional `/opt/<version>` component link. If activation fails, a link created by that invocation is rolled back. The staging directory uses a per-process suffix to avoid collisions.


## Verified base ImageFS bootstrap contract

`scripts/engine_imagefs_bootstrap.py` installs a locally supplied Bionic base archive only when the caller provides its expected SHA-256. The pinned upstream source does not publish a digest, so the script intentionally does not fetch the base archive or manufacture a checksum. It verifies the archive before extraction, rejects traversal and special entries, applies Python's safe data extraction filter, checks the required root directories, and atomically activates a new destination without overwriting an existing ImageFS. The companion `extras.tzst` and `redirect.tzst` payloads are not installed by this step.
