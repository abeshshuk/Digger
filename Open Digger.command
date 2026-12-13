#!/bin/bash
# Double-click to start Digger. Leave this Terminal window open while you use it; close it to stop Digger.
cd "$(dirname "$0")"

# Files that arrived in a download are "quarantined" by macOS; clear that for Digger's own folder
xattr -dr com.apple.quarantine . 2>/dev/null
chmod +x bin/sockseek 2>/dev/null

if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
  echo
  echo "Digger needs Python 3, which comes with Apple's free Command Line Tools."
  echo "A window should pop up offering to install them: click Install and wait for it to finish,"
  echo "then double-click 'Open Digger' again."
  xcode-select --install >/dev/null 2>&1
  echo
  read -n 1 -s -r -p "Press any key to close this window."
  exit 1
fi

# caffeinate keeps the Mac awake while Digger runs (so downloads carry on and a phone can reach it)
exec caffeinate -is python3 digger.py "$@"
