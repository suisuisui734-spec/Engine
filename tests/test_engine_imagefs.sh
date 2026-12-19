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

# Core ImageFS directories must not redirect outside the root through symlinks.
mkdir -p "$tmpdir/outside-lib"
ln -s "$tmpdir/outside-lib" "$tmpdir/symlink-imagefs-lib"
mkdir -p "$tmpdir/unsafe-imagefs/usr/bin"
ln -s "$tmpdir/outside-lib" "$tmpdir/unsafe-imagefs/usr/lib"
if PATH="$tmpdir/mockbin:$PATH" sh "$SCRIPT" doctor --imagefs "$tmpdir/unsafe-imagefs" >/dev/null 2>&1; then
  echo "symlinked ImageFS usr/lib was accepted" >&2
  exit 1
fi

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

# A symlinked source ancestor must be rejected too.
mkdir -p "$tmpdir/source-outside"
printf 'outside-source\n' > "$tmpdir/source-outside/payload"
make_imagefs "$tmpdir/source-imagefs"
mkdir -p "$tmpdir/source-symlink-overlay/usr/lib"
ln -s "$tmpdir/source-outside" "$tmpdir/source-symlink-overlay/usr/lib/linked"
source_hash=$(sha256sum "$tmpdir/source-outside/payload" | awk '{print $1}')
printf '%s  usr/lib/linked/payload\n' "$source_hash" > "$tmpdir/source-symlink-overlay/imagefs-overlay.sha256"
if sh "$SCRIPT" install-overlay --imagefs "$tmpdir/source-imagefs" --overlay "$tmpdir/source-symlink-overlay" >/dev/null 2>&1; then
  echo "symlinked source ancestor was accepted" >&2
  exit 1
fi
[ ! -e "$tmpdir/source-imagefs/usr/lib/linked/payload" ]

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


# Seed the bundled prefix template without overwriting an existing prefix.
mkdir -p "$tmpdir/prefix-template/.wine/dosdevices" "$tmpdir/prefix-template/.wine/drive_c"
printf 'registry' > "$tmpdir/prefix-template/.wine/system.reg"
printf 'user' > "$tmpdir/prefix-template/.wine/user.reg"
printf 'userdef' > "$tmpdir/prefix-template/.wine/userdef.reg"
ln -s ../drive_c "$tmpdir/prefix-template/.wine/dosdevices/c:"
ln -s / "$tmpdir/prefix-template/.wine/dosdevices/z:"
(cd "$tmpdir/prefix-template" && sha256sum .wine/system.reg .wine/user.reg .wine/userdef.reg > proton-prefix-template.sha256)
sh "$SCRIPT" install-prefix --imagefs "$tmpdir/imagefs" --template "$tmpdir/prefix-template" >/dev/null
[ -f "$tmpdir/imagefs/home/xuser/.wine/system.reg" ]
[ "$(readlink "$tmpdir/imagefs/home/xuser/.wine/dosdevices/c:")" = "../drive_c" ]
[ "$(readlink "$tmpdir/imagefs/home/xuser/.wine/dosdevices/z:")" = "/" ]
if sh "$SCRIPT" install-prefix --imagefs "$tmpdir/imagefs" --template "$tmpdir/prefix-template" >/dev/null 2>&1; then
  echo "existing prefix was overwritten" >&2
  exit 1
fi

# A modified prefix payload must fail checksum verification before installation.
mkdir -p "$tmpdir/corrupt-template/.wine/dosdevices" "$tmpdir/corrupt-template/.wine/drive_c"
printf 'tampered' > "$tmpdir/corrupt-template/.wine/system.reg"
printf 'user' > "$tmpdir/corrupt-template/.wine/user.reg"
printf 'userdef' > "$tmpdir/corrupt-template/.wine/userdef.reg"
ln -s ../drive_c "$tmpdir/corrupt-template/.wine/dosdevices/c:"
ln -s / "$tmpdir/corrupt-template/.wine/dosdevices/z:"
printf '%064d  .wine/system.reg\n' 0 > "$tmpdir/corrupt-template/proton-prefix-template.sha256"
make_imagefs "$tmpdir/corrupt-imagefs"
if sh "$SCRIPT" install-prefix --imagefs "$tmpdir/corrupt-imagefs" --template "$tmpdir/corrupt-template" >/dev/null 2>&1; then
  echo "corrupt prefix payload was accepted" >&2
  exit 1
fi
[ ! -e "$tmpdir/corrupt-imagefs/home/xuser/.wine" ]

# Unexpected links in the source template must be refused.
mkdir -p "$tmpdir/unsafe-template/.wine/dosdevices"
printf 'registry' > "$tmpdir/unsafe-template/.wine/system.reg"
printf 'user' > "$tmpdir/unsafe-template/.wine/user.reg"
printf 'userdef' > "$tmpdir/unsafe-template/.wine/userdef.reg"
ln -s ../../../../outside "$tmpdir/unsafe-template/.wine/dosdevices/escape"
ln -s ../drive_c "$tmpdir/unsafe-template/.wine/dosdevices/c:"
ln -s / "$tmpdir/unsafe-template/.wine/dosdevices/z:"
make_imagefs "$tmpdir/unsafe-imagefs"
if sh "$SCRIPT" install-prefix --imagefs "$tmpdir/unsafe-imagefs" --template "$tmpdir/unsafe-template" >/dev/null 2>&1; then
  echo "unsafe prefix symlink was accepted" >&2
  exit 1
