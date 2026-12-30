#!/bin/bash
# WhatsApp Sync: archive WhatsApp history into a folder people and AIs can read.
#
#   run.sh                 Plan A now: WhatsApp for Mac → archive (same as: run.sh now)
#   run.sh iphone [--backup-dir DIR] [--list] [--no-media]
#                          Plan B: full history from an iPhone backup (Finder or idevicebackup2)
#   run.sh iphone-backup   make a fresh iPhone backup over USB/Wi-Fi with idevicebackup2, then Plan B
#   run.sh web [--media]   Plan C: link as a desktop device (QR), capture the phone's history sync, import it
#   run.sh web-import      import already-captured web history again
#   run.sh import FILE…    Plan D: "Export chat" .zip/.txt files, or a folder of them [--me "My Name"]
#   run.sh search WORDS    full-text search
#   run.sh drive          refresh the compact Google Drive copy and upload it (also runs after each job)
#   run.sh drive-setup    one time per Mac: opens Google Drive for desktop to sign in (or: drive-setup rclone)
#   run.sh status | doctor | open | render | take-over
#   run.sh setup           install everything optional (idevicebackup2, decrypter, web runtime, scheduled job)
#   run.sh install | uninstall | grant     the every-3-hours Plan A job and its Full Disk Access helper
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$DIR"; [[ -f "$DIR/.repo" ]] && REPO="$(cat "$DIR/.repo")"
SYNC="$DIR/whatsapp_sync.py"
STATE="$HOME/Library/Application Support/whatsapp-sync"
WEB="$STATE/web"
LABEL="com.amol.whatsapp-sync"
DOMAIN="gui/$(id -u)"
JOBLOG="$HOME/Library/Logs/whatsapp-sync/job.log"
GUARD="$REPO/../python-guard/pyenv.sh"
ARCHIVE="${WHATSAPP_SYNC_ARCHIVE:-$(cd "$REPO/../.." 2>/dev/null && pwd)/whatsapp-backups/archive}"
mkdir -p "$STATE"

# Python: the tool's python-guard venv if it exists (has the encrypted-backup decrypter), else the
# best stdlib python3 python-guard finds, else whatever python3 is on PATH.
py() {
  local v="$HOME/Library/Application Support/python-guard/venvs/whatsapp-sync/bin/python"
  if [[ -x "$v" ]]; then echo "$v"; return; fi
  if [[ -f "$GUARD" ]]; then local p; p="$(/bin/bash "$GUARD" find 2>/dev/null)"; [[ -x "$p" ]] && { echo "$p"; return; }; fi
  command -v python3 || echo /usr/bin/python3
}
PY="$(py)"

web_runtime() {  # copy the Plan C script out of iCloud and install its node modules there
  if ! command -v node >/dev/null 2>&1; then
    echo "Plan C needs Node.js:  brew install node   (then run this again)"; exit 1
  fi
  mkdir -p "$WEB"
  cp "$REPO/web/history.mjs" "$WEB/history.mjs"
  if ! cmp -s "$REPO/web/package.json" "$WEB/package.json" || [[ ! -d "$WEB/node_modules/baileys" ]]; then
    cp "$REPO/web/package.json" "$WEB/package.json"
    echo "==> Installing the WhatsApp Web runtime (once) into $WEB"
    (cd "$WEB" && npm install --no-audit --no-fund --loglevel=error) || { echo "npm install failed"; exit 1; }
  fi
}

