#!/bin/bash
# Amol's Mac Memory Optimizer
# Finds out why a Mac keeps running out of RAM and disk, and clears the safe stuff.
#
#   memory-optimizer.sh                 report (read-only): RAM, swap, leaks, memory kills,
#                                       noisy background jobs, disk, and what to do about it
#   memory-optimizer.sh clean           list the caches that are safe to clear (dry run)
#   memory-optimizer.sh clean --go      move those caches to the Trash (recoverable)
#   memory-optimizer.sh history         past snapshots, to see whether things got better
#   memory-optimizer.sh help
#
# Never deletes anything permanently and never quits apps. Bash 3.2, no Python, no sudo.

set -u
export LC_ALL=C

STATE_DIR="$HOME/Library/Application Support/mac-memory-optimizer"
HISTORY="$STATE_DIR/history.tsv"
REPORTS=(/Library/Logs/DiagnosticReports "$HOME/Library/Logs/DiagnosticReports")

# Caches that apps rebuild on their own. Contents go to the Trash; the folders stay.
SAFE_CACHES=(
  "$HOME/Library/Caches/CloudKit"
  "$HOME/Library/Caches/Google"
  "$HOME/Library/Caches/com.openai.codex"
  "$HOME/Library/Caches/Codex"
  "$HOME/Library/Caches/com.openai.chat"
  "$HOME/Library/Caches/Homebrew"
  "$HOME/Library/Caches/pip"
  "$HOME/Library/Caches/Yarn"
  "$HOME/Library/Caches/node-gyp"
  "$HOME/Library/Caches/typescript"
  "$HOME/Library/Caches/ms-playwright-go"
  "$HOME/Library/Caches/com.spotify.client"
  "$HOME/Library/Caches/com.microsoft.teams2"
  "$HOME/Library/Caches/us.zoom.xos"
  "$HOME/Library/Caches/SiriTTS"
  "$HOME/Library/Caches/GeoServices"
  "$HOME/.npm/_cacache"
  "$HOME/.cache/pip"
  "$HOME/.cache/uv"
  "$HOME/Library/Developer/Xcode/DerivedData"
)

# Big things worth knowing about, but only a person should decide on them.
LOOK_AT=(
  "$HOME/Library/Application Support/Claude/vm_bundles|Claude desktop's Linux VM (Cowork). Rebuilt if removed; skip if you use Cowork"
  "$HOME/Library/Group Containers/group.com.apple.notes|Apple Notes (attachments live here)"
  "$HOME/Library/Messages|Messages attachments (Settings ▸ Messages ▸ Keep messages)"
  "$HOME/Library/Application Support/MobileSync/Backup|iPhone/iPad backups (Finder ▸ Manage Backups)"
  "$HOME/Library/Developer/CoreSimulator|Xcode simulators (xcrun simctl delete unavailable)"
  "$HOME/Library/Containers/com.docker.docker|Docker disk image"
  "$HOME/.ollama|Ollama models"
  "$HOME/Downloads|Downloads folder"
  "$HOME/.Trash|Trash (empty it to get the space back)"
)

# ── output helpers ──────────────────────────────────────────────────────────
if [ -t 1 ]; then
  B=$'\033[1m'; D=$'\033[2m'; R=$'\033[31m'; G=$'\033[32m'; Y=$'\033[33m'; C=$'\033[36m'; N=$'\033[0m'
else
  B=""; D=""; R=""; G=""; Y=""; C=""; N=""
fi
h()    { printf '\n%s━━ %s%s\n' "$B$C" "$1" "$N"; }
ok()   { printf '  %s✓%s %s\n' "$G" "$N" "$1"; }
warn() { printf '  %s⚠%s %s\n' "$Y" "$N" "$1"; }
bad()  { printf '  %s✗%s %s\n' "$R" "$N" "$1"; }
info() { printf '  %s\n' "$1"; }

TIPS=()
tip() { TIPS+=("$1"); }

kb_of() { [ -e "$1" ] && du -sk "$1" 2>/dev/null | awk '{print $1}' || echo 0; }
human() { awk -v k="${1:-0}" 'BEGIN{ if (k>=1048576) printf "%.1f GB", k/1048576; else if (k>=1024) printf "%.0f MB", k/1024; else printf "%d KB", k }'; }
# top's "1704M", "98K", "2G", "512B", maybe with + or - → MB
to_mb() { awk -v v="$1" 'BEGIN{ gsub(/[+-]/,"",v); u=substr(v,length(v)); n=substr(v,1,length(v)-1)+0;
  if(u=="G")n*=1024; else if(u=="K")n/=1024; else if(u=="B")n/=1048576; else if(u!="M")n=v+0; printf "%.0f", n }'; }