fi
[ ! -e "$tmpdir/unsafe-imagefs/home/xuser/.wine" ]


# Installing a Proton prefix also creates the expected /opt/<version> symlink.
mkdir -p "$tmpdir/proton-component/proton-11.0-3-x86_64-3/bin" "$tmpdir/proton-component/proton-11.0-3-x86_64-3/lib"
printf '#!/bin/sh\nexit 0\n' > "$tmpdir/proton-component/proton-11.0-3-x86_64-3/bin/wine"
printf '#!/bin/sh\nexit 0\n' > "$tmpdir/proton-component/proton-11.0-3-x86_64-3/bin/wineboot"
chmod +x "$tmpdir/proton-component/proton-11.0-3-x86_64-3/bin/wine" "$tmpdir/proton-component/proton-11.0-3-x86_64-3/bin/wineboot"
mkdir -p "$tmpdir/proton-imagefs/usr/bin" "$tmpdir/proton-imagefs/usr/lib"
sh "$SCRIPT" install-prefix --imagefs "$tmpdir/proton-imagefs" --template "$tmpdir/prefix-template" --proton-component "$tmpdir/proton-component/proton-11.0-3-x86_64-3" >/dev/null
[ -L "$tmpdir/proton-imagefs/opt/proton-11.0-3-x86_64-3" ]
[ "$(readlink "$tmpdir/proton-imagefs/opt/proton-11.0-3-x86_64-3")" = "$tmpdir/proton-component/proton-11.0-3-x86_64-3" ]

# A failed prefix checksum must not leave a Proton link behind.
mkdir -p "$tmpdir/bad-proton-template/.wine/dosdevices" "$tmpdir/bad-proton-template/.wine/drive_c"
printf 'bad' > "$tmpdir/bad-proton-template/.wine/system.reg"
printf 'user' > "$tmpdir/bad-proton-template/.wine/user.reg"
printf 'userdef' > "$tmpdir/bad-proton-template/.wine/userdef.reg"
ln -s ../drive_c "$tmpdir/bad-proton-template/.wine/dosdevices/c:"
ln -s / "$tmpdir/bad-proton-template/.wine/dosdevices/z:"
printf '%064d  .wine/system.reg\n' 0 > "$tmpdir/bad-proton-template/proton-prefix-template.sha256"
mkdir -p "$tmpdir/bad-proton-imagefs/usr/bin" "$tmpdir/bad-proton-imagefs/usr/lib"
if sh "$SCRIPT" install-prefix --imagefs "$tmpdir/bad-proton-imagefs" --template "$tmpdir/bad-proton-template" --proton-component "$tmpdir/proton-component/proton-11.0-3-x86_64-3" >/dev/null 2>&1; then
  echo "bad prefix checksum was accepted with Proton component" >&2
  exit 1
fi
[ ! -e "$tmpdir/bad-proton-imagefs/opt/proton-11.0-3-x86_64-3" ]
[ ! -L "$tmpdir/bad-proton-imagefs/opt/proton-11.0-3-x86_64-3" ]
[ ! -e "$tmpdir/bad-proton-imagefs/home/xuser/.wine" ]

# A correct pre-existing Proton link is accepted (idempotent).
mkdir -p "$tmpdir/idempotent-imagefs/usr/bin" "$tmpdir/idempotent-imagefs/usr/lib" "$tmpdir/idempotent-imagefs/opt"
ln -s "$tmpdir/proton-component/proton-11.0-3-x86_64-3" "$tmpdir/idempotent-imagefs/opt/proton-11.0-3-x86_64-3"
sh "$SCRIPT" install-prefix --imagefs "$tmpdir/idempotent-imagefs" --template "$tmpdir/prefix-template" --proton-component "$tmpdir/proton-component/proton-11.0-3-x86_64-3" >/dev/null
[ -f "$tmpdir/idempotent-imagefs/home/xuser/.wine/system.reg" ]

# Never replace a Proton link that points somewhere else.
mkdir -p "$tmpdir/wrong-link-imagefs/usr/bin" "$tmpdir/wrong-link-imagefs/usr/lib" "$tmpdir/wrong-link-imagefs/opt" "$tmpdir/other-proton"
ln -s "$tmpdir/other-proton" "$tmpdir/wrong-link-imagefs/opt/proton-11.0-3-x86_64-3"
if sh "$SCRIPT" install-prefix --imagefs "$tmpdir/wrong-link-imagefs" --template "$tmpdir/prefix-template" --proton-component "$tmpdir/proton-component/proton-11.0-3-x86_64-3" >/dev/null 2>&1; then
  echo "unexpected Proton symlink target was accepted" >&2
  exit 1
fi
[ ! -e "$tmpdir/wrong-link-imagefs/home/xuser/.wine" ]

echo "Engine ImageFS installer checks passed."
