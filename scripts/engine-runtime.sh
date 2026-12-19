#!/system/bin/sh
# Engine - standalone runtime launcher for an already prepared Android/Bionic host.
set -eu
VERSION="0.4.0"
SELF_DIR=$(CDPATH= cd -P "$(dirname "$0")" && pwd)
ENGINE_ROOT=$(CDPATH= cd -P "$SELF_DIR/.." && pwd)
usage() {
  cat <<'EOF'
Engine Runtime
Usage:
  engine doctor --imagefs DIR --box64 FILE (--wine FILE | --proton-component DIR) --game FILE [options]
  engine launch --imagefs DIR --box64 FILE (--wine FILE | --proton-component DIR) --game FILE [options]
Required:
  --imagefs DIR    Prepared Bionic ImageFS root
  --box64 FILE     ARM64 Box64 executable
  --wine FILE      x86_64 Wine/Proton guest launcher (alternative to --proton-component)
  --proton-component DIR  Extracted Proton package directory (uses bin/wine and lib/)
  --game FILE      Windows executable (.exe)
Options:
  --prefix DIR     Wine prefix (default: IMAGEFS/home/xuser/.wine)
  --wine-lib DIR   Additional Proton library directory
  --box64-lib DIR  Additional x86_64 guest-library directory (repeatable)
  --display VALUE X11 display (defaults to DISPLAY from environment)
  --pulse VALUE    PulseAudio server (optional; audio host must already exist)
  --              Pass remaining arguments to the Windows executable
The host must provide a working display server and a prepared ImageFS.
This command does not create Android graphics/audio bridges or download ImageFS.
EOF
}
fail() { printf 'ENGINE ERROR: %s\n' "$*" >&2; exit 1; }
pass() { printf '[OK] %s\n' "$*"; }
warn() { printf '[WARN] %s\n' "$*" >&2; }
[ "$#" -gt 0 ] || { usage; exit 2; }
ACTION=$1
shift
case "$ACTION" in
  --help|-h|help) usage; exit 0 ;;
  --version) printf 'Engine Runtime %s\n' "$VERSION"; exit 0 ;;
  doctor|launch) ;;
  *) fail "unknown command: $ACTION" ;;
esac
IMAGEFS=${ENGINE_IMAGEFS:-}
BOX64=${ENGINE_BOX64:-}
WINE=${ENGINE_WINE:-}
PROTON_COMPONENT=${ENGINE_PROTON_COMPONENT:-}
GAME=${ENGINE_GAME:-}
PREFIX=${WINEPREFIX:-}
WINE_LIB=${ENGINE_WINE_LIB:-}
BOX64_LIB_PATH=${ENGINE_BOX64_LD_LIBRARY_PATH:-}
DISPLAY_VALUE=${DISPLAY:-}
PULSE_VALUE=${PULSE_SERVER:-}
while [ "$#" -gt 0 ]; do
  case "$1" in
    --imagefs) [ "$#" -ge 2 ] || fail "--imagefs requires a path"; IMAGEFS=$2; shift 2 ;;
    --box64) [ "$#" -ge 2 ] || fail "--box64 requires a path"; BOX64=$2; shift 2 ;;
    --wine) [ "$#" -ge 2 ] || fail "--wine requires a path"; WINE=$2; shift 2 ;;
    --proton-component) [ "$#" -ge 2 ] || fail "--proton-component requires a directory"; PROTON_COMPONENT=$2; shift 2 ;;
    --game) [ "$#" -ge 2 ] || fail "--game requires a path"; GAME=$2; shift 2 ;;
    --prefix) [ "$#" -ge 2 ] || fail "--prefix requires a path"; PREFIX=$2; shift 2 ;;
    --wine-lib) [ "$#" -ge 2 ] || fail "--wine-lib requires a path"; WINE_LIB=$2; shift 2 ;;
    --box64-lib) [ "$#" -ge 2 ] || fail "--box64-lib requires a path"; [ -d "$2" ] || fail "Box64 guest library directory does not exist: $2"; BOX64_LIB_PATH="${BOX64_LIB_PATH:+$BOX64_LIB_PATH:}$2"; shift 2 ;;
    --display) [ "$#" -ge 2 ] || fail "--display requires a value"; DISPLAY_VALUE=$2; shift 2 ;;
    --pulse) [ "$#" -ge 2 ] || fail "--pulse requires a value"; PULSE_VALUE=$2; shift 2 ;;
    --) shift; break ;;
    *) fail "unknown option: $1" ;;
  esac
