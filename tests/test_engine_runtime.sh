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
mkdir -p "$tmpdir/imagefs/usr/bin" "$tmpdir/imagefs/usr/lib" "$tmpdir/imagefs/home" "$tmpdir/tools"
cat > "$tmpdir/tools/uname" <<'EOF'
#!/bin/sh
printf 'aarch64\n'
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
cat > "$tmpdir/tools/wine" <<'EOF'
#!/bin/sh
exit 0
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
echo "Engine launcher checks passed."
