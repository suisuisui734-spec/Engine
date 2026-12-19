# Android Host Integration Contract

Status: interface specification for the separate Android APK repository. This document does not claim that the bridges or Android-native ImageFS provisioner are implemented in this runtime archive.

## Ownership boundary

The Engine repository owns the ARM64 runtime payload, desktop ImageFS provisioning helper, integrity checks, and the Box64 + Proton/Wine launch contract.

The future Android APK owns Android-specific responsibilities:
- app permissions, SAF/game-folder selection, storage lifecycle, and runtime installation;
- Android-native ImageFS download/decompression/extraction and install progress (see [Android ImageFS Provisioner Contract](ANDROID_IMAGEFS_PROVISIONER.md));
- display-server process lifecycle and the X11 endpoint passed as `DISPLAY`;
- touch controls, physical-controller discovery, key mapping, and input injection;
- audio-server lifecycle and the PulseAudio endpoint passed as `PULSE_SERVER`;
- Android orientation changes, foreground/background handling, and process termination;
- device capability probes and user-visible diagnostics.

The APK must consume Engine as a versioned runtime payload. It must not silently download or replace runtime components outside an explicit update flow.

## Runtime directory contract

The APK should keep mutable state outside the immutable extracted runtime bundle.

Suggested layout:

```text
app-private/
  engine/
    runtime/                 # extracted, versioned Engine payload
  imagefs/                   # mutable Bionic ImageFS root
  prefixes/
    default/                 # writable Wine prefix
  games/
    <game-id>/               # user-selected game files; never bundled
  logs/
    engine-session.log
```

The runtime bundle and its manifest are read-only after verification. ImageFS, prefixes, games, and logs are mutable data. Never place a writable prefix inside the immutable runtime archive directory.

## Launch contract

The APK must:
1. Verify the runtime archive against its published SHA-256 before extraction.
2. Extract into a new staging directory, reject path traversal and unsafe links, then atomically activate the versioned runtime.
3. Provision ImageFS with the Android-native provisioner contract. Do not require Python, Termux, or external `xz`/`zstd` commands on Android. Show byte-based progress when Content-Length exists and indeterminate progress otherwise.
4. Run `engine-imagefs doctor` and `engine doctor` before offering launch.
5. Start display and audio services before launching Engine, wait for readiness with bounded timeouts, and pass their actual endpoints. Never fabricate a successful readiness state.
6. Start Engine with argument arrays (not a shell-concatenated command), capture stdout/stderr, retain the process handle, and surface exit status and logs.
7. Stop child processes and host bridges on game exit, app shutdown, or explicit user cancellation.

The Engine CLI currently accepts:
- `--imagefs DIR`
- `--box64 FILE`
- exactly one of `--wine FILE` or `--proton-component DIR`
- `--game FILE`
- optional `--prefix DIR`, repeatable `--box64-lib DIR`, `--display VALUE`, and `--pulse VALUE`
- `--` followed by game arguments

The default prefix path is `IMAGEFS/home/xuser/.wine`. If the APK supplies `--prefix`, it must point to an initialized, app-writable prefix and must not be a symlink.

## Display and input bridge

A display bridge is mandatory for the current X11-oriented launcher. The APK must own its lifecycle and provide a real X11 display endpoint. A configured `DISPLAY` string alone is not proof that the server is ready; readiness must be checked by connecting to the server before launching Wine.

The display surface should support resize/orientation changes without restarting the game where the server permits it. Portrait is appropriate for the launcher UI; the APK may switch to landscape for gameplay and restore the prior orientation after exit.

Input is a separate bridge, not a feature supplied by Box64. The APK should translate touch overlay controls and Android game-controller events into standard Linux input events exposed to the guest session. It must provide configurable mapping and avoid hard-coding a single game layout into Engine.

## Audio bridge

Audio is optional in the current CLI but required for a complete game experience. The APK must start and verify a compatible audio server, then pass its actual PulseAudio endpoint using `--pulse` or `PULSE_SERVER`. If the bridge is unavailable, show a clear no-audio warning rather than claiming audio works.

## Graphics policy for Mali

- Use the Android vendor/system graphics implementation; do not bundle or force Turnip on Mali.
- Probe the actual Vulkan path before enabling DXVK or VKD3D-Proton.
- If Vulkan is unavailable or fails the probe, select a supported WineD3D/OpenGL path when the chosen Proton/Wine build supports it.
- Do not report a GPU path as supported based only on GPU model detection.
- Record renderer, driver, Vulkan probe result, and selected D3D translation layer in the session log.

## Session diagnostics

Every session log should include Engine bundle version and manifest digest; Android release, ABI, SoC/GPU identification when available; ImageFS and prefix locations (redact private user paths in exported logs); display/audio endpoint readiness; Box64 and Wine/Proton versions; graphics probe and selected renderer; launch arguments with sensitive paths redacted; process exit code and first actionable error.

Do not collect game files, account credentials, or unrelated personal storage.

## Acceptance gates

Android integration is not complete until these pass on a real ARM64 Mali device:
1. Clean install, interrupted-install recovery, and runtime checksum rejection.
2. ImageFS provisioning, prefix creation, and app restart persistence.
3. Display readiness, visible desktop/game surface, resize, and orientation restoration.
4. Touch input and physical controller input.
5. Audio playback and clean audio-server shutdown.
6. Wine initialization and x86_64 executable startup.
7. At least one real Windows game launch, with graphics, input, audio, and process cleanup verified.
8. Sustained-load thermal and stability checks.

A successful GitHub Actions archive build proves packaging and automated validation only. It does not satisfy any device acceptance gate above.
