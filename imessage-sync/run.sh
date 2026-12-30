#!/bin/bash
# iMessage Sync: nightly archive of every conversation (text + resized media) for people and AIs.
# Backstage entry point. Arguments: now (default) | view | status | doctor | retry-media | open | take-over | contribute | install | uninstall
#
# "now" and "doctor" hand the work to the nightly job via launchd, so they run with the
# job's Full Disk Access, and stream its output here.
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$(command -v python3 || echo /usr/bin/python3)"
SYNC="$DIR/imessage_sync.py"
LABEL="com.amol.imessage-sync"
DOMAIN="gui/$(id -u)"
STATE="$HOME/Library/Application Support/imessage-sync"
JOBLOG="$HOME/Library/Logs/imessage-sync/job.log"
ARCHIVE="${IMESSAGE_SYNC_ARCHIVE:-$HOME/Documents/root/imessage-backups/archive}"
# A Mac whose Documents folder isn't synced has the same archive inside iCloud Drive instead.
ICLOUD_ARCHIVE="$HOME/Library/Mobile Documents/com~apple~CloudDocs/Documents/root/imessage-backups/archive"
if [[ ! -e "$ARCHIVE/messages.db" && -z "${IMESSAGE_SYNC_ARCHIVE:-}" && -e "$ICLOUD_ARCHIVE/messages.db" ]]; then ARCHIVE="$ICLOUD_ARCHIVE"; fi

installed() { launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; }

via_job() {  # $1 = JSON request for the job
  if ! installed; then
    echo "The nightly job isn't installed on this Mac yet. Run:  $DIR/run.sh install"
    exit 1
  fi
  mkdir -p "$STATE"
  printf '%s\n' "$1" > "$STATE/request.json"
  local start_size
  start_size=$(stat -f%z "$JOBLOG" 2>/dev/null || echo 0)
  launchctl kickstart "$DOMAIN/$LABEL" >/dev/null 2>&1 || launchctl kickstart -k "$DOMAIN/$LABEL"
  echo "Started via the nightly job (so it has Full Disk Access). Live output:"
  echo
  # Stream the job log until the job goes idle again.
  local off=$start_size size idle=0
  sleep 1
  while :; do
    size=$(stat -f%z "$JOBLOG" 2>/dev/null || echo 0)
    if (( size > off )); then tail -c +"$((off + 1))" "$JOBLOG" | head -c "$((size - off))"; off=$size; fi
    if launchctl print "$DOMAIN/$LABEL" 2>/dev/null | grep -q "state = running"; then idle=0
    else idle=$((idle + 1)); (( idle >= 2 )) && break; fi
    sleep 2
  done
  local code
  code=$(launchctl print "$DOMAIN/$LABEL" 2>/dev/null | sed -n 's/.*last exit code = \([0-9-]*\).*/\1/p' | head -1)
  echo
  echo "Dashboard: $ARCHIVE/_sync/status.html"
  exit "${code:-0}"
}

VIEW_URL="http://127.0.0.1:${IMESSAGE_VIEWER_PORT:-47823}/"
viewer_build() { curl -fsS -m 3 "${VIEW_URL}api/health" 2>/dev/null | sed -n 's/.*"build": *"\([0-9a-f]*\)".*/\1/p'; }

count_this_mac() {  # refresh this Mac's numbers for the "Your Macs" map; never holds up the page
  ( "$PY" "$DIR/imessage_viewer.py" --count >/dev/null 2>&1 & )
}

ensure_viewer() {  # start the message viewer, or refresh it if this folder has newer code
  local want
  want="$(cat "$DIR/imessage_viewer.py" "$DIR/viewer.html" 2>/dev/null | shasum | cut -c1-12)"
  [[ "$(viewer_build)" == "$want" ]] && return 0
  /bin/bash "$DIR/install-viewer.sh" || return 1
  for _ in $(seq 1 30); do [[ -n "$(viewer_build)" ]] && return 0; sleep 0.5; done
  echo "The message viewer did not start. See ~/Library/Logs/imessage-sync/viewer.log"
  return 1
}