done
[ -n "$IMAGEFS" ] || fail "ImageFS path is required (--imagefs)."
abspath() {
  case "$1" in
    /*) printf '%s\n' "$1" ;;
    *) printf '%s/%s\n' "$PWD" "$1" ;;
  esac
}
IMAGEFS=$(abspath "$IMAGEFS")
[ -d "$IMAGEFS" ] && [ ! -L "$IMAGEFS" ] || fail "ImageFS directory is missing or is a symlink: $IMAGEFS"
[ -d "$IMAGEFS/usr" ] && [ ! -L "$IMAGEFS/usr" ] || fail "ImageFS is incomplete or unsafe: usr/ must be a real directory."
[ -d "$IMAGEFS/usr/lib" ] && [ ! -L "$IMAGEFS/usr/lib" ] || fail "ImageFS is incomplete or unsafe: usr/lib/ must be a real directory."
[ -d "$IMAGEFS/usr/bin" ] && [ ! -L "$IMAGEFS/usr/bin" ] || fail "ImageFS is incomplete or unsafe: usr/bin/ must be a real directory."
# These paths are created or used later. Reject redirection through symlinks
# before mkdir/export can write outside the selected ImageFS tree.
[ ! -L "$IMAGEFS/home" ] || fail "ImageFS is unsafe: home/ must not be a symlink."
[ ! -L "$IMAGEFS/home/xuser" ] || fail "ImageFS is unsafe: home/xuser/ must not be a symlink."
[ ! -L "$IMAGEFS/usr/tmp" ] || fail "ImageFS is unsafe: usr/tmp/ must not be a symlink."
[ ! -e "$IMAGEFS/home" ] || [ -d "$IMAGEFS/home" ] || fail "ImageFS home/ exists but is not a directory."
[ ! -e "$IMAGEFS/home/xuser" ] || [ -d "$IMAGEFS/home/xuser" ] || fail "ImageFS home/xuser/ exists but is not a directory."
[ ! -e "$IMAGEFS/usr/tmp" ] || [ -d "$IMAGEFS/usr/tmp" ] || fail "ImageFS usr/tmp/ exists but is not a directory."
pass "ImageFS directory structure"
[ -n "$BOX64" ] || fail "Box64 path is required (--box64)."
BOX64=$(abspath "$BOX64")
[ -x "$BOX64" ] || fail "Box64 is missing or not executable: $BOX64"
pass "Box64 executable"
[ -n "$WINE" ] || [ -n "$PROTON_COMPONENT" ] || fail "Provide --wine or --proton-component."
if [ -n "$WINE" ] && [ -n "$PROTON_COMPONENT" ]; then fail "Use only one of --wine or --proton-component."; fi
if [ -n "$PROTON_COMPONENT" ]; then
  PROTON_COMPONENT=$(abspath "$PROTON_COMPONENT")
  [ -d "$PROTON_COMPONENT/bin" ] || fail "Proton component is missing bin/."
  [ -d "$PROTON_COMPONENT/lib" ] || fail "Proton component is missing lib/."
  [ -x "$PROTON_COMPONENT/bin/wineboot" ] || fail "Proton component is missing executable bin/wineboot."
  PROTON_VERSION=${PROTON_COMPONENT##*/}
  case "$PROTON_VERSION" in proton-*) ;; *) fail "Proton component directory must be named proton-<version>." ;; esac
  PROTON_LINK="$IMAGEFS/opt/$PROTON_VERSION"
  [ -L "$PROTON_LINK" ] || fail "Proton component is not linked into ImageFS. Run engine-imagefs install-prefix with --proton-component."
  [ "$(readlink "$PROTON_LINK")" = "$PROTON_COMPONENT" ] || fail "ImageFS Proton link points to a different component: $PROTON_LINK"
  WINE="$PROTON_COMPONENT/bin/wine"
  [ -n "$WINE_LIB" ] || WINE_LIB="$PROTON_COMPONENT/lib"
fi
WINE=$(abspath "$WINE")
[ -x "$WINE" ] || fail "Wine/Proton launcher is missing or not executable: $WINE"
pass "Wine/Proton launcher"
[ -n "$GAME" ] || fail "Windows executable path is required (--game)."
GAME=$(abspath "$GAME")
[ -f "$GAME" ] || fail "Game executable does not exist: $GAME"
[ -r "$GAME" ] || fail "Game executable is not readable: $GAME"
case "$GAME" in
  *.[eE][xX][eE]) ;;
  *) warn "Game path does not end in .exe; continuing because some launch targets use wrappers." ;;
esac
pass "Game executable"
GAME_DIR=$(CDPATH= cd -P "$(dirname "$GAME")" && pwd)
GAME_NAME=$(basename "$GAME")
HOST_ARCH=$(uname -m 2>/dev/null || printf unknown)
case "$HOST_ARCH" in
  aarch64|arm64) pass "ARM64 host ($HOST_ARCH)" ;;
  *) fail "This runtime profile requires an ARM64 Android host; detected $HOST_ARCH." ;;
esac
[ -n "$DISPLAY_VALUE" ] || fail "No display server is configured. Start the Android display bridge and set DISPLAY."
pass "Display endpoint configured ($DISPLAY_VALUE)"
if [ -z "$PULSE_VALUE" ]; then
  warn "No PulseAudio endpoint configured; game audio will not be available unless the host supplies another audio bridge."
