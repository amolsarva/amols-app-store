#!/bin/bash
# =============================================================================
#  iCloud Cold — move bulk out of iCloud into a cold folder, with proof.
#
#  Every subcommand is a DRY RUN unless you pass --go.
#  Nothing is ever rm'd: originals go to the macOS Trash, and only after the
#  cold copy's MD5 matches and a row is written to MANIFEST.tsv.
#
#  cold.sh status
#  cold.sh put [--pool NAME] [--pointer] [--keep] PATH...   copy to cold, verify, trash original
#      (put, docs-tier and screenshots skip iCloud-only files unless you add --download)
#  cold.sh get PATH                                         bring a file back (PATH or PATH.cold.txt)
#  cold.sh verify                                           re-hash the cold folder against the manifest
#  cold.sh docs-dedupe    [--root DIR] [--min-mb 1]         exact duplicates -> symlink to the kept copy
#  cold.sh docs-conflicts [--root DIR] [--min-mb 1]         iCloud conflict copies ("name 2.ext") -> cold
#  cold.sh docs-tier      [--root DIR] [--min-mb 5] [--days 180]   big old files -> cold + pointer
#  cold.sh screenshots    [--dir DIR] [--days 30]           old screenshots -> cold
#  cold.sh voice-export                                     copy Voice Memos audio + catalog (read-only)
#  cold.sh notes-export                                     copy Notes attachments + manifest (read-only)
#  cold.sh notes-hitlist  [--top 200]                       notes ranked by attachment size
#  cold.sh messages-report                                  how much Messages media is archived vs missing
#
#  Cold folder: $COLD_ROOT, else ~/.config/icloud-cold/config (COLD_ROOT=...), else ~/Cold.
#  Extra exclusions for docs-*: ~/.config/icloud-cold/exclude (one path glob per line).
#  Needs only what macOS ships: bash 3.2, find, stat, md5, sqlite3, perl, trash.
# =============================================================================
set -u
export LC_ALL=C

CONFIG_DIR="$HOME/.config/icloud-cold"
[ -f "$CONFIG_DIR/config" ] && . "$CONFIG_DIR/config"
COLD_ROOT="${COLD_ROOT:-$HOME/Cold}"
COLD_ROOT="${COLD_ROOT%/}"
MANIFEST="$COLD_ROOT/MANIFEST.tsv"
EXCLUDE_FILE="$CONFIG_DIR/exclude"
GO=0
DOWNLOAD=0
NOW=$(date +%s)
TODAY=$(date +%Y-%m-%d)

N_FILES=0; N_BYTES=0; N_SKIP=0; N_FAIL=0; N_EVICTED=0; N_GIT=0

say()  { printf '%s\n' "$*"; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
mb()   { awk -v b="$1" 'BEGIN{printf "%.1f MB", b/1000000}'; }
gb()   { awk -v b="$1" 'BEGIN{printf "%.2f GB", b/1000000000}'; }
mode() { [ "$GO" = 1 ] && echo "DONE" || echo "DRY RUN (add --go to act)"; }

summary() {  # summary <label>
  say ""
  say "SUMMARY $1: $(mode) | files=$N_FILES bytes=$N_BYTES ($(gb "$N_BYTES")) skipped=$N_SKIP failed=$N_FAIL"
  [ "$N_EVICTED" -eq 0 ] || say "  $N_EVICTED skipped because they are in iCloud only (not on this Mac). Add --download to fetch and include them."
  [ "$N_GIT" -eq 0 ] || say "  $N_GIT skipped because they are inside a git repository."
  [ "$N_FAIL" -eq 0 ] || exit 1
}

in_icloud() {  # true if the path is inside a folder iCloud syncs
  case "$1/" in
    "$HOME/Documents/"*|"$HOME/Desktop/"*|"$HOME/Library/Mobile Documents/"*) return 0;;
  esac
  return 1
}

