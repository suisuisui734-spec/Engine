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
mkdir -p "$tmpdir/imagefs/usr/bin" "$tmpdir/imagefs/usr/lib" "$tmpdir/imagefs/home/xuser/.wine" "$tmpdir/tools"
printf 'registry' > "$tmpdir/imagefs/home/xuser/.wine/system.reg"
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
} > "$ENGINE_LAUNCH_CAPTURE"
EOF
chmod +x "$tmpdir/tools/uname" "$tmpdir/tools/box64" "$tmpdir/tools/wine"
printf 'MZ' > "$tmpdir/game sample.exe"
PATH="$tmpdir/tools:$PATH" ENGINE_LAUNCH_CAPTURE="$tmpdir/capture" sh "$SCRIPT" launch \
  --imagefs "$tmpdir/imagefs" \
  --box64 "$tmpdir/tools/box64" \
  --wine "$tmpdir/tools/wine" \
  --game "$tmpdir/game sample.exe" \
  --display :0 -- "argument one" "argument two" >/dev/null
grep -Fx "<$tmpdir/tools/wine>" "$tmpdir/capture" >/dev/null
grep -Fx '<game sample.exe>' "$tmpdir/capture" >/dev/null
grep -Fx '<argument one>' "$tmpdir/capture" >/dev/null
grep -Fx '<argument two>' "$tmpdir/capture" >/dev/null
grep -Fx "PWD=$tmpdir" "$tmpdir/capture" >/dev/null
grep -Fx "TMPDIR=$tmpdir/imagefs/usr/tmp" "$tmpdir/capture" >/dev/null
grep -Fq ':/system/lib64' "$tmpdir/capture"

# Resolve the pinned Proton component directly from its package root.
mkdir -p "$tmpdir/proton/bin" "$tmpdir/proton/lib"
cat > "$tmpdir/proton/bin/wine" <<'EOF'
#!/bin/sh
exit 0
EOF
cat > "$tmpdir/proton/bin/wineboot" <<'EOF'
#!/bin/sh
exit 0
EOF
chmod +x "$tmpdir/proton/bin/wine" "$tmpdir/proton/bin/wineboot"
PATH="$tmpdir/tools:$PATH" ENGINE_LAUNCH_CAPTURE="$tmpdir/proton-capture" sh "$SCRIPT" launch \
  --imagefs "$tmpdir/imagefs" \
  --box64 "$tmpdir/tools/box64" \
  --proton-component "$tmpdir/proton" \
  --game "$tmpdir/game sample.exe" \
  --display :0 >/dev/null
grep -Fx "<$tmpdir/proton/bin/wine>" "$tmpdir/proton-capture" >/dev/null
grep -Fq "$tmpdir/proton/lib" "$tmpdir/proton-capture"

if sh "$SCRIPT" doctor \
  --imagefs "$tmpdir/imagefs" \
  --box64 "$tmpdir/tools/box64" \
  --wine "$tmpdir/tools/wine" \
  --proton-component "$tmpdir/proton" \
  --game "$tmpdir/game sample.exe" \
  --display :0 >/dev/null 2>&1; then
  echo "mutually exclusive Wine options were accepted" >&2
  exit 1
fi

echo "Engine launcher checks passed."