case "${1:-now}" in
  now|run)      shift || true; exec "$PY" "$SYNC" run "$@" ;;
  job)          # launchd entry: refresh the local job copy from the repo (only on a real difference:
                # cmp exit 1; exit 2 = iCloud lock → try next hour), re-exec at most once.
                if [[ -f "$JOBLOG" && "$(stat -f%z "$JOBLOG" 2>/dev/null || echo 0)" -gt 5000000 ]]; then
                  mv -f "$JOBLOG" "$JOBLOG.1" 2>/dev/null || true
                fi
                if [[ -f "$DIR/.repo" && -z "${WHATSAPP_SYNC_REEXEC:-}" ]]; then
                  differs() { cmp -s "$1" "$2"; [[ $? -eq 1 ]]; }
                  if differs "$REPO/whatsapp_sync.py" "$DIR/whatsapp_sync.py" || differs "$REPO/run.sh" "$DIR/run.sh"; then
                    ok=1
                    for f in whatsapp_sync.py run.sh ARCHIVE_README.md; do
                      cp "$REPO/$f" "$DIR/.$f.new" 2>/dev/null && mv -f "$DIR/.$f.new" "$DIR/$f" || { ok=0; rm -f "$DIR/.$f.new"; }
                    done
                    if [[ $ok -eq 1 ]]; then
                      echo "$(date '+%F %T') updated job code from $REPO"
                      WHATSAPP_SYNC_REEXEC=1 exec /bin/bash "$DIR/run.sh" job
                    fi
                    echo "$(date '+%F %T') job-code update skipped (source busy); retry next hour"
                  fi
                fi
                command -v brctl >/dev/null 2>&1 && brctl download "$ARCHIVE" >/dev/null 2>&1
                echo "$(date '+%F %T') job start"
                exec "$PY" "$SYNC" run --scheduled ;;
  iphone)       shift; exec "$PY" "$SYNC" iphone "$@" ;;
  iphone-backup)
                shift || true
                if ! command -v idevicebackup2 >/dev/null 2>&1; then
                  echo "idevicebackup2 isn't installed. Either run:  $REPO/run.sh setup"
                  echo "or make the backup in Finder (sidebar ▸ iPhone ▸ 'Back up all of the data…' ▸ Back Up Now),"
                  echo "then run:  $REPO/run.sh iphone"
                  exit 1
                fi
                DEST="${1:-$STATE/iphone-backups}"   # outside iCloud: a backup can be tens of GB
                mkdir -p "$DEST"
                echo "==> Plug in the iPhone (or same Wi-Fi), unlock it, tap Trust if asked."
                idevice_id -l 2>/dev/null | head -1 | grep -q . || { echo "No iPhone found. Connect it and unlock it."; exit 1; }
                idevicebackup2 info >/dev/null 2>&1 || true
                echo "==> Backing up (first time: everything; later: only changes). This can take a while."
                idevicebackup2 backup "$DEST" || { echo "Backup failed (if the phone asked for its passcode, enter it and rerun)."; exit 1; }
                exec "$PY" "$SYNC" iphone --backup-dir "$DEST" ;;
  web)          shift || true
                web_runtime
                echo "==> Plan C: linking as a desktop device. Read-only: nothing is sent or marked read."
                (cd "$WEB" && node history.mjs "$@") || echo "(capture ended with an error; importing what was saved)"
                exec "$PY" "$SYNC" web ;;
  web-import)   shift; exec "$PY" "$SYNC" web "$@" ;;
  web-logout)   web_runtime; cd "$WEB" && exec node history.mjs --logout ;;
  import)       shift; exec "$PY" "$SYNC" import "$@" ;;
  view)         # the reading page is shared with iMessage Sync; the archives stay separate
                exec /bin/bash "$REPO/../imessage-sync/run.sh" view whatsapp ;;
  search)       shift; exec "$PY" "$SYNC" search "$@" ;;
  render)       exec "$PY" "$SYNC" render ;;
  drive)        shift || true; exec "$PY" "$SYNC" drive "$@" ;;
  drive-setup)  # one time per Mac. Preferred: Google Drive for desktop (no tokens). Fallback: drive-setup rclone
                if [[ "${2:-}" != rclone ]]; then
                  if ls -d "$HOME"/Library/CloudStorage/GoogleDrive-*/ >/dev/null 2>&1; then
                    echo "Google Drive for desktop is signed in; uploading."; exec "$PY" "$SYNC" drive
                  fi
                  if [[ -d "/Applications/Google Drive.app" ]]; then
                    open -a "Google Drive"
                    echo "==> Google Drive opened. Sign in with the Google account that should hold the archive."
                    echo "    When My Drive shows up in Finder, run this again (or just wait: the next scheduled run uploads)."
                  else
                    echo "==> Install Google Drive for desktop: brew install --cask google-drive, sign in, then run this again."
                    echo "    Or use rclone instead: run.sh drive-setup rclone"
                  fi
                  exit 0
                fi
                RC="$(command -v rclone || echo /opt/homebrew/bin/rclone)"
                if [[ ! -x "$RC" ]]; then brew install rclone || { echo "brew install rclone failed"; exit 1; }; RC="$(command -v rclone)"; fi
                if "$RC" listremotes | grep -qx 'gdrive:'; then
                  echo "==> Reconnecting gdrive: (browser sign-in)"; "$RC" config reconnect gdrive: || { echo "rclone sign-in failed"; exit 1; }
                else echo "==> A browser opens: sign in to the Google account that should hold the archive, then Allow."
                     "$RC" config create gdrive drive scope=drive || { echo "rclone setup failed"; exit 1; }; fi
                exec "$PY" "$SYNC" drive ;;
  status)       exec "$PY" "$SYNC" status ;;
  doctor)       "$PY" "$SYNC" doctor; rc=$?
                if launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then echo "  ✅ scheduled job installed ($LABEL)"
                else echo "  ·  scheduled job not installed (run.sh install)"; fi
                exit $rc ;;
  take-over)    exec "$PY" "$SYNC" take-over ;;
  open)         open "$ARCHIVE/INDEX.md" 2>/dev/null || open "$ARCHIVE" ;;
  grant)        open "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"
                APP="$HOME/Applications/WhatsApp Sync.app"; [[ -d "$APP" ]] || APP="/Applications/WhatsApp Sync.app"
                open -R "$APP"
                echo "Drag WhatsApp Sync.app into the Full Disk Access list and switch it ON. Then: run.sh doctor" ;;
  install)      exec bash "$REPO/install.sh" ;;
  uninstall)    exec bash "$REPO/install.sh" --uninstall ;;
  setup)        echo "==> 1/4 idevicebackup2 (Plan B: make iPhone backups from Terminal)"
                if command -v idevicebackup2 >/dev/null 2>&1; then echo "    already installed"
                elif command -v brew >/dev/null 2>&1; then brew install libimobiledevice || echo "    (brew failed; Finder backups still work)"
                else echo "    no Homebrew; skipping (Finder backups still work)"; fi
                echo "==> 2/4 encrypted-backup decrypter (Plan B, python-guard venv outside iCloud)"
                if [[ -f "$GUARD" ]]; then
                  /bin/bash "$GUARD" venv whatsapp-sync --pkg iphone_backup_decrypt:iphone_backup_decrypt >/dev/null \
                    && echo "    ok" || echo "    failed (only needed for encrypted backups)"
                else echo "    python-guard not found next to this tool; skipping"; fi
                echo "==> 3/4 WhatsApp Web runtime (Plan C)"
                web_runtime && echo "    ok: $WEB"
                echo "==> 4/4 scheduled Plan A job + Full Disk Access helper"
                bash "$REPO/install.sh"
                echo; echo "Done. Next: run.sh (Plan A) · run.sh iphone (Plan B) · run.sh web (Plan C). Check: run.sh doctor" ;;
  -h|--help|help) sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//' ;;
  *)            echo "unknown command: $1"; sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; exit 64 ;;
esac
