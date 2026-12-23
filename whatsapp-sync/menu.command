#!/bin/bash
# WhatsApp Sync menu: opens in Terminal (double-click, or Backstage ▸ WhatsApp sync ▸ Launch).
# Every plan that needs you (a QR code, a backup password, a file) runs here, where you can answer.
RUN="$(cd "$(dirname "$0")" && pwd)/run.sh"
while true; do
  cat <<'M'

  💬 WhatsApp Sync
  a) Plan A  Mac app → archive now
  b) Plan B  iPhone backup → archive (full history; iPhone plugged in & unlocked)
  B) Plan B  from an existing Finder backup (no new backup)
  c) Plan C  link as a device (scan a QR code) → archive
  d) Plan D  import "Export Chat" files (drag them in)
  g) Google Drive copy now (first time: opens Google Drive to sign in)
  v) read your messages (same page as iMessage)
  s) search          o) open the archive      h) doctor (check everything)
  q) quit
M
  read -r -p "  Choose: " k
  case "$k" in
    a) bash "$RUN" now ;;
    b) bash "$RUN" iphone-backup ;;
    B) bash "$RUN" iphone ;;
    c) bash "$RUN" web ;;
    d) read -r -p "  Drag the .zip/.txt files or a folder here, then Return: " f
       read -r -p "  Your name as it appears in the exports (Return to skip): " me
       eval "set -- $f"; if [[ -n "$me" ]]; then bash "$RUN" import "$@" --me "$me"; else bash "$RUN" import "$@"; fi ;;
    g) bash "$RUN" drive-setup ;;
    s) read -r -p "  Search for: " w; [[ -n "$w" ]] && bash "$RUN" search "$w" ;;
    v) bash "$RUN" view ;;
    o) bash "$RUN" open ;;
    h) bash "$RUN" doctor ;;
    q|Q|"") exit 0 ;;
    *) echo "  ?" ;;
  esac
done
