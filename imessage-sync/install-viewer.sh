#!/bin/bash
# Installs (or removes) the message viewer: a small read-only page server, for this Mac only
# (http://127.0.0.1:47823/), that shows the iMessage Sync archive as chats.
#
#   install-viewer.sh              copy the code, write the LaunchAgent, start it
#   install-viewer.sh --uninstall  stop it and remove the LaunchAgent (the archive is untouched)
#
# Separate from install.sh on purpose: this never rebuilds the helper app, so it can never cost
# iMessage Sync.app its Full Disk Access. If that app is there, the viewer runs through it.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LABEL="com.amol.imessage-viewer"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
APP="$HOME/Applications/iMessage Sync.app"
[[ -d "$APP" || ! -d "/Applications/iMessage Sync.app" ]] || APP="/Applications/iMessage Sync.app"   # moved there by hand: use it, don't build a second one
BIN="$APP/Contents/MacOS/iMessageSync"
VIEWERBIN="$HOME/Library/Application Support/imessage-sync/viewer"
LOGDIR="$HOME/Library/Logs/imessage-sync"
DOMAIN="gui/$(id -u)"

if [[ "${1:-}" == "--uninstall" ]]; then
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Removed the message viewer. The archive is untouched."
  exit 0
fi

mkdir -p "$VIEWERBIN" "$LOGDIR" "$HOME/Library/LaunchAgents"
for f in imessage_viewer.py viewer.html; do cp "$DIR/$f" "$VIEWERBIN/.$f.new" && mv -f "$VIEWERBIN/.$f.new" "$VIEWERBIN/$f"; done

HELPER=""
[[ -x "$BIN" ]] && HELPER="<string>$BIN</string>"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    $HELPER
    <string>/usr/bin/env</string>
    <string>python3</string>
    <string>$VIEWERBIN/imessage_viewer.py</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
  <key>StandardOutPath</key><string>$LOGDIR/viewer.log</string>
  <key>StandardErrorPath</key><string>$LOGDIR/viewer.log</string>
</dict></plist>
PL
launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
# bootout returns before the old copy is fully gone; bootstrap fails until it is.
for i in 1 2 3 4 5 6 7 8; do
  launchctl bootstrap "$DOMAIN" "$PLIST" 2>/dev/null && { echo "==> Message viewer installed: $LABEL"; exit 0; }
  sleep 1
done
echo "Could not start the message viewer. Try again, or see $LOGDIR/viewer.log"
exit 1