need_cold_root() {
  in_icloud "$COLD_ROOT" && die "cold folder $COLD_ROOT is inside iCloud; pick a folder outside Documents/Desktop"
  if [ "$GO" = 1 ]; then
    mkdir -p "$COLD_ROOT" || die "cannot create $COLD_ROOT"
    [ -f "$MANIFEST" ] || printf 'date\tpool\tbytes\tmd5\toriginal\tcold\n' > "$MANIFEST"
  fi
}

# true if the file sits inside a git working tree (a symlink or pointer there would show up as a change)
in_git() { git -C "$(dirname "$1")" rev-parse --is-inside-work-tree >/dev/null 2>&1; }

abspath() { perl -MCwd -e 'print Cwd::abs_path($ARGV[0]) // ""' "$1"; }
relpath() { perl -MFile::Spec -e 'print File::Spec->abs2rel($ARGV[0], $ARGV[1])' "$1" "$2"; }

cold_path_for() {  # cold_path_for <pool> <abs original>
  case "$2" in
    "$HOME/"*) printf '%s/%s/%s' "$COLD_ROOT" "$1" "${2#"$HOME"/}";;
    *)         printf '%s/%s/_abs%s' "$COLD_ROOT" "$1" "$2";;
  esac
}

# put_file <pool> <pointer 0|1> <keep 0|1> <abs path>
put_file() {
  local pool="$1" pointer="$2" keep="$3" src="$4" st size blocks dst h1 h2
  case "$src" in *$'\t'*|*$'\n'*) say "SKIP (tab/newline in name): $src"; N_SKIP=$((N_SKIP+1)); return 0;; esac
  [ -L "$src" ] && { N_SKIP=$((N_SKIP+1)); return 0; }
  [ -f "$src" ] || { say "SKIP (not a file): $src"; N_SKIP=$((N_SKIP+1)); return 0; }
  st=$(stat -f '%z %b' "$src") || { N_FAIL=$((N_FAIL+1)); return 0; }
  size=${st% *}; blocks=${st#* }
  if [ "$size" -gt 0 ] && [ "$blocks" -eq 0 ] && [ "$DOWNLOAD" != 1 ]; then
    N_SKIP=$((N_SKIP+1)); N_EVICTED=$((N_EVICTED+1)); return 0   # reading it would download it
  fi
  dst=$(cold_path_for "$pool" "$src")
  if [ "$GO" != 1 ]; then
    printf 'WOULD  %10s  %s\n' "$(mb "$size")" "$src"
    N_FILES=$((N_FILES+1)); N_BYTES=$((N_BYTES+size)); return 0
  fi
  mkdir -p "$(dirname "$dst")" || { N_FAIL=$((N_FAIL+1)); return 0; }
  h1=$(md5 -q "$src") || { say "FAIL (cannot read): $src"; N_FAIL=$((N_FAIL+1)); return 0; }
  if [ -e "$dst" ]; then
    h2=$(md5 -q "$dst")
    if [ "$h1" != "$h2" ]; then dst="$dst.$TODAY-$h1"; fi
  fi
  if [ ! -e "$dst" ]; then
    cp -cp "$src" "$dst" 2>/dev/null || cp -p "$src" "$dst" || { say "FAIL (copy): $src"; N_FAIL=$((N_FAIL+1)); return 0; }
  fi
  h2=$(md5 -q "$dst")
  if [ "$h1" != "$h2" ]; then
    say "FAIL (checksum mismatch, original untouched): $src"; N_FAIL=$((N_FAIL+1)); return 0
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$TODAY" "$pool" "$size" "$h1" "$src" "$dst" >> "$MANIFEST"
  if [ "$keep" != 1 ]; then
    if ! /usr/bin/trash "$src" 2>/dev/null; then
      say "FAIL (copied and verified, but could not trash): $src"; N_FAIL=$((N_FAIL+1)); return 0
    fi
    if [ "$pointer" = 1 ]; then
      {
        echo "This file was moved to cold storage on $TODAY to free iCloud space."
        echo "original: $src"
        echo "cold:     $dst"
        echo "bytes:    $size"
        echo "md5:      $h1"
        echo "restore:  cold.sh get \"$src\" --go"
      } > "$src.cold.txt"
    fi
  fi
  printf 'OK     %10s  %s\n' "$(mb "$size")" "$src"
  N_FILES=$((N_FILES+1)); N_BYTES=$((N_BYTES+size))
}