fi
[ -n "$PREFIX" ] || PREFIX="$IMAGEFS/home/xuser/.wine"
PREFIX=$(abspath "$PREFIX")
[ -f "$PREFIX/system.reg" ] || fail "Wine prefix is not initialized. Run engine-imagefs install-prefix with the bundled Proton template first."
WINE_BIN_DIR=$(CDPATH= cd -P "$(dirname "$WINE")" && pwd)
WINE_ROOT=$(CDPATH= cd -P "$WINE_BIN_DIR/.." && pwd)
if [ -z "$WINE_LIB" ] && [ -d "$WINE_ROOT/lib" ]; then
  WINE_LIB="$WINE_ROOT/lib"
fi
if [ -n "$WINE_LIB" ]; then WINE_LIB=$(abspath "$WINE_LIB"); fi

# Box64's library path is exclusively for x86_64 guest ELF libraries. Keep
# Android/Bionic ARM64 libraries in LD_LIBRARY_PATH, never in this variable.
append_box64_library_path() {
  candidate=$1
  [ -d "$candidate" ] || return 0
  candidate=$(CDPATH= cd -P "$candidate" && pwd)
  case ":$BOX64_LIB_PATH:" in
    *":$candidate:"*) ;;
    *) BOX64_LIB_PATH="${BOX64_LIB_PATH:+$BOX64_LIB_PATH:}$candidate" ;;
  esac
}
append_box64_library_path "$IMAGEFS/usr/lib/x86_64-linux-gnu"
append_box64_library_path "$IMAGEFS/lib/x86_64-linux-gnu"
if [ -n "$WINE_LIB" ]; then
  [ -d "$WINE_LIB" ] || fail "Wine library directory does not exist: $WINE_LIB"
  append_box64_library_path "$WINE_LIB/wine/x86_64-unix"
fi

# A missing or symlinked prefix must never be silently created/followed.
[ -d "$PREFIX" ] && [ ! -L "$PREFIX" ] || fail "Wine prefix directory is missing or unsafe. Install the bundled prefix template first."
[ -f "$PREFIX/system.reg" ] && [ ! -L "$PREFIX/system.reg" ] || fail "Wine prefix system.reg is missing or unsafe."
mkdir -p "$IMAGEFS/home/xuser" "$IMAGEFS/usr/tmp"
export HOME="$IMAGEFS/home/xuser"
export USER=xuser
export TMPDIR="$IMAGEFS/usr/tmp"
export WINEPREFIX="$PREFIX"
export PREFIX="$IMAGEFS/usr"
export DISPLAY="$DISPLAY_VALUE"
export PATH="$WINE_BIN_DIR:$IMAGEFS/usr/bin:/system/bin"
export FONTCONFIG_PATH="$IMAGEFS/usr/etc/fonts"
export XDG_DATA_DIRS="$IMAGEFS/usr/share"
export XDG_CONFIG_DIRS="$IMAGEFS/usr/etc/xdg"
export VK_LAYER_PATH="$IMAGEFS/usr/share/vulkan/implicit_layer.d:$IMAGEFS/usr/share/vulkan/explicit_layer.d"
export GST_PLUGIN_PATH="$IMAGEFS/usr/lib/gstreamer-1.0"
export WINE_DISABLE_FULLSCREEN_HACK=1
export WINE_X11FORCEGLX=1
export WINE_GST_NO_GL=1
export BOX64_DYNAREC=1
export BOX64_NOBANNER=1
# Mali/ARM64: do not force legacy low-address mmap32 behaviour.
export BOX64_MMAP32=0
export SDL_LINUX_JOYSTICK_CLASSIC=1
export WINE_NO_DUPLICATE_EXPLORER=1
if [ -n "$PULSE_VALUE" ]; then export PULSE_SERVER="$PULSE_VALUE"; fi
LIB_PATH="$IMAGEFS/usr/lib:/system/lib64"
if [ -n "$WINE_LIB" ]; then
  [ -d "$WINE_LIB" ] || fail "Wine library directory does not exist: $WINE_LIB"
fi
if [ -n "${LD_LIBRARY_PATH:-}" ]; then LIB_PATH="$LIB_PATH:$LD_LIBRARY_PATH"; fi
export LD_LIBRARY_PATH="$LIB_PATH"
if [ -n "$BOX64_LIB_PATH" ]; then
  export BOX64_LD_LIBRARY_PATH="$BOX64_LIB_PATH"
else
  unset BOX64_LD_LIBRARY_PATH
fi
pass "Runtime environment prepared"
if [ "$ACTION" = doctor ]; then
  printf 'Engine preflight completed. This verifies paths and host configuration only; it does not prove game compatibility.\n'
  exit 0
fi
printf '[RUN] %s via Box64 + Wine/Proton\n' "$GAME"
# Start from the game folder so relative asset/config paths resolve correctly.
cd "$GAME_DIR"
# The remaining positional parameters are passed without eval or re-parsing.
exec "$BOX64" "$WINE" "$GAME_NAME" "$@"
