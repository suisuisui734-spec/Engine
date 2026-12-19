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
echo "Engine launcher checks passed."
