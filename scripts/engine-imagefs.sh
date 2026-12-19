#!/system/bin/sh
# Engine ImageFS helper: validate a base root and install hashed Engine data.
set -eu
VERSION="1.5.0"
usage() {
  cat <<'EOF'
Engine ImageFS
Usage:
  engine-imagefs doctor --imagefs DIR
  engine-imagefs install-overlay --imagefs DIR --overlay DIR
  engine-imagefs install-prefix --imagefs DIR --template DIR [--proton-component DIR]
doctor validates the expected Bionic ImageFS directory skeleton.
install-overlay applies only files listed in imagefs-overlay.sha256.
install-prefix seeds IMAGEFS/home/xuser/.wine and optionally links a Proton component under IMAGEFS/opt/.
A compatible Bionic base ImageFS must already exist.
EOF
}
fail() { printf 'ENGINE IMAGEFS ERROR: %s\n' "$*" >&2; exit 1; }
pass() { printf '[OK] %s\n' "$*"; }
resolve_dir() {
  candidate=$1
  case "$candidate" in /*) ;; *) candidate="$PWD/$candidate" ;; esac
  [ -d "$candidate" ] || fail "Directory does not exist: $candidate"
  (CDPATH= cd -P "$candidate" && pwd)
}
check_imagefs() {
  root=$1
  [ -d "$root/usr" ] && [ ! -L "$root/usr" ] || fail "ImageFS is incomplete or unsafe: usr/ must be a real directory."
  [ -d "$root/usr/bin" ] && [ ! -L "$root/usr/bin" ] || fail "ImageFS is incomplete or unsafe: usr/bin/ must be a real directory."
  [ -d "$root/usr/lib" ] && [ ! -L "$root/usr/lib" ] || fail "ImageFS is incomplete or unsafe: usr/lib/ must be a real directory."
  pass "ImageFS directory structure (real usr, usr/bin and usr/lib directories)"
}
check_prefix_links() {
  root=$1
  [ -d "$root/.wine" ] || fail "Proton prefix template is missing .wine/."
  [ ! -L "$root/.wine" ] || fail "Proton prefix root must not be a symlink."
  [ -f "$root/.wine/system.reg" ] || fail "Proton prefix template is missing system.reg."
  [ -f "$root/.wine/user.reg" ] || fail "Proton prefix template is missing user.reg."
  [ -f "$root/.wine/userdef.reg" ] || fail "Proton prefix template is missing userdef.reg."
  command -v find >/dev/null 2>&1 || fail "find is required to validate prefix links."
  command -v sort >/dev/null 2>&1 || fail "sort is required to validate prefix links."
  command -v readlink >/dev/null 2>&1 || fail "readlink is required to validate prefix links."
  actual_links=$(find "$root/.wine" -type l -print | sort)
  expected_links=$(printf '%s\n' "$root/.wine/dosdevices/c:" "$root/.wine/dosdevices/z:" | sort)
  [ "$actual_links" = "$expected_links" ] || fail "Unexpected symlink set in Proton prefix template."
  [ "$(readlink "$root/.wine/dosdevices/c:")" = "../drive_c" ] || fail "Unexpected c: prefix link target."
  [ "$(readlink "$root/.wine/dosdevices/z:")" = "/" ] || fail "Unexpected z: prefix link target."
}
[ "$#" -gt 0 ] || { usage; exit 2; }
ACTION=$1
shift
case "$ACTION" in
  --help|-h|help) usage; exit 0 ;;
  --version) printf 'Engine ImageFS %s\n' "$VERSION"; exit 0 ;;
  doctor|install-overlay|install-prefix) ;;
  *) fail "Unknown command: $ACTION" ;;
esac
IMAGEFS=""
OVERLAY=""
TEMPLATE=""
PROTON_COMPONENT=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --imagefs) [ "$#" -ge 2 ] || fail "--imagefs requires a directory"; IMAGEFS=$2; shift 2 ;;
    --overlay) [ "$#" -ge 2 ] || fail "--overlay requires a directory"; OVERLAY=$2; shift 2 ;;
    --template) [ "$#" -ge 2 ] || fail "--template requires a directory"; TEMPLATE=$2; shift 2 ;;
    --proton-component) [ "$#" -ge 2 ] || fail "--proton-component requires a directory"; PROTON_COMPONENT=$2; shift 2 ;;
    *) fail "Unknown option: $1" ;;
  esac
done
[ -n "$IMAGEFS" ] || fail "--imagefs is required."
IMAGEFS=$(resolve_dir "$IMAGEFS")
check_imagefs "$IMAGEFS"
if [ "$ACTION" = doctor ]; then
  HOST_ARCH=$(uname -m 2>/dev/null || printf unknown)
  case "$HOST_ARCH" in aarch64|arm64) pass "ARM64 host ($HOST_ARCH)" ;; *) fail "Expected an ARM64 Android host; detected $HOST_ARCH." ;; esac
  printf 'ImageFS doctor passed. This checks structure only, not Wine or game compatibility.\n'
  exit 0
fi
if [ "$ACTION" = install-prefix ]; then
  [ -n "$TEMPLATE" ] || fail "--template is required."
  TEMPLATE=$(resolve_dir "$TEMPLATE")
  check_prefix_links "$TEMPLATE"
  CREATE_PROTON_LINK=0
  PROTON_LINK=""
  if [ -n "$PROTON_COMPONENT" ]; then
    PROTON_COMPONENT=$(resolve_dir "$PROTON_COMPONENT")
    PROTON_VERSION=${PROTON_COMPONENT##*/}
    case "$PROTON_VERSION" in proton-*) ;; *) fail "Proton component directory must be named proton-<version>." ;; esac
    [ -d "$PROTON_COMPONENT/bin" ] || fail "Proton component is missing bin/."
    [ -d "$PROTON_COMPONENT/lib" ] || fail "Proton component is missing lib/."
    [ -x "$PROTON_COMPONENT/bin/wine" ] || fail "Proton Wine launcher is missing or not executable."
    [ -x "$PROTON_COMPONENT/bin/wineboot" ] || fail "Proton wineboot launcher is missing or not executable."
    [ ! -L "$IMAGEFS/opt" ] || fail "Refusing symlink at ImageFS opt/."
    PROTON_LINK="$IMAGEFS/opt/$PROTON_VERSION"
    if [ -L "$PROTON_LINK" ]; then
      [ "$(readlink "$PROTON_LINK")" = "$PROTON_COMPONENT" ] || fail "ImageFS Proton link already points elsewhere: $PROTON_LINK"
    elif [ -e "$PROTON_LINK" ]; then
      fail "ImageFS Proton link path is occupied by a non-symlink: $PROTON_LINK"
    else
      CREATE_PROTON_LINK=1
    fi
  fi
  PREFIX_CHECKSUMS="$TEMPLATE/proton-prefix-template.sha256"
  [ -f "$PREFIX_CHECKSUMS" ] || fail "Missing proton-prefix-template.sha256 beside the template directory."
  command -v sha256sum >/dev/null 2>&1 || fail "sha256sum is required to verify the Proton prefix."
  (CDPATH= cd -P "$TEMPLATE" && sha256sum -c "$PREFIX_CHECKSUMS") >/dev/null || fail "Proton prefix template SHA-256 verification failed."
  HOME_DIR="$IMAGEFS/home/xuser"
  [ ! -L "$IMAGEFS/home" ] || fail "Refusing symlink at ImageFS home/."
  if [ -e "$HOME_DIR" ]; then
    [ -d "$HOME_DIR" ] && [ ! -L "$HOME_DIR" ] || fail "ImageFS home/xuser is not a safe directory."
  else
    mkdir -p "$HOME_DIR" || fail "Cannot create ImageFS home/xuser."
  fi
  TARGET="$HOME_DIR/.wine"
  [ ! -e "$TARGET" ] && [ ! -L "$TARGET" ] || fail "Wine prefix already exists; refusing to overwrite it."
  STAGING="$HOME_DIR/.engine-prefix-staging.$$"
  [ ! -e "$STAGING" ] && [ ! -L "$STAGING" ] || fail "Prefix staging path already exists."
  mkdir "$STAGING" || fail "Cannot create prefix staging directory."
  cp -R -p "$TEMPLATE/.wine" "$STAGING/" || { rm -rf "$STAGING"; fail "Cannot stage Proton prefix template."; }
  if ! check_prefix_links "$STAGING"; then
    rm -rf "$STAGING"
    fail "Staged Proton prefix failed validation."
  fi
  if ! (CDPATH= cd -P "$STAGING" && sha256sum -c "$PREFIX_CHECKSUMS") >/dev/null; then
    rm -rf "$STAGING"
    fail "Staged Proton prefix failed SHA-256 verification."
  fi
  LINK_CREATED=0
  if [ "$CREATE_PROTON_LINK" -eq 1 ]; then
    [ ! -L "$IMAGEFS/opt" ] || { rm -rf "$STAGING"; fail "Refusing symlink at ImageFS opt/."; }
    [ -d "$IMAGEFS/opt" ] || mkdir -p "$IMAGEFS/opt" || { rm -rf "$STAGING"; fail "Cannot create ImageFS opt/."; }
    [ ! -e "$PROTON_LINK" ] && [ ! -L "$PROTON_LINK" ] || { rm -rf "$STAGING"; fail "ImageFS Proton link path became occupied: $PROTON_LINK"; }
    ln -s "$PROTON_COMPONENT" "$PROTON_LINK" || { rm -rf "$STAGING"; fail "Cannot create ImageFS Proton link: $PROTON_LINK"; }
    LINK_CREATED=1
  fi
  if ! mv "$STAGING/.wine" "$TARGET"; then
    [ "$LINK_CREATED" -eq 0 ] || rm -f "$PROTON_LINK"
    rm -rf "$STAGING"
    fail "Cannot activate staged Proton prefix."
  fi
  if [ -n "$PROTON_LINK" ]; then pass "Proton component linked at /opt/$PROTON_VERSION"; fi
  rmdir "$STAGING" || fail "Could not clean prefix staging directory."
  [ -f "$TARGET/system.reg" ] || fail "Installed Proton prefix is incomplete."
  pass "Proton prefix template installed"
  printf 'Prefix path: %s\n' "$TARGET"
  exit 0