# Folders and file types no docs-* command touches.
find_prunes() {  # prints find arguments, one per line (read with a while loop)
  local g
  for g in '*/.git/*' '*/.git-*/*' '*/node_modules/*' '*/.Trash/*' '*/utils and keys/*' \
           '*.pages/*' '*.numbers/*' '*.key/*' '*.app/*' '*.photoslibrary/*' '*.rtfd/*' \
           '*.band/*' '*.bundle/*' '*.cold.txt' '*.pem' '.DS_Store'; do
    printf '%s\n' "$g"
  done
  if [ -f "$EXCLUDE_FILE" ]; then
    grep -v '^[[:space:]]*#' "$EXCLUDE_FILE" | grep -v '^[[:space:]]*$' | sed "s#^~#$HOME#"
  fi
}

# list_files <root> <min bytes>  ->  NUL-separated paths
list_files() {
  local root="$1" min="$2" args=() g
  while IFS= read -r g; do args+=( -not -path "$g" ); done < <(find_prunes)
  find "$root" -type f -size +"$((min-1))"c "${args[@]}" -print0 2>/dev/null
}

# ----------------------------------------------------------------------------
cmd_status() {
  say "cold folder : $COLD_ROOT $( [ -d "$COLD_ROOT" ] && echo '(exists)' || echo '(not created yet)')"
  in_icloud "$COLD_ROOT" && say "  WARNING: this folder is inside iCloud"
  if [ -f "$MANIFEST" ]; then
    awk -F'\t' 'NR>1{n[$2]++; b[$2]+=$3; N++; B+=$3}
      END{for(p in n) printf "  %-14s %6d files  %8.2f GB\n", p, n[p], b[p]/1e9;
          printf "  %-14s %6d files  %8.2f GB\n", "TOTAL", N, B/1e9}' "$MANIFEST"
  else
    say "  manifest    : none yet"
  fi
  say "disk free   : $(df -h "$HOME" | awk 'NR==2{print $4}')"
  if command -v brctl >/dev/null 2>&1; then say "iCloud      : $(brctl quota 2>/dev/null | head -1)"; fi
  if [ -f "$EXCLUDE_FILE" ]; then say "exclusions  : $EXCLUDE_FILE"; fi
  return 0
}

