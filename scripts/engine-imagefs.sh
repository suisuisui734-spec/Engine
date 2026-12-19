#!/system/bin/sh
# Engine ImageFS helper: validate a base root and install Engine's hashed overlay.
set -eu

VERSION="1.0.0"

usage() {
  cat <<'EOF'
Engine ImageFS
Usage:
  engine-imagefs doctor --imagefs DIR
  engine-imagefs install-overlay --imagefs DIR --overlay DIR

doctor validates the expected Bionic ImageFS directory skeleton.
install-overlay applies only files listed in imagefs-overlay.sha256.
A compatible Bionic base ImageFS must already exist.
EOF
}

fail() {
  printf 'ENGINE IMAGEFS ERROR: %s\n' "$*" >&2
  exit 1
}

pass() {
  printf '[OK] %s\n' "$*"
}

resolve_dir() {
  candidate=$1
  case "$candidate" in
    /*) ;;
    *) candidate="$PWD/$candidate" ;;
  esac
  [ -d "$candidate" ] || fail "Directory does not exist: $candidate"
  (CDPATH= cd -P "$candidate" && pwd)
}

check_imagefs() {
  root=$1
  [ -d "$root/usr" ] || fail "ImageFS is incomplete: missing usr/."
  [ -d "$root/usr/bin" ] || fail "ImageFS is incomplete: missing usr/bin/."
  [ -d "$root/usr/lib" ] || fail "ImageFS is incomplete: missing usr/lib/."
  pass "ImageFS directory structure"
}

[ "$#" -gt 0 ] || { usage; exit 2; }
ACTION=$1
shift
case "$ACTION" in
  --help|-h|help) usage; exit 0 ;;
  --version) printf 'Engine ImageFS %s\n' "$VERSION"; exit 0 ;;
  doctor|install-overlay) ;;
  *) fail "Unknown command: $ACTION" ;;
esac

IMAGEFS=""
OVERLAY=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --imagefs)
      [ "$#" -ge 2 ] || fail "--imagefs requires a directory"
      IMAGEFS=$2
      shift 2
      ;;
    --overlay)
      [ "$#" -ge 2 ] || fail "--overlay requires a directory"
      OVERLAY=$2
      shift 2
      ;;
    *)
      fail "Unknown option: $1"
      ;;
  esac
done

[ -n "$IMAGEFS" ] || fail "--imagefs is required."
IMAGEFS=$(resolve_dir "$IMAGEFS")
check_imagefs "$IMAGEFS"

if [ "$ACTION" = doctor ]; then
  HOST_ARCH=$(uname -m 2>/dev/null || printf unknown)
  case "$HOST_ARCH" in
    aarch64|arm64) pass "ARM64 host ($HOST_ARCH)" ;;
    *) fail "Expected an ARM64 Android host; detected $HOST_ARCH." ;;
  esac
  printf 'ImageFS doctor passed. This checks structure only, not Wine or game compatibility.\n'
  exit 0
fi

[ -n "$OVERLAY" ] || fail "--overlay is required."
OVERLAY=$(resolve_dir "$OVERLAY")
CHECKSUMS="$OVERLAY/../imagefs-overlay.sha256"
if [ ! -f "$CHECKSUMS" ]; then
  # Also accept a checksum file placed directly in the overlay directory.
  CHECKSUMS="$OVERLAY/imagefs-overlay.sha256"
fi
[ -f "$CHECKSUMS" ] || fail "Missing imagefs-overlay.sha256 beside the overlay directory."
command -v sha256sum >/dev/null 2>&1 || fail "sha256sum is required on this host."

installed=0
skipped=0
while IFS=' ' read -r expected relative extra || [ -n "${expected:-}${relative:-}${extra:-}" ]; do
  [ -n "${expected:-}" ] || fail "Malformed empty checksum entry."
  [ -n "${relative:-}" ] || fail "Checksum entry is missing a target path."
  [ -z "${extra:-}" ] || fail "Overlay paths containing whitespace are not supported: $relative"
  case "$expected" in
    *[!0-9a-f]*|'') fail "Invalid SHA-256 value for $relative." ;;
  esac
  [ "${#expected}" -eq 64 ] || fail "Invalid SHA-256 length for $relative."
  case "$relative" in
    /*|../*|*/../*|*/..|.|./*|*/./*|*//*|'')
      fail "Unsafe overlay target path: $relative"
      ;;
  esac

  source_file="$OVERLAY/$relative"
  [ -f "$source_file" ] || fail "Overlay file is missing: $relative"
  [ ! -L "$source_file" ] || fail "Overlay source must not be a symlink: $relative"
  source_hash=$(sha256sum "$source_file" | awk '{print $1}')
  [ "$source_hash" = "$expected" ] || fail "Overlay SHA-256 mismatch: $relative"

  # Walk every destination component and reject symlinks before creating or
  # replacing files. This prevents a pre-existing ImageFS symlink from
  # redirecting a manifest path outside the ImageFS root.
  remaining=$relative
  current=$IMAGEFS
  while :; do
    case "$remaining" in
      */*)
        component=${remaining%%/*}
        remaining=${remaining#*/}
        last=0
        ;;
      *)
        component=$remaining
        remaining=""
        last=1
        ;;
    esac
    [ -n "$component" ] || fail "Unsafe empty path component in $relative."
    [ "$component" != "." ] && [ "$component" != ".." ] || fail "Unsafe path component in $relative."
    current="$current/$component"
    [ ! -L "$current" ] || fail "Refusing symlink in ImageFS destination path: $current"
    if [ "$last" -eq 0 ]; then
      if [ -e "$current" ]; then
        [ -d "$current" ] || fail "ImageFS destination parent is not a directory: $current"
      else
        mkdir "$current" || fail "Cannot create ImageFS directory: $current"
      fi
    else
      [ ! -d "$current" ] || fail "ImageFS destination is a directory, not a file: $current"
    fi
    [ "$last" -eq 1 ] && break
  done

  if [ -f "$current" ]; then
    current_hash=$(sha256sum "$current" | awk '{print $1}')
    if [ "$current_hash" = "$expected" ]; then
      skipped=$((skipped + 1))
      continue
    fi
  fi

  temp_file="$current.engine-tmp.$$"
  [ ! -e "$temp_file" ] && [ ! -L "$temp_file" ] || fail "Temporary file already exists: $temp_file"
  cp -p "$source_file" "$temp_file" || fail "Cannot stage overlay file: $relative"
  staged_hash=$(sha256sum "$temp_file" | awk '{print $1}')
  if [ "$staged_hash" != "$expected" ]; then
    rm -f "$temp_file"
    fail "Staged file failed SHA-256 verification: $relative"
  fi
  mv -f "$temp_file" "$current" || fail "Cannot install overlay file: $relative"
  installed=$((installed + 1))
done < "$CHECKSUMS"

[ "$((installed + skipped))" -gt 0 ] || fail "Overlay checksum list is empty."
pass "Overlay integrity verified"
printf 'ImageFS overlay complete: %s installed, %s already current.\n' "$installed" "$skipped"