case "${1:-now}" in
  job)          # launchd runs a local copy of this script (see install.sh) so it can still report
                # "grant Full Disk Access" when ~/Documents is off-limits. Refresh that copy from the repo.
                # Rotate the job log (a runaway once grew it to 2.5 GB): keep one 5 MB-ish previous copy.
                if [[ -f "$JOBLOG" && "$(stat -f%z "$JOBLOG" 2>/dev/null || echo 0)" -gt 5000000 ]]; then
                  mv -f "$JOBLOG" "$JOBLOG.1" 2>/dev/null || true
                fi
                # Self-update, safely. cmp exits 0 = same, 1 = differs, 2 = could not read (an iCloud file
                # lock, "Resource deadlock avoided"). Only a real difference (1) triggers an update; an
                # error means "can't tell, try next hour". Every copy must succeed before we re-launch,
                # and we re-launch at most once (IMESSAGE_SYNC_REEXEC), so this can never spin.
                if [[ -f "$DIR/.repo" && -z "${IMESSAGE_SYNC_REEXEC:-}" ]]; then
                  REPO="$(cat "$DIR/.repo")"
                  differs() { cmp -s "$1" "$2"; [[ $? -eq 1 ]]; }
                  if differs "$REPO/imessage_sync.py" "$DIR/imessage_sync.py" || differs "$REPO/run.sh" "$DIR/run.sh"; then
                    ok=1
                    for f in imessage_sync.py run.sh ARCHIVE_README.md; do
                      cp "$REPO/$f" "$DIR/.$f.new" 2>/dev/null && mv -f "$DIR/.$f.new" "$DIR/$f" || { ok=0; rm -f "$DIR/.$f.new"; }
                    done
                    if [[ $ok -eq 1 ]]; then
                      echo "$(date '+%F %T') updated job code from $REPO"
                      IMESSAGE_SYNC_REEXEC=1 exec /bin/bash "$DIR/run.sh" job
                    fi
                    echo "$(date '+%F %T') job-code update skipped (source busy or unreadable); will retry next hour"
                  fi
                fi
                # 1) iCloud safeguard: queue downloads of the archive's parent folder, plus any extra
                #    folders listed one per line in $ARCHIVE/_sync/icloud_paths.txt, so the sync never
                #    works on evicted placeholders. Best effort; the result is handed to the post-run hook.
                BRCTL_STATUS="not installed"
                if command -v brctl >/dev/null 2>&1; then
                  BRCTL_STATUS="ok"
                  dirs=("$(dirname "$ARCHIVE")")
                  if [[ -f "$ARCHIVE/_sync/icloud_paths.txt" ]]; then
                    while IFS= read -r line; do [[ -n "$line" && "$line" != \#* ]] && dirs+=("${line/#\~/$HOME}"); done < "$ARCHIVE/_sync/icloud_paths.txt"
                  fi
                  for d in "${dirs[@]}"; do
                    if [[ ! -d "$d" ]]; then BRCTL_STATUS="failed: missing $d"
                    elif ! brctl download "$d" >/dev/null 2>&1; then BRCTL_STATUS="failed: $d"; fi
                  done
                fi
                echo "$(date '+%F %T') brctl: $BRCTL_STATUS"
                # 2) the sync itself (not exec'd any more, so the hook below still runs)
                "$PY" "$SYNC" run --scheduled
                rc=$?
                # 3) optional post-run hook (personal follow-ups live next to the archive, not in this
                #    public repo). It must never break the job: its failures are logged and ignored.
                HOOK="$ARCHIVE/_sync/post_run.py"
                if [[ -f "$HOOK" ]]; then
                  SYNC_RC=$rc BRCTL_STATUS="$BRCTL_STATUS" IMESSAGE_SYNC_SCRIPT="$SYNC" IMESSAGE_SYNC_ARCHIVE="$ARCHIVE" \
                    "$PY" "$HOOK" || echo "$(date '+%F %T') post-run hook exited $? (ignored)"
                fi
                exit $rc ;;
  now|run)      shift || true
                budget="null"; [[ "${1:-}" == "--media-budget" ]] && budget="${2:-40}"
                via_job "{\"action\": \"run\", \"media_budget\": $budget}" ;;
  doctor)       "$PY" "$SYNC" doctor; echo; echo "── same checks inside the nightly job (the context that matters) ──"
                via_job '{"action": "doctor"}' ;;
  status)       exec "$PY" "$SYNC" status ;;
  retry-media)  exec "$PY" "$SYNC" retry-media ;;
  contribute)   shift; exec "$PY" "$SYNC" contribute "$@" ;;   # not the primary: send it what only this Mac has
  take-over)    exec "$PY" "$SYNC" take-over ;;
  view)         count_this_mac; ensure_viewer || exit 1
                [[ -n "${2:-}" ]] && VIEW_URL="${VIEW_URL}?app=$2"    # view whatsapp | view imessage
                open "$VIEW_URL"
                echo "Opened your messages: $VIEW_URL" ;;
  open)         count_this_mac; ensure_viewer || true
                # a status page written before the viewer existed has no "Browse messages" button yet
                grep -q 'id="browse"' "$ARCHIVE/_sync/status.html" 2>/dev/null || "$PY" "$SYNC" render-status || true
                open "$ARCHIVE/_sync/status.html" ;;
  grant)        open "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"
                APP="$HOME/Applications/iMessage Sync.app"; [[ -d "$APP" ]] || APP="/Applications/iMessage Sync.app"
                open -R "$APP"
                echo "Opened Full Disk Access and revealed iMessage Sync.app."
                echo "Drag the app from Finder into the list (or press + and pick it), then switch it ON."
                echo "Then run: doctor" ;;
  install)      bash "$DIR/install.sh" && ensure_viewer ;;
  uninstall)    bash "$DIR/install-viewer.sh" --uninstall; exec bash "$DIR/install.sh" --uninstall ;;
  here)         shift; exec "$PY" "$SYNC" run --force "$@" ;;       # run in this process (needs FDA here)
  *)            echo "usage: run.sh [now [--media-budget MIN] | view | status | doctor | retry-media | open | take-over | contribute | grant | install | uninstall | here]"; exit 64 ;;
esac