cmd_put() {
  local pool="manual" pointer=0 keep=0 paths=() p a
  while [ $# -gt 0 ]; do
    case "$1" in
      --pool) pool="$2"; shift 2;;
      --pointer) pointer=1; shift;;
      --keep) keep=1; shift;;
      --download) DOWNLOAD=1; shift;;
      --go) GO=1; shift;;
      *) paths+=("$1"); shift;;
    esac
  done
  [ ${#paths[@]} -gt 0 ] || die "put: give at least one file or folder"
  need_cold_root
  for p in "${paths[@]}"; do
    a=$(abspath "$p"); [ -n "$a" ] && [ -e "$a" ] || { say "SKIP (missing): $p"; N_SKIP=$((N_SKIP+1)); continue; }
    if [ -d "$a" ]; then
      while IFS= read -r -d '' f; do put_file "$pool" "$pointer" "$keep" "$f"; done \
        < <(find "$a" -type f -not -name .DS_Store -print0)
      # remove the now-empty folder tree (only empty dirs and .DS_Store are touched)
      if [ "$GO" = 1 ] && [ "$keep" != 1 ] && [ "$N_FAIL" -eq 0 ]; then
        find "$a" -name .DS_Store -delete 2>/dev/null
        find "$a" -depth -type d -empty -delete 2>/dev/null
      fi
    else
      put_file "$pool" "$pointer" "$keep" "$a"
    fi
  done
  summary "put ($pool)"
}

cmd_get() {
  local target="" row cold h orig
  while [ $# -gt 0 ]; do case "$1" in --go) GO=1; shift;; *) target="$1"; shift;; esac; done
  [ -n "$target" ] || die "get: give the original path or its .cold.txt pointer"
  target="${target%.cold.txt}"
  case "$target" in /*) orig="$target";; *) orig="$PWD/$target";; esac
  [ -f "$MANIFEST" ] || die "no manifest at $MANIFEST"
  row=$(awk -F'\t' -v o="$orig" '$5==o{r=$0} END{print r}' "$MANIFEST")
  [ -n "$row" ] || die "not in the manifest: $orig"
  cold=$(printf '%s' "$row" | cut -f6); h=$(printf '%s' "$row" | cut -f4)
  [ -f "$cold" ] || die "cold copy is missing: $cold"
  if [ "$GO" != 1 ]; then say "WOULD restore $cold -> $orig"; return 0; fi
  [ -e "$orig" ] && die "something already exists at $orig"
  mkdir -p "$(dirname "$orig")"
  cp -cp "$cold" "$orig" 2>/dev/null || cp -p "$cold" "$orig" || die "copy failed"
  [ "$(md5 -q "$orig")" = "$h" ] || die "checksum mismatch after restore: $orig"
  [ -f "$orig.cold.txt" ] && /usr/bin/trash "$orig.cold.txt" 2>/dev/null
  say "OK restored $orig (the cold copy stays in place)"
}

cmd_verify() {
  [ -f "$MANIFEST" ] || die "no manifest at $MANIFEST"
  local ok=0 bad=0 missing=0 line cold h
  while IFS= read -r line; do
    cold=$(printf '%s' "$line" | cut -f6); h=$(printf '%s' "$line" | cut -f4)
    if [ ! -f "$cold" ]; then say "MISSING  $cold"; missing=$((missing+1))
    elif [ "$(md5 -q "$cold")" != "$h" ]; then say "CORRUPT  $cold"; bad=$((bad+1))
    else ok=$((ok+1)); fi
  done < <(tail -n +2 "$MANIFEST")
  say "SUMMARY verify: ok=$ok missing=$missing corrupt=$bad"
  [ $((missing+bad)) -eq 0 ] || exit 1
}

cmd_docs_tier() {
  local root="$HOME/Documents" minmb=5 days=180 f st m b blocks size age
  while [ $# -gt 0 ]; do
    case "$1" in --root) root="$2"; shift 2;; --min-mb) minmb="$2"; shift 2;;
      --days) days="$2"; shift 2;; --download) DOWNLOAD=1; shift;; --go) GO=1; shift;; *) die "docs-tier: unknown option $1";; esac
  done
  need_cold_root
  say "docs-tier: files >= ${minmb} MB, untouched >= ${days} days, under $root"
  while IFS= read -r -d '' f; do
    case "$f" in *.sqlite|*.sqlite3|*.db|*.db-wal|*.db-shm) N_SKIP=$((N_SKIP+1)); continue;; esac
    st=$(stat -f '%m %B' "$f") || continue
    m=${st% *}; b=${st#* }; [ "$b" -gt "$m" ] && m=$b
    age=$(( (NOW - m) / 86400 ))
    [ "$age" -ge "$days" ] || continue
    if in_git "$f"; then N_SKIP=$((N_SKIP+1)); N_GIT=$((N_GIT+1)); continue; fi
    put_file docs 1 0 "$f"
  done < <(list_files "$root" $((minmb*1000000)))
  summary "docs-tier"
}

cmd_docs_conflicts() {
  local root="$HOME/Documents" minmb=1 f base
  while [ $# -gt 0 ]; do
    case "$1" in --root) root="$2"; shift 2;; --min-mb) minmb="$2"; shift 2;;
      --go) GO=1; shift;; *) die "docs-conflicts: unknown option $1";; esac
  done
  need_cold_root
  say "docs-conflicts: 'name N.ext' beside a same-or-newer 'name.ext', >= ${minmb} MB, under $root"
  while IFS= read -r -d '' f; do
    base=$(printf '%s' "$f" | perl -pe 's/ \d{1,2}(\.[^.\/]+)$/$1/')
    [ "$base" != "$f" ] && [ -f "$base" ] || continue
    [ "$(stat -f %m "$base")" -ge "$(stat -f %m "$f")" ] || continue
    put_file conflicts 0 0 "$f"
  done < <(list_files "$root" $((minmb*1000000)))
  summary "docs-conflicts"
}

cmd_docs_dedupe() {
  local root="$HOME/Documents" minmb=1 tmp
  while [ $# -gt 0 ]; do
    case "$1" in --root) root="$2"; shift 2;; --min-mb) minmb="$2"; shift 2;;
      --go) GO=1; shift;; *) die "docs-dedupe: unknown option $1";; esac
  done
  need_cold_root
  tmp=$(mktemp -d "${TMPDIR:-/tmp}/icloud-cold.XXXXXX") || die "mktemp failed"
  say "docs-dedupe: exact duplicates >= ${minmb} MB under $root (hashing only files that share a size)"
  # size <tab> blocks <tab> path ; drop files not downloaded
  list_files "$root" $((minmb*1000000)) | xargs -0 stat -f '%z%t%b%t%N' 2>/dev/null \
    | awk -F'\t' '$2>0 && $3 !~ /\n/' > "$tmp/all.tsv"
  awk -F'\t' 'NR==FNR{c[$1]++; next} c[$1]>1{print $3}' "$tmp/all.tsv" "$tmp/all.tsv" > "$tmp/cand.txt"
  : > "$tmp/hash.tsv"
  while IFS= read -r f; do
    printf '%s\t%s\t%s\n' "$(md5 -q "$f" 2>/dev/null)" "$(stat -f %z "$f")" "$f" >> "$tmp/hash.tsv"
  done < "$tmp/cand.txt"
  # keep the shortest path in each group (ties: alphabetical); emit: bytes <tab> md5 <tab> dupe <tab> kept
  awk -F'\t' '$1!=""{print length($3) "\t" $0}' "$tmp/hash.tsv" | sort -t$'\t' -k2,2 -k1,1n -k4,4 \
    | awk -F'\t' '{ if ($2!=h) { h=$2; keep=$4 } else print $3 "\t" $2 "\t" $4 "\t" keep }' > "$tmp/dupes.tsv"
  local bytes h dupe kept rel
  while IFS=$'\t' read -r bytes h dupe kept; do
    if in_git "$dupe"; then N_SKIP=$((N_SKIP+1)); N_GIT=$((N_GIT+1)); continue; fi
    if [ "$GO" != 1 ]; then
      printf 'WOULD  %10s  %s\n                    = %s\n' "$(mb "$bytes")" "$dupe" "$kept"
      N_FILES=$((N_FILES+1)); N_BYTES=$((N_BYTES+bytes)); continue
    fi
    # re-check right before acting: both still there and still identical
    if [ ! -f "$kept" ] || [ -L "$kept" ] || [ "$(md5 -q "$kept")" != "$h" ] || [ "$(md5 -q "$dupe")" != "$h" ]; then
      say "SKIP (changed since scan): $dupe"; N_SKIP=$((N_SKIP+1)); continue
    fi
    if ! /usr/bin/trash "$dupe" 2>/dev/null; then say "FAIL (trash): $dupe"; N_FAIL=$((N_FAIL+1)); continue; fi
    rel=$(relpath "$kept" "$(dirname "$dupe")")
    ln -s "$rel" "$dupe" || { say "FAIL (symlink): $dupe"; N_FAIL=$((N_FAIL+1)); continue; }
    printf '%s\t%s\t%s\t%s\t%s\n' "$TODAY" "$bytes" "$h" "$dupe" "$kept" >> "$COLD_ROOT/DEDUPE-LOG.tsv"
    printf 'OK     %10s  %s -> %s\n' "$(mb "$bytes")" "$dupe" "$rel"
    N_FILES=$((N_FILES+1)); N_BYTES=$((N_BYTES+bytes))
  done < "$tmp/dupes.tsv"
  rm -rf "$tmp"
  summary "docs-dedupe"
}

cmd_screenshots() {
  local dir="$HOME/Desktop/Screenshots" days=30 f
  while [ $# -gt 0 ]; do
    case "$1" in --dir) dir="$2"; shift 2;; --days) days="$2"; shift 2;;
      --download) DOWNLOAD=1; shift;; --go) GO=1; shift;; *) die "screenshots: unknown option $1";; esac
  done
  [ -d "$dir" ] || die "no such folder: $dir"
  need_cold_root
  say "screenshots: files older than ${days} days in $dir"
  while IFS= read -r -d '' f; do put_file screenshots 0 0 "$f"; done \
    < <(find "$dir" -type f -mtime +"$days" -not -name .DS_Store -print0)
  summary "screenshots"
}

# clone_tree <src dir> <dst dir>: incremental copy, never overwrites, prints "files bytes" of src
tree_stats() { find "$1" -type f -print0 2>/dev/null | xargs -0 stat -f %z 2>/dev/null | awk '{n++; b+=$1} END{printf "%d %d", n, b}'; }

cmd_voice_export() {
  while [ $# -gt 0 ]; do case "$1" in --go) GO=1; shift;; *) die "voice-export: unknown option $1";; esac; done
  local rec="$HOME/Library/Group Containers/group.com.apple.VoiceMemos.shared/Recordings"
  local db="$rec/CloudRecordings.db" out="$COLD_ROOT/voice-memos" rows present=0 p src
  [ -r "$db" ] || die "cannot read the Voice Memos library (grant Full Disk Access to this terminal): $db"
  need_cold_root
  rows=$(sqlite3 "file:$db?mode=ro" "select count(*) from ZCLOUDRECORDING") || die "cannot query $db"
  [ "$GO" = 1 ] && mkdir -p "$out/audio"
  while IFS= read -r p; do
    src="$rec/$p"; case "$p" in /*) src="$p";; esac
    [ -f "$src" ] && [ "$(stat -f %b "$src")" -gt 0 ] || continue
    present=$((present+1))
    N_FILES=$((N_FILES+1)); N_BYTES=$((N_BYTES+$(stat -f %z "$src")))
    if [ "$GO" = 1 ]; then
      if [ -d "$src" ]; then cp -cRpn "$src" "$out/audio/" 2>/dev/null || cp -Rpn "$src" "$out/audio/"
      else cp -cpn "$src" "$out/audio/" 2>/dev/null || cp -pn "$src" "$out/audio/"; fi
      [ -e "$out/audio/$(basename "$src")" ] || { say "FAIL (copy): $src"; N_FAIL=$((N_FAIL+1)); }
    fi
  done < <(sqlite3 "file:$db?mode=ro" "select ZPATH from ZCLOUDRECORDING where ZPATH is not null")
  if [ "$GO" = 1 ]; then
    sqlite3 -header -separator $'\t' "file:$db?mode=ro" \
      "select datetime(ZDATE+978307200,'unixepoch','localtime') as recorded, round(ZDURATION) as seconds,
              replace(coalesce(ZCUSTOMLABEL,ZENCRYPTEDTITLE,''),char(9),' ') as title, ZPATH as file
       from ZCLOUDRECORDING order by ZDATE" > "$out/catalog.tsv"
  fi
  say "recordings in library: $rows | audio present on this Mac: $present"
  if [ "$present" -lt "$rows" ]; then
    say "NOT READY: $((rows-present)) recordings are not downloaded. Open Voice Memos, let them download, run again."
    summary "voice-export"; exit 2
  fi
  say "READY: every recording is in $out (safe to delete them in Voice Memos once this says DONE)."
  summary "voice-export"
}

cmd_notes_export() {
  while [ $# -gt 0 ]; do case "$1" in --go) GO=1; shift;; *) die "notes-export: unknown option $1";; esac; done
  local base="$HOME/Library/Group Containers/group.com.apple.notes" out="$COLD_ROOT/notes" acct sub s d
  local db="$base/NoteStore.sqlite"
  [ -r "$db" ] || die "cannot read the Notes library (grant Full Disk Access to this terminal): $db"
  need_cold_root
  for acct in "$base"/Accounts/*/; do
    for sub in Media FallbackPDFs; do
      [ -d "$acct$sub" ] || continue
      s=$(tree_stats "$acct$sub")
      N_FILES=$((N_FILES+${s% *})); N_BYTES=$((N_BYTES+${s#* }))
      if [ "$GO" = 1 ]; then
        mkdir -p "$out/$(basename "$acct")"
        cp -cRpn "$acct$sub" "$out/$(basename "$acct")/" 2>/dev/null || cp -Rpn "$acct$sub" "$out/$(basename "$acct")/"
        d=$(tree_stats "$out/$(basename "$acct")/$sub")
        if [ "${d% *}" -lt "${s% *}" ] || [ "${d#* }" -lt "${s#* }" ]; then
          say "FAIL: $sub copy is smaller than the source (source: $s, copy: $d)"; N_FAIL=$((N_FAIL+1))
        else
          say "OK   $sub: ${s% *} files, $(gb "${s#* }")"
        fi
      else
        say "WOULD copy $sub: ${s% *} files, $(gb "${s#* }")"
      fi
    done
  done
  if [ "$GO" = 1 ]; then
    sqlite3 -header -separator $'\t' "file:$db?mode=ro" \
      "select n.ZIDENTIFIER as note_id, replace(coalesce(n.ZTITLE1,''),char(9),' ') as note_title,
              replace(coalesce(f.ZTITLE2,''),char(9),' ') as folder, a.ZTYPEUTI as type, a.ZFILESIZE as bytes,
              datetime(a.ZCREATIONDATE+978307200,'unixepoch','localtime') as created,
              a.ZIDENTIFIER as attachment_id, m.ZIDENTIFIER as media_dir, coalesce(m.ZFILENAME,'') as filename
       from ZICCLOUDSYNCINGOBJECT a
       left join ZICCLOUDSYNCINGOBJECT m on a.ZMEDIA=m.Z_PK
       left join ZICCLOUDSYNCINGOBJECT n on a.ZNOTE=n.Z_PK
       left join ZICCLOUDSYNCINGOBJECT f on n.ZFOLDER=f.Z_PK
       where a.ZTYPEUTI is not null order by a.ZFILESIZE desc" > "$out/manifest.tsv"
    say "manifest: $out/manifest.tsv (media file = <account>/Media/<media_dir>/…/<filename>; scans = FallbackPDFs/<attachment_id>)"
  fi
  summary "notes-export"
}

cmd_notes_hitlist() {
  local top=200
  while [ $# -gt 0 ]; do case "$1" in --top) top="$2"; shift 2;; --go) GO=1; shift;; *) die "notes-hitlist: unknown option $1";; esac; done
  local db="$HOME/Library/Group Containers/group.com.apple.notes/NoteStore.sqlite" out="$COLD_ROOT/notes/hitlist.tsv"
  [ -r "$db" ] || die "cannot read the Notes library: $db"
  local q="select row_number() over (order by sum(a.ZFILESIZE) desc) as rank, round(sum(a.ZFILESIZE)/1e6,1) as mb,
                  count(*) as attachments, replace(coalesce(f.ZTITLE2,''),char(9),' ') as folder,
                  replace(coalesce(n.ZTITLE1,''),char(9),' ') as note_title,
                  group_concat(distinct a.ZTYPEUTI) as types
           from ZICCLOUDSYNCINGOBJECT a join ZICCLOUDSYNCINGOBJECT n on a.ZNOTE=n.Z_PK
           left join ZICCLOUDSYNCINGOBJECT f on n.ZFOLDER=f.Z_PK
           where a.ZTYPEUTI is not null and a.ZFILESIZE>0 group by a.ZNOTE order by sum(a.ZFILESIZE) desc limit $top"
  if [ "$GO" = 1 ]; then
    need_cold_root; mkdir -p "$COLD_ROOT/notes"
    sqlite3 -header -separator $'\t' "file:$db?mode=ro" "$q" > "$out" || die "query failed"
    say "wrote $out"
  fi
  sqlite3 "file:$db?mode=ro" "select 'top $top notes: ' || count(*) || ' notes, ' || round(sum(mb)) || ' MB of attachments' from (select sum(a.ZFILESIZE)/1e6 as mb from ZICCLOUDSYNCINGOBJECT a where a.ZTYPEUTI is not null and a.ZNOTE is not null and a.ZFILESIZE>0 group by a.ZNOTE order by 1 desc limit $top)"
  say "$(mode)"
}

cmd_messages_report() {
  local chat="$HOME/Library/Messages/chat.db"
  local arch="${IMESSAGE_SYNC_ARCHIVE:-$HOME/Documents/root/imessage-backups/archive}/messages.db"
  if [ -r "$chat" ]; then
    say "Messages app (chat.db):"
    sqlite3 "file:$chat?mode=ro" "select '  attachments: ' || count(*) || ', ' || round(sum(total_bytes)/1e9,2) || ' GB' from attachment;
      select '  older than 1 year: ' || count(*) || ', ' || round(coalesce(sum(total_bytes),0)/1e9,2) || ' GB' from attachment
        where created_date+978307200 < cast(strftime('%s','now','-365 days') as integer);
      select '  5 MB or larger: ' || count(*) || ', ' || round(coalesce(sum(total_bytes),0)/1e9,2) || ' GB' from attachment where total_bytes>=5000000;"
  else
    say "Messages app: cannot read $chat (needs Full Disk Access)"
  fi
  if [ -r "$arch" ]; then
    say "imessage-sync archive ($arch):"
    sqlite3 "file:$arch?mode=ro&immutable=1" "select '  ' || status || ': ' || count(*) || ' files, ' || round(coalesce(sum(bytes),0)/1e9,2) || ' GB' from attachments group by status"
  else
    say "imessage-sync archive: not found at $arch (set IMESSAGE_SYNC_ARCHIVE)"
  fi
}

usage() { sed -n '2,29p' "$0" | sed 's/^# \{0,1\}//'; }

cmd="${1:-help}"; [ $# -gt 0 ] && shift
case "$cmd" in
  status)          cmd_status "$@";;
  put)             cmd_put "$@";;
  get)             cmd_get "$@";;
  verify)          cmd_verify "$@";;
  docs-tier)       cmd_docs_tier "$@";;
  docs-conflicts)  cmd_docs_conflicts "$@";;
  docs-dedupe)     cmd_docs_dedupe "$@";;
  screenshots)     cmd_screenshots "$@";;
  voice-export)    cmd_voice_export "$@";;
  notes-export)    cmd_notes_export "$@";;
  notes-hitlist)   cmd_notes_hitlist "$@";;
  messages-report) cmd_messages_report "$@";;
  help|-h|--help)  usage;;
  *)               usage; exit 1;;
esac