# ── measurements ────────────────────────────────────────────────────────────
recent_reports() { # $1 = pattern, $2 = days
  local d
  for d in "${REPORTS[@]}"; do [ -d "$d" ] && find "$d" -maxdepth 1 -name "$1" -mtime "-$2" 2>/dev/null; done
}

app_of_pid() { # friendly app name for a pid: the outermost .app, else the binary name
  local p; p="$(ps -o comm= -p "$1" 2>/dev/null)"
  case "$p" in
    *.app/*) p="${p%%.app/*}"; p="${p##*/}" ;;
    *) p="${p##*/}" ;;
  esac
  printf '%s' "${p:-?}"
}

report() {
  local ram_b ram_gb model chip os build uptime_s
  ram_b="$(sysctl -n hw.memsize)"; ram_gb=$(( ram_b / 1073741824 ))
  model="$(sysctl -n hw.model 2>/dev/null)"
  chip="$(sysctl -n machdep.cpu.brand_string 2>/dev/null)"
  os="$(sw_vers -productVersion)"; build="$(sw_vers -buildVersion)"

  printf '%sAmol'"'"'s Mac Memory Optimizer%s  %s%s%s\n' "$B" "$N" "$D" "$(date '+%Y-%m-%d %H:%M')" "$N"

  # ── machine
  h "This Mac"
  info "$model · $chip · ${ram_gb} GB RAM · macOS $os ($build)"
  local disk_total; disk_total="$(df -k / | awk 'NR==2{printf "%.0f", $2/1048576}')"
  info "Internal disk: about ${disk_total} GB"
  if [ "$ram_gb" -le 8 ]; then
    warn "${ram_gb} GB of RAM is the base amount. Several AI apps + a browser + iCloud fill it on their own."
    tip "This Mac has ${ram_gb} GB of RAM: keep only one AI app (Claude / ChatGPT / Codex) and one browser open at a time."
  fi
  local beta=0
  local seed=/System/Library/PrivateFrameworks/Seeding.framework/Versions/Current/Resources/seedutil
  if [ -x "$seed" ] && "$seed" current 2>/dev/null | grep -i "enrolled in" | grep -qvi "(null)"; then beta=1; fi
  # seed builds end in a lowercase letter (26B5091g); public builds and security responses don't, or carry "(a)"
  case "$build" in *[0-9][a-z]) [ "${#build}" -ge 8 ] && beta=1 ;; esac
  if [ "$beta" = 1 ]; then
    warn "This looks like a beta build of macOS. Betas leak memory and keep extra copies of the OS on disk."
    tip "Leave the macOS beta: System Settings ▸ General ▸ Software Update ▸ Beta updates ▸ Off, then install the next public release."
  fi

  # ── memory
  h "Memory"
  local swap_used swap_total physline unused_mb cmprs_mb wired_mb free_pct
  swap_used="$(sysctl -n vm.swapusage | awk '{for(i=1;i<=NF;i++) if($i=="used") {v=$(i+2); sub(/M$/,"",v); printf "%.0f", v}}')"
  swap_total="$(sysctl -n vm.swapusage | awk '{v=$3; sub(/M$/,"",v); printf "%.0f", v}')"
  physline="$(top -l 1 -n 0 | grep '^PhysMem')"
  unused_mb="$(to_mb "$(echo "$physline" | sed -E 's/.*, ([0-9.]+[KMG]) unused.*/\1/')")"
  cmprs_mb="$(to_mb "$(echo "$physline" | sed -E 's/.*, ([0-9.]+[KMG]) compressor.*/\1/')")"
  wired_mb="$(to_mb "$(echo "$physline" | sed -E 's/.*\(([0-9.]+[KMG]) wired.*/\1/')")"
  free_pct="$(memory_pressure 2>/dev/null | awk -F': ' '/free percentage/{gsub(/%/,"",$2); print $2}')"
  uptime_s=$(( $(date +%s) - $(sysctl -n kern.boottime | sed -E 's/^[{] *sec = ([0-9]+),.*/\1/') ))
  local up_d=$(( uptime_s / 86400 )) up_h=$(( uptime_s % 86400 / 3600 ))
  local load; load="$(sysctl -n vm.loadavg | awk '{print $2}')"
  local cores; cores="$(sysctl -n hw.ncpu)"

  info "Unused RAM ${unused_mb} MB · compressed ${cmprs_mb} MB · wired ${wired_mb} MB · swap ${swap_used}/${swap_total} MB"
  info "Up ${up_d}d ${up_h}h · load ${load} on ${cores} cores · macOS says ${free_pct:-?}% free"
  if [ "${swap_used:-0}" -ge 2048 ]; then bad "Heavy swapping (${swap_used} MB): the Mac is writing RAM to disk, which is why it crawls."
  elif [ "${swap_used:-0}" -ge 512 ]; then warn "Some swapping (${swap_used} MB)."
  else ok "Swap is light."; fi
  if [ "$cmprs_mb" -ge $(( ram_gb * 1024 / 3 )) ]; then
    warn "A third or more of RAM is compressed (${cmprs_mb} MB). Memory is full."
  fi
  awk -v l="$load" -v c="$cores" 'BEGIN{exit !(l > c*2)}' && warn "Load ${load} is more than twice the core count: work is queuing."

  local lw_pid lw_mb
  lw_pid="$(pgrep -x loginwindow | head -1)"
  if [ -n "$lw_pid" ]; then
    lw_mb="$(to_mb "$(top -l 1 -pid "$lw_pid" -stats mem | tail -1)")"
    if [ "${lw_mb:-0}" -ge 500 ]; then
      bad "loginwindow is using ${lw_mb} MB (normal: about 100 MB). That is a leak; logging out or restarting clears it."
      tip "Restart (or log out and back in) to clear the loginwindow leak (${lw_mb} MB). On an 8 GB Mac, restart every few days."
    else
      ok "loginwindow is normal (${lw_mb} MB)."
    fi
  fi
  if [ "$up_d" -ge 7 ] && [ "$ram_gb" -le 8 ]; then
    tip "Up ${up_d} days. Leaks build up: restart this Mac at least weekly."
  fi

  # top apps (footprint incl. compressed, grouped by app)
  printf '\n  %sBiggest apps (real footprint, including compressed memory)%s\n' "$B" "$N"
  top -l 1 -o mem -n 400 -stats pid,mem 2>/dev/null | awk '/^PID/{f=1;next} f && $1 ~ /^[0-9]+$/ {print $1, $2}' > "$TMPF.top"
  : > "$TMPF.apps"
  while read -r pid mem; do
    printf '%s\t%s\n' "$(app_of_pid "$pid")" "$(to_mb "$mem")" >> "$TMPF.apps"
  done < "$TMPF.top"
  awk -F'\t' '{s[$1]+=$2; n[$1]++} END{for(k in s) printf "%d\t%d\t%s\n", s[k], n[k], k}' "$TMPF.apps" \
    | sort -rn | head -12 | while IFS=$'\t' read -r mb n name; do
      printf '  %6s MB  %-38s %s%s%s\n' "$mb" "$name" "$D" "$([ "$n" -gt 1 ] && echo "$n processes")" "$N"
    done
  local ai_mb
  ai_mb="$(awk -F'\t' '$1 ~ /^(Claude|ChatGPT|Codex|claude|codex|Cursor|ChatGPT Atlas|Perplexity)$/ {s+=$2} END{printf "%d", s}' "$TMPF.apps")"
  if [ "${ai_mb:-0}" -ge 1500 ]; then
    warn "AI apps together use ${ai_mb} MB."
    tip "Quit the AI apps you aren't using right now (together they use ${ai_mb} MB)."
  fi
  local web_mb
  web_mb="$(awk -F'\t' '$1 ~ /^(Google Chrome|Safari|Arc|Microsoft Edge|Firefox|Brave Browser|com\.apple\.WebKit.*)$/ {s+=$2} END{printf "%d", s}' "$TMPF.apps")"
  if [ "${web_mb:-0}" -ge 1500 ]; then
    warn "Browsers together use ${web_mb} MB."
    tip "Browsers use ${web_mb} MB: close tabs you aren't using and stick to one browser (Chrome ▸ Settings ▸ Performance ▸ Memory Saver on)."
  fi

  # memory kills + noisy background jobs
  h "Memory kills and noisy background jobs (last 7 days)"
  local jet; jet="$(recent_reports 'JetsamEvent*' 7 | wc -l | tr -d ' ')"
  local last_jet; last_jet="$(recent_reports 'JetsamEvent*' 7 | sed -E 's/.*JetsamEvent-([0-9-]+)-([0-9]{2})([0-9]{2})([0-9]{2}).*/\1 \2:\3/' | sort | tail -1)"
  if [ "$jet" -gt 0 ]; then
    bad "macOS force-quit apps for lack of memory ${jet} time(s); latest ${last_jet}."
  else
    ok "No out-of-memory kills."
  fi
  local hot; hot="$(recent_reports '*cpu_resource*' 7 | sed -E 's#.*/##; s/_[0-9]{4}-[0-9]{2}-[0-9]{2}-.*//' | sort | uniq -c | sort -rn | head -6)"
  if [ -n "$hot" ]; then
    warn "Background jobs that macOS flagged for using too much CPU:"
    echo "$hot" | while read -r n name; do printf '    %3s×  %s\n' "$n" "$name"; done
    if echo "$hot" | grep -qE "IntelligencePlatform|ANECompiler|intelligenceflow|duetexpertd|suggestd"; then
      tip "Apple Intelligence is busy in the background: System Settings ▸ Apple Intelligence & Siri ▸ off (if you don't use it)."
    fi
    if echo "$hot" | grep -qE "mediaanalysisd|photoanalysisd"; then
      tip "Photos analysis is running (mediaanalysisd). It finishes on its own; keep the Mac plugged in overnight."
    fi
    if echo "$hot" | grep -qE "spotlight|mds|corespotlight"; then
      tip "Spotlight is re-indexing. Exclude big folders you never search: System Settings ▸ Spotlight ▸ Search Privacy."
    fi
  else
    ok "No CPU-overuse reports."
  fi
  local blockers; blockers="$(pmset -g 2>/dev/null | sed -nE 's/.*sleep prevented by ([^)]*)\).*/\1/p')"
  [ -n "$blockers" ] && info "Keeping the Mac awake: $blockers"

  # ── disk
  h "Disk"
  local free_k used_pct
  free_k="$(df -k /System/Volumes/Data 2>/dev/null | awk 'NR==2{print $4}')"
  [ -z "$free_k" ] && free_k="$(df -k / | awk 'NR==2{print $4}')"
  used_pct="$(df -k /System/Volumes/Data 2>/dev/null | awk 'NR==2{gsub(/%/,"",$5); print $5}')"
  local free_gb=$(( free_k / 1048576 ))
  if [ "$free_gb" -lt 20 ]; then bad "Only ${free_gb} GB free. Below about 20 GB, swap and updates start failing."
  elif [ "$free_gb" -lt 40 ]; then warn "${free_gb} GB free (${used_pct}% used)."
  else ok "${free_gb} GB free (${used_pct}% used)."; fi

  local pre_b upd_k snaps
  pre_b="$(diskutil apfs list 2>/dev/null | awk '/Name:.*Preboot/{f=1} f && /Capacity Consumed/{for(i=1;i<=NF;i++) if($i ~ /^[0-9]+$/){print $i; exit}}')"
  if [ -n "$pre_b" ]; then
    local pre_gb=$(( pre_b / 1000000000 ))
    if [ "$pre_gb" -ge 15 ]; then warn "Preboot volume holds ${pre_gb} GB (usually 6-10). Leftover OS updates; installing the pending update or leaving the beta frees it."
    else info "Preboot volume: ${pre_gb} GB"; fi
  fi
  upd_k="$(kb_of /System/Volumes/Update)"
  [ "${upd_k:-0}" -ge 5242880 ] && { warn "A downloaded macOS update is waiting ($(human "$upd_k")). Install it, and macOS cleans up."; tip "Install the waiting macOS update ($(human "$upd_k") on disk); macOS deletes the old copy afterwards."; }
  snaps="$(tmutil listlocalsnapshots / 2>/dev/null | grep -c 'com.apple')"
  [ "${snaps:-0}" -gt 0 ] && info "Local snapshots: $snaps (macOS removes them when it needs the space)"

  printf '\n  %sSafe to clear (rebuilt automatically) → run "clean"%s\n' "$B" "$N"
  local total=0 k p
  for p in "${SAFE_CACHES[@]}"; do
    k="$(kb_of "$p")"
    [ "${k:-0}" -ge 51200 ] || continue
    total=$(( total + k ))
    printf '  %10s  %s\n' "$(human "$k")" "${p/#$HOME/~}"
  done
  if [ "$total" -gt 0 ]; then
    info "${B}Total: $(human "$total")${N}"
    [ "$total" -ge 1048576 ] && tip "Clear $(human "$total") of caches: memory-optimizer.sh clean --go (moves them to the Trash), then restart and empty the Trash."
  else
    ok "Caches are small."
  fi

  printf '\n  %sBig, but your call%s\n' "$B" "$N"
  local line path why
  for line in "${LOOK_AT[@]}"; do
    path="${line%%|*}"; why="${line#*|}"
    k="$(kb_of "$path")"
    [ "${k:-0}" -ge 1048576 ] || continue
    printf '  %10s  %s  %s%s%s\n' "$(human "$k")" "${path/#$HOME/~}" "$D" "$why" "$N"
  done

  # ── history snapshot
  mkdir -p "$STATE_DIR" 2>/dev/null
  [ -f "$HISTORY" ] || printf 'date\tunused_mb\tcompressed_mb\tswap_mb\tloginwindow_mb\tjetsam_7d\tdisk_free_gb\tuptime_days\n' > "$HISTORY"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$(date '+%Y-%m-%d %H:%M')" "$unused_mb" "$cmprs_mb" "$swap_used" "${lw_mb:-}" "$jet" "$free_gb" "$up_d" >> "$HISTORY"

  # ── what to do
  h "What to do, in order"
  if [ "${#TIPS[@]}" -eq 0 ]; then
    ok "Nothing urgent. This Mac looks healthy."
  else
    local i=1 t
    for t in "${TIPS[@]}"; do printf '  %s%d.%s %s\n' "$B" "$i" "$N" "$t"; i=$(( i + 1 )); done
  fi
  printf '\n  %sRead-only report: nothing was changed. History: %s%s\n' "$D" "${HISTORY/#$HOME/~}" "$N"
}

