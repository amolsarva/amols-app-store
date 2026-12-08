# 🧠 Amol's Mac Memory Optimizer

Why does this Mac keep running out of RAM and disk? One command runs the whole investigation and ends
with a ranked to-do list. Then it clears the caches that are safe to clear.

```bash
./memory-optimizer.sh               # report (read-only)
./memory-optimizer.sh clean         # list safe caches and their sizes (dry run)
./memory-optimizer.sh clean --go    # move them to the Trash (recoverable)
./memory-optimizer.sh history       # past reports, to see if things improved
```

## What the report checks

- **The machine**: RAM, disk size, macOS version, and whether it's a **beta** build (betas leak memory
  and keep extra OS copies on disk).
- **Memory**: unused RAM, compressed memory, swap, load, uptime, and macOS's own free percentage.
- **The loginwindow leak**: flagged above 500 MB (normal is about 100 MB). A restart clears it.
- **Biggest apps by real footprint**, grouped by app (all of Chrome's helpers count as Chrome), including
  memory that's compressed, which `ps` and plain RSS hide. Flags AI apps and browsers when they hog RAM.
- **Out-of-memory kills** (JetsamEvent reports) and **background jobs macOS flagged for CPU** in the
  last 7 days: Apple Intelligence, Spotlight, Photos analysis and so on.
- **What's keeping the Mac awake.**
- **Disk**: free space, an oversized Preboot volume, a downloaded macOS update waiting to install,
  local snapshots, safe-to-clear caches, and big folders that need a human decision (Claude's VM, Notes,
  Messages, iPhone backups, simulators, Docker, Downloads, Trash).

Each report appends one line to `~/Library/Application Support/mac-memory-optimizer/history.tsv`.

## What `clean --go` touches

Only the *contents* of caches that apps rebuild on their own: iCloud (CloudKit), Google, ChatGPT/Codex,
Homebrew, pip, uv, npm, Yarn, Xcode DerivedData, Teams, Zoom, Spotify and a few more (the list is at
the top of the script). Everything goes to the **Trash**, so you can put it back. Restart, then empty
the Trash to get the space back: an app that had a cache open keeps writing to it until it restarts.

It never deletes permanently, never quits apps, and never needs sudo.

## Typical findings on an 8 GB Mac

1. Several AI apps + a browser use more than 8 GB → keep one of each open.
2. loginwindow leaked to 1-2 GB after a week or two → restart weekly.
3. Apple Intelligence keeps getting flagged for CPU → turn it off if you don't use it.
4. A macOS beta or a pending update holds 15-40 GB → install the update or leave the beta.

Requirements: macOS 13+. Plain bash, no Python, no installs.
