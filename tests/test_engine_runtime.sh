#!/bin/sh
set -eu
SCRIPT="scripts/engine-runtime.sh"
sh -n "$SCRIPT"
sh "$SCRIPT" --help >/dev/null
sh "$SCRIPT" --version | grep -q '^Engine Runtime '
if sh "$SCRIPT" doctor >/tmp/engine-doctor.out 2>&1; then
  echo "doctor unexpectedly accepted a missing ImageFS" >&2
  exit 1
fi
grep -q 'ImageFS path is required' /tmp/engine-doctor.out
rm -f /tmp/engine-doctor.out

tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT HUP INT TERM
mkdir -p "$tmpdir/imagefs/usr/bin" "$tmpdir/imagefs/usr/lib" "$tmpdir/imagefs/usr/lib/x86_64-linux-gnu" "$tmpdir/imagefs/home/xuser/.wine" "$tmpdir/tools" "$tmpdir/extra-x86-libs"
printf 'registry' > "$tmpdir/imagefs/home/xuser/.wine/system.reg"

# The launcher must reject symlinked ImageFS roots and writable subdirectories.
mkdir -p "$tmpdir/unsafe-imagefs/usr/bin" "$tmpdir/unsafe-outside-lib" "$tmpdir/unsafe-imagefs/home/xuser/.wine"
ln -s "$tmpdir/unsafe-outside-lib" "$tmpdir/unsafe-imagefs/usr/lib"
if sh "$SCRIPT" doctor --imagefs "$tmpdir/unsafe-imagefs" --box64 "$tmpdir/tools/box64" --wine "$tmpdir/tools/wine" --game "$tmpdir/game.exe" --display :0 >/dev/null 2>&1; then
  echo "launcher accepted symlinked ImageFS usr/lib" >&2
  exit 1
fi
for unsafe_path in home home/xuser usr/tmp; do
  unsafe_suffix=$(printf '%s' "$unsafe_path" | tr '/' '-')
  unsafe_root="$tmpdir/unsafe-$unsafe_suffix"
  mkdir -p "$unsafe_root/usr/bin" "$unsafe_root/usr/lib" "$tmpdir/outside-$unsafe_suffix"
  case "$unsafe_path" in
    home) ln -s "$tmpdir/outside-home" "$unsafe_root/home" ;;
    home/xuser) mkdir -p "$unsafe_root/home"; ln -s "$tmpdir/outside-home-xuser" "$unsafe_root/home/xuser" ;;
    usr/tmp) ln -s "$tmpdir/outside-usr-tmp" "$unsafe_root/usr/tmp" ;;
  esac
  if sh "$SCRIPT" doctor --imagefs "$unsafe_root" --box64 "$tmpdir/tools/box64" --wine "$tmpdir/tools/wine" --game "$tmpdir/game.exe" --display :0 >/dev/null 2>&1; then
    echo "launcher accepted symlinked ImageFS $unsafe_path" >&2
    exit 1
  fi
done
mkdir -p "$tmpdir/real-imagefs/usr/bin" "$tmpdir/real-imagefs/usr/lib"
ln -s "$tmpdir/real-imagefs" "$tmpdir/imagefs-root-link"
if sh "$SCRIPT" doctor --imagefs "$tmpdir/imagefs-root-link" --box64 "$tmpdir/tools/box64" --wine "$tmpdir/tools/wine" --game "$tmpdir/game.exe" --display :0 >/dev/null 2>&1; then
  echo "launcher accepted a symlinked ImageFS root" >&2
  exit 1
fi
# The launcher must reject a symlinked prefix and must not create a missing one.
mkdir -p "$tmpdir/outside-prefix"
printf 'registry' > "$tmpdir/outside-prefix/system.reg"
ln -s "$tmpdir/outside-prefix" "$tmpdir/symlink-prefix"
if sh "$SCRIPT" doctor --imagefs "$tmpdir/imagefs" --box64 "$tmpdir/tools/box64" --wine "$tmpdir/tools/wine" --game "$tmpdir/game.exe" --display :0 --prefix "$tmpdir/symlink-prefix" >/dev/null 2>&1; then
  echo "launcher accepted a symlinked Wine prefix" >&2
  exit 1
fi
if sh "$SCRIPT" doctor --imagefs "$tmpdir/imagefs" --box64 "$tmpdir/tools/box64" --wine "$tmpdir/tools/wine" --game "$tmpdir/game.exe" --display :0 --prefix "$tmpdir/missing-prefix" >/dev/null 2>&1; then
  echo "launcher accepted a missing Wine prefix" >&2
  exit 1
fi
[ ! -e "$tmpdir/missing-prefix" ] || { echo "launcher created a missing prefix during doctor" >&2; exit 1; }