# ── clean ───────────────────────────────────────────────────────────────────
to_trash() { # move one item to the Trash (recoverable)
  if [ -x /usr/bin/trash ]; then
    /usr/bin/trash "$1" 2>/dev/null && return 0
  fi
  local dest="$HOME/.Trash/memory-optimizer-$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$dest" && mv "$1" "$dest/" 2>/dev/null
}

clean() {
  local go=0; [ "${1:-}" = "--go" ] && go=1
  printf '%sAmol'"'"'s Mac Memory Optimizer: clean%s %s\n' "$B" "$N" "$([ $go = 1 ] && echo '(moving to Trash)' || echo '(dry run)')"
  local total=0 moved=0 k p item
  for p in "${SAFE_CACHES[@]}"; do
    [ -d "$p" ] || continue
    k="$(kb_of "$p")"
    [ "${k:-0}" -ge 1024 ] || continue
    total=$(( total + k ))
    if [ "$go" = 1 ]; then
      # find, not a glob: a glob that matches nothing aborts under zsh and skips hidden files under bash
      find "$p" -mindepth 1 -maxdepth 1 -print0 2>/dev/null | while IFS= read -r -d '' item; do
        to_trash "$item" || printf '    %scould not move%s %s\n' "$Y" "$N" "${item/#$HOME/~}"
      done
      local left; left="$(kb_of "$p")"
      moved=$(( moved + k - ${left:-0} ))
      printf '  %s✓%s %10s  %s\n' "$G" "$N" "$(human $(( k - ${left:-0} )))" "${p/#$HOME/~}"
    else
      printf '  %10s  %s\n' "$(human "$k")" "${p/#$HOME/~}"
    fi
  done
  if [ "$total" -eq 0 ]; then ok "Nothing worth clearing."; return 0; fi
  if [ "$go" = 1 ]; then
    printf '\n  Moved %s%s%s to the Trash. Restart, then empty the Trash to get the space back.\n' "$B" "$(human "$moved")" "$N"
    printf '  %s(Apps that had a cache open keep writing to it until they restart.)%s\n' "$D" "$N"
  else
    printf '\n  %s%s%s can be cleared. Run:  %s clean --go\n' "$B" "$(human "$total")" "$N" "$0"
  fi
}

history_show() {
  [ -f "$HISTORY" ] || { echo "No history yet. Run a report first."; return 0; }
  column -t -s $'\t' "$HISTORY" | tail -30
}

TMPF="$(mktemp -t memopt)"; trap 'rm -f "$TMPF" "$TMPF".*' EXIT

case "${1:-report}" in
  report|--report|"") report ;;
  clean) shift; clean "${1:-}" ;;
  history) history_show ;;
  help|-h|--help) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//' ;;
  *) echo "Unknown command: $1 (try: report, clean, clean --go, history)"; exit 2 ;;
esac
