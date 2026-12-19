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

The bundle build obtains pinned upstream component packages, validates their metadata and archive members, produces a resolved ImageFS overlay, and ships both a host launcher and a SHA-256-verified overlay installer. The installer does not manufacture or bundle the separate Bionic base ImageFS. Engine does not claim that an Android display/audio host is present.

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
3. ImageFS overlay installation — implemented: verified file manifest, SHA-256 checks, traversal rejection, symlink-safe destination checks, and repeatable installation into an existing compatible ImageFS.
4. Bionic base ImageFS — pending: a separately sourced, licensed, reproducible base image. The Engine bundle does not contain one.
5. Android host integration — pending: stable display/input/audio bridges and process lifecycle integration.
6. Device validation — pending: cold boot, Wine initialization, x86_64 process launch, graphics, audio, input, and sustained-load tests on target Mali hardware.

A successful archive build validates packaging only. It must not be described as a successful game run until the complete host integration passes on a real device.

## ImageFS overlay installation contract

The runtime bundle's `runtime/bin/engine-imagefs` command is responsible only for applying Engine's manifest-listed component overlay to a pre-existing Bionic ImageFS root. It validates each source hash, refuses unsafe relative paths and symlinked destination ancestors, preserves executable permissions, and can be run repeatedly. It does not download, create, or replace the Bionic base filesystem. Base ImageFS provenance and licensing must be resolved before Engine can be described as self-booting.