cat > "$tmpdir/tools/uname" <<'EOF'
#!/bin/sh
printf 'aarch64\n'
EOF
cat > "$tmpdir/tools/wine" <<'EOF'
#!/bin/sh
exit 0
EOF
cat > "$tmpdir/tools/box64" <<'EOF'
#!/bin/sh
{
  printf '<%s>\n' "$@"
  printf 'PWD=%s\n' "$PWD"
  printf 'TMPDIR=%s\n' "$TMPDIR"
  printf 'PATH=%s\n' "$PATH"
  printf 'LD_LIBRARY_PATH=%s\n' "$LD_LIBRARY_PATH"
  printf 'BOX64_LD_LIBRARY_PATH=%s\n' "$BOX64_LD_LIBRARY_PATH"
} > "$ENGINE_LAUNCH_CAPTURE"
EOF
chmod +x "$tmpdir/tools/uname" "$tmpdir/tools/box64" "$tmpdir/tools/wine"
printf 'MZ' > "$tmpdir/game sample.exe"
PATH="$tmpdir/tools:$PATH" ENGINE_LAUNCH_CAPTURE="$tmpdir/capture" sh "$SCRIPT" launch \
  --imagefs "$tmpdir/imagefs" \
  --box64 "$tmpdir/tools/box64" \
  --wine "$tmpdir/tools/wine" \
  --game "$tmpdir/game sample.exe" \
  --display :0 --box64-lib "$tmpdir/extra-x86-libs" -- "argument one" "argument two" >/dev/null
grep -Fx "<$tmpdir/tools/wine>" "$tmpdir/capture" >/dev/null
grep -Fx '<game sample.exe>' "$tmpdir/capture" >/dev/null
grep -Fx '<argument one>' "$tmpdir/capture" >/dev/null
grep -Fx '<argument two>' "$tmpdir/capture" >/dev/null
grep -Fx "PWD=$tmpdir" "$tmpdir/capture" >/dev/null
grep -Fx "TMPDIR=$tmpdir/imagefs/usr/tmp" "$tmpdir/capture" >/dev/null
grep -Fq ':/system/lib64' "$tmpdir/capture"
grep -Fq "$tmpdir/imagefs/usr/lib/x86_64-linux-gnu" "$tmpdir/capture"
grep -Fq "$tmpdir/extra-x86-libs" "$tmpdir/capture"
grep -Fq "BOX64_LD_LIBRARY_PATH=" "$tmpdir/capture"
if grep -Fq "BOX64_LD_LIBRARY_PATH=$tmpdir/imagefs/usr/lib:/system/lib64" "$tmpdir/capture"; then
  echo "ARM64 libraries were incorrectly added to Box64 guest search path" >&2
  exit 1
fi

# Resolve the pinned Proton component directly from its package root.
mkdir -p "$tmpdir/proton/proton-11.0-3-x86_64-3/bin" "$tmpdir/proton/proton-11.0-3-x86_64-3/lib/wine/x86_64-unix" "$tmpdir/imagefs/opt"
cat > "$tmpdir/proton/proton-11.0-3-x86_64-3/bin/wine" <<'EOF'
#!/bin/sh
exit 0
EOF
cat > "$tmpdir/proton/proton-11.0-3-x86_64-3/bin/wineboot" <<'EOF'
#!/bin/sh
exit 0
EOF
chmod +x "$tmpdir/proton/proton-11.0-3-x86_64-3/bin/wine" "$tmpdir/proton/proton-11.0-3-x86_64-3/bin/wineboot"
ln -s "$tmpdir/proton/proton-11.0-3-x86_64-3" "$tmpdir/imagefs/opt/proton-11.0-3-x86_64-3"
PATH="$tmpdir/tools:$PATH" ENGINE_LAUNCH_CAPTURE="$tmpdir/proton-capture" sh "$SCRIPT" launch \
  --imagefs "$tmpdir/imagefs" \
  --box64 "$tmpdir/tools/box64" \
  --proton-component "$tmpdir/proton/proton-11.0-3-x86_64-3" \
  --game "$tmpdir/game sample.exe" \
  --display :0 >/dev/null
grep -Fx "<$tmpdir/proton/proton-11.0-3-x86_64-3/bin/wine>" "$tmpdir/proton-capture" >/dev/null
grep -Fq "$tmpdir/proton/proton-11.0-3-x86_64-3/lib/wine/x86_64-unix" "$tmpdir/proton-capture"
grep -Fx "BOX64_LD_LIBRARY_PATH=$tmpdir/imagefs/usr/lib/x86_64-linux-gnu:$tmpdir/proton/proton-11.0-3-x86_64-3/lib/wine/x86_64-unix" "$tmpdir/proton-capture" >/dev/null
if grep -Fq "LD_LIBRARY_PATH=$tmpdir/imagefs/usr/lib:/system/lib64:$tmpdir/proton/lib" "$tmpdir/proton-capture"; then
  echo "x86_64 Proton libraries were incorrectly added to native ARM64 LD_LIBRARY_PATH" >&2
  exit 1
fi
if sh "$SCRIPT" doctor \
  --imagefs "$tmpdir/imagefs" \
  --box64 "$tmpdir/tools/box64" \
  --wine "$tmpdir/tools/wine" \
  --box64-lib "$tmpdir/missing-x86-libs" \
  --game "$tmpdir/game sample.exe" \
  --display :0 >/dev/null 2>&1; then
  echo "missing explicit Box64 library directory was accepted" >&2
  exit 1
fi

if sh "$SCRIPT" doctor \
  --imagefs "$tmpdir/imagefs" \
  --box64 "$tmpdir/tools/box64" \
  --wine "$tmpdir/tools/wine" \
  --proton-component "$tmpdir/proton/proton-11.0-3-x86_64-3" \
  --game "$tmpdir/game sample.exe" \
  --display :0 >/dev/null 2>&1; then
  echo "mutually exclusive Wine options were accepted" >&2
  exit 1
fi

echo "Engine launcher checks passed."