fi
[ -n "$OVERLAY" ] || fail "--overlay is required."
OVERLAY=$(resolve_dir "$OVERLAY")
CHECKSUMS="$OVERLAY/../imagefs-overlay.sha256"
if [ ! -f "$CHECKSUMS" ]; then CHECKSUMS="$OVERLAY/imagefs-overlay.sha256"; fi
[ -f "$CHECKSUMS" ] || fail "Missing imagefs-overlay.sha256 beside the overlay directory."
command -v sha256sum >/dev/null 2>&1 || fail "sha256sum is required on this host."
installed=0
skipped=0
while IFS=' ' read -r expected relative extra || [ -n "${expected:-}${relative:-}${extra:-}" ]; do
  [ -n "${expected:-}" ] || fail "Malformed empty checksum entry."
  [ -n "${relative:-}" ] || fail "Checksum entry is missing a target path."
  [ -z "${extra:-}" ] || fail "Overlay paths containing whitespace are not supported: $relative"
  case "$expected" in *[!0-9a-f]*|'') fail "Invalid SHA-256 value for $relative." ;; esac
  [ "${#expected}" -eq 64 ] || fail "Invalid SHA-256 length for $relative."
  case "$relative" in /*|../*|*/../*|*/..|.|./*|*/./*|*//*|'') fail "Unsafe overlay target path: $relative" ;; esac
  # Resolve every source path component without following symlinks.
  source_remaining=$relative
  source_current=$OVERLAY
  while :; do
    case "$source_remaining" in
      */*) source_component=${source_remaining%%/*}; source_remaining=${source_remaining#*/}; source_last=0 ;;
      *) source_component=$source_remaining; source_remaining=""; source_last=1 ;;
    esac
    [ -n "$source_component" ] || fail "Unsafe empty overlay source component in $relative."
    [ "$source_component" != "." ] && [ "$source_component" != ".." ] || fail "Unsafe overlay source component in $relative."
    source_current="$source_current/$source_component"
    [ ! -L "$source_current" ] || fail "Refusing symlink in ImageFS overlay source path: $source_current"
    if [ "$source_last" -eq 0 ]; then
      [ -d "$source_current" ] || fail "Overlay source parent is not a directory: $source_current"
    else
      [ -f "$source_current" ] || fail "Overlay file is missing or not regular: $relative"
      break
    fi
  done
  source_file=$source_current
  source_hash=$(sha256sum "$source_file" | awk '{print $1}')
  [ "$source_hash" = "$expected" ] || fail "Overlay SHA-256 mismatch: $relative"
  remaining=$relative
  current=$IMAGEFS
  while :; do
    case "$remaining" in
      */*) component=${remaining%%/*}; remaining=${remaining#*/}; last=0 ;;
      *) component=$remaining; remaining=""; last=1 ;;
    esac
    [ -n "$component" ] || fail "Unsafe empty path component in $relative."
    [ "$component" != "." ] && [ "$component" != ".." ] || fail "Unsafe path component in $relative."
    current="$current/$component"
    [ ! -L "$current" ] || fail "Refusing symlink in ImageFS destination path: $current"
    if [ "$last" -eq 0 ]; then
      if [ -e "$current" ]; then [ -d "$current" ] || fail "ImageFS destination parent is not a directory: $current"
      else mkdir "$current" || fail "Cannot create ImageFS directory: $current"; fi
    else
      [ ! -d "$current" ] || fail "ImageFS destination is a directory, not a file: $current"
    fi
    [ "$last" -eq 1 ] && break
  done
  if [ -f "$current" ]; then
    current_hash=$(sha256sum "$current" | awk '{print $1}')
    if [ "$current_hash" = "$expected" ]; then skipped=$((skipped + 1)); continue; fi
  fi
  temp_file="$current.engine-tmp.$$"
  [ ! -e "$temp_file" ] && [ ! -L "$temp_file" ] || fail "Temporary file already exists: $temp_file"
  cp -p "$source_file" "$temp_file" || fail "Cannot stage overlay file: $relative"
  staged_hash=$(sha256sum "$temp_file" | awk '{print $1}')
  [ "$staged_hash" = "$expected" ] || { rm -f "$temp_file"; fail "Staged file failed SHA-256 verification: $relative"; }
  mv -f "$temp_file" "$current" || fail "Cannot install overlay file: $relative"
  installed=$((installed + 1))
done < "$CHECKSUMS"
[ "$((installed + skipped))" -gt 0 ] || fail "Overlay checksum list is empty."
pass "Overlay integrity verified"
printf 'ImageFS overlay complete: %s installed, %s already current.\n' "$installed" "$skipped"
