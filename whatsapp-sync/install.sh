#!/bin/bash
# Installs (or removes) the WhatsApp Sync job on this Mac (Plan A, every few hours).
#
#   install.sh             build the helper app, copy the job code, write the LaunchAgent
#   install.sh --uninstall remove the LaunchAgent (archive and helper app are kept)
#
# Same design as imessage-sync: launchd starts "WhatsApp Sync.app" (a tiny helper you grant Full
# Disk Access once), which runs a local copy of run.sh, which refreshes itself from the repo.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LABEL="com.amol.whatsapp-sync"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
APP="$HOME/Applications/WhatsApp Sync.app"
[[ -d "$APP" || ! -d "/Applications/WhatsApp Sync.app" ]] || APP="/Applications/WhatsApp Sync.app"   # moved there by hand: use it, don't build a second one
BIN="$APP/Contents/MacOS/WhatsAppSync"
LOGDIR="$HOME/Library/Logs/whatsapp-sync"
DOMAIN="gui/$(id -u)"
JOBBIN="$HOME/Library/Application Support/whatsapp-sync/bin"

if [[ "${1:-}" == "--uninstall" ]]; then
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Removed the WhatsApp Sync job. Archive and helper app left in place."
  exit 0
fi

# 1. Helper app, rebuilt only when its source changes (a rebuild drops the Full Disk Access grant).
PLIST_REV=1
SRC_HASH="$( (cat "$DIR/helper/main.swift" "$DIR/helper/AppIcon.icns"; echo "$PLIST_REV") | shasum | cut -c1-12)"
NEW_BUILD=0
if [[ ! -x "$BIN" || "$(cat "$APP/Contents/Resources/source-hash" 2>/dev/null)" != "$SRC_HASH" ]]; then
  echo "==> Building $APP"
  BUILD="$HOME/Library/Caches/whatsapp-sync-build"
  mkdir -p "$BUILD" "$APP/Contents/MacOS" "$APP/Contents/Resources"
  swiftc -O -target "$(uname -m)-apple-macos13.0" "$DIR/helper/main.swift" -o "$BUILD/WhatsAppSync"
  cp "$BUILD/WhatsAppSync" "$BIN"
  cp "$DIR/helper/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
  cat > "$APP/Contents/Info.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>co.sarva.whatsapp-sync</string>
  <key>CFBundleName</key><string>WhatsApp Sync</string>
  <key>CFBundleExecutable</key><string>WhatsAppSync</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSUIElement</key><true/>
</dict></plist>
PL
  echo "$SRC_HASH" > "$APP/Contents/Resources/source-hash"
  codesign --force --sign - "$APP"
  NEW_BUILD=1
else
  echo "==> Helper app up to date ($APP)"
fi

# 2. Local copy of the job code (so the job can start, and explain itself, even without Documents access)
mkdir -p "$JOBBIN"
for f in whatsapp_sync.py run.sh ARCHIVE_README.md; do cp "$DIR/$f" "$JOBBIN/$f"; done
echo "$DIR" > "$JOBBIN/.repo"

# 3. LaunchAgent: every hour; the job itself skips unless min_hours_between_runs (default 3) passed.
mkdir -p "$LOGDIR" "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$BIN</string>
    <string>/bin/bash</string>
    <string>$JOBBIN/run.sh</string>
    <string>job</string>
  </array>
  <key>StartInterval</key><integer>3600</integer>
  <key>ProcessType</key><string>Background</string>
  <key>LowPriorityIO</key><true/>
  <key>Nice</key><integer>10</integer>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
  <key>StandardOutPath</key><string>$LOGDIR/job.log</string>
  <key>StandardErrorPath</key><string>$LOGDIR/job.log</string>
</dict></plist>
PL
launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$PLIST"
echo "==> Job loaded: $LABEL (hourly check, archives every 3 h by default)"

cat <<MSG

One manual step only you can do (macOS security):
  System Settings → Privacy & Security → Full Disk Access → + → $APP
  (run.sh grant opens that pane and shows the app in Finder to drag in.)
Then check with:  $DIR/run.sh doctor
MSG
if [[ "$NEW_BUILD" == "1" ]]; then
  open "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles" 2>/dev/null || true
  open -R "$APP" 2>/dev/null || true
fi
