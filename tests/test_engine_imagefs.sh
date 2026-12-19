#!/bin/sh
set -eu
SCRIPT="scripts/engine-imagefs.sh"
sh -n "$SCRIPT"
sh "$SCRIPT" --help >/dev/null
sh "$SCRIPT" --version | grep -q '^Engine ImageFS '

tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT HUP INT TERM

make_imagefs() {
  mkdir -p "$1/usr/bin" "$1/usr/lib"
}

make_imagefs "$tmpdir/imagefs"
mkdir -p "$tmpdir/mockbin"
cat > "$tmpdir/mockbin/uname" <<'EOF'
#!/bin/sh
printf 'aarch64\n'
EOF
chmod +x "$tmpdir/mockbin/uname"
PATH="$tmpdir/mockbin:$PATH" sh "$SCRIPT" doctor --imagefs "$tmpdir/imagefs" >/dev/null

mkdir -p "$tmpdir/overlay/usr/bin"
printf 'test-box64-payload\n' > "$tmpdir/overlay/usr/bin/box64"
chmod 755 "$tmpdir/overlay/usr/bin/box64"
(cd "$tmpdir/overlay" && sha256sum usr/bin/box64 > imagefs-overlay.sha256)

sh "$SCRIPT" install-overlay --imagefs "$tmpdir/imagefs" --overlay "$tmpdir/overlay" >/dev/null
cmp "$tmpdir/overlay/usr/bin/box64" "$tmpdir/imagefs/usr/bin/box64"
[ -x "$tmpdir/imagefs/usr/bin/box64" ]

# A second installation must be idempotent and leave the same file intact.
sh "$SCRIPT" install-overlay --imagefs "$tmpdir/imagefs" --overlay "$tmpdir/overlay" >/dev/null
cmp "$tmpdir/overlay/usr/bin/box64" "$tmpdir/imagefs/usr/bin/box64"

# A manifest path that escapes the ImageFS must be rejected.
printf 'escape-payload\n' > "$tmpdir/overlay/escape"
escape_hash=$(sha256sum "$tmpdir/overlay/escape" | awk '{print $1}')
printf '%s  ../escaped-file\n' "$escape_hash" > "$tmpdir/overlay/imagefs-overlay.sha256"
if sh "$SCRIPT" install-overlay --imagefs "$tmpdir/imagefs" --overlay "$tmpdir/overlay" >/dev/null 2>&1; then
  echo "path traversal was accepted" >&2
  exit 1
fi
[ ! -e "$tmpdir/escaped-file" ]

# A symlinked destination ancestor must be rejected.
make_imagefs "$tmpdir/symlink-imagefs"
mkdir -p "$tmpdir/outside"
ln -s "$tmpdir/outside" "$tmpdir/symlink-imagefs/usr/lib/redirect"
mkdir -p "$tmpdir/symlink-overlay/usr/lib/redirect"
printf 'must-not-escape\n' > "$tmpdir/symlink-overlay/usr/lib/redirect/payload"
(cd "$tmpdir/symlink-overlay" && sha256sum usr/lib/redirect/payload > imagefs-overlay.sha256)
if sh "$SCRIPT" install-overlay --imagefs "$tmpdir/symlink-imagefs" --overlay "$tmpdir/symlink-overlay" >/dev/null 2>&1; then
  echo "symlinked destination was accepted" >&2
  exit 1
fi
[ ! -e "$tmpdir/outside/payload" ]

echo "Engine ImageFS installer checks passed."
