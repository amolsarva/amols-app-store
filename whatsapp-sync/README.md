# 💬 WhatsApp Sync

**Your WhatsApp history as a folder people and AIs can read: Markdown per person per month, a page
per day, every photo and PDF, and a searchable database.** The WhatsApp twin of
[iMessage Sync](../imessage-sync/).

WhatsApp keeps your history on your phone and lets other devices see only part of it. So this tool
has four ways in, from easiest to most complete, and merges them all into one never-forget archive
(each message stored once, keyed by WhatsApp's own message id):

| Plan | Command | Gets you | Needs |
|---|---|---|---|
| **A** WhatsApp for Mac | `run.sh` | What the phone synced to the Mac app, then everything new from then on | WhatsApp for Mac, linked |
| **B** iPhone backup | `run.sh iphone` (or `run.sh iphone-backup` to make one) | **The full history**, with media | A Finder/iTunes backup, or a cable + `idevicebackup2`; the password if the backup is encrypted |
| **C** Linked device | `run.sh web` | Whatever history the phone sends a new desktop link (recent months), plus media with `--media` | Scan a QR once |
| **D** Chat exports | `run.sh import <zip/txt/folder>` | One chat at a time, any phone, any language | Phone ▸ chat ▸ ⋯ ▸ Export Chat |

Run any of them on either Mac. Each Mac writes what it found to `_sync/drops/<Mac>.db` in the archive;
the *primary* Mac (first to run, or `run.sh take-over`) merges every drop and writes the folder.


**Read it like a chat app:** `run.sh view` opens your WhatsApp archive in the message viewer it shares with
[iMessage Sync](../imessage-sync/): one page for both, together or one at a time, with search across them.
The two archives and their syncs stay separate; only the reading page is common.


**WhatsApp has to be open to receive messages.** The Mac app downloads nothing while it's closed, so when a sync
finds it closed it opens it hidden in the background, waits for it to catch up, then reads it. It stays open.
To turn that off, set `"open_whatsapp": false` in `archive/_sync/config.json`.

## Set up (one line)

```bash
bash ~/Documents/root/mac-scripts/whatsapp-sync/run.sh setup
```

Installs the optional pieces: `idevicebackup2` (Homebrew `libimobiledevice`), the encrypted-backup
decrypter (`iphone_backup_decrypt`, in a python-guard venv outside iCloud), the WhatsApp Web runtime
(Node, Baileys, outside iCloud) and the every-3-hours Plan A job with its Full Disk Access helper
(`~/Applications/WhatsApp Sync.app`, or `/Applications` if you move it there and run `run.sh install` again; grant it once in System Settings, `run.sh grant` helps).

## Easiest: the menu

Double-click `menu.command` (or Backstage ▸ **WhatsApp sync** ▸ Launch). It opens in Terminal with every
plan, search and doctor, so anything that needs you (a QR code, a backup password, a file) can ask.
Plan B (iPhone) and Plan C (QR link) are options b and c in the menu.

## Commands

| `run.sh …` | Does |
|---|---|
| *(nothing)* / `now` | Plan A now |
| `iphone [--list] [--backup-dir DIR] [--no-media]` | Plan B from the newest backup in `~/Library/Application Support/MobileSync/Backup` or DIR (also a folder of backups, e.g. an external drive) |
| `iphone-backup [DIR]` | Make/refresh an iPhone backup with `idevicebackup2` (default DIR outside iCloud), then Plan B |
| `web [--media] [--no-full] [--idle S] [--max MIN]` | Plan C: link (QR), capture history until the phone goes quiet, import |
| `web-import`, `web-logout` | Re-import captured history; forget the linked session |
| `import FILES… [--me "My Name"]` | Plan D |
| `search WORDS` | Full-text search |
| `status`, `doctor`, `open`, `render`, `take-over` | Health, checks, open INDEX.md, re-render, make this Mac primary |
| `install`, `uninstall`, `grant` | The scheduled Plan A job and its permission |

## Google Drive copy (compact)

After each scheduled run the primary Mac refreshes a slim copy and uploads only what changed (never deletes)
to **My Drive › ChatGPT resources › whatsapp-archive**, next to the iMessage archive, where AIs reach it
through the Drive connector. It keeps all text (`messages.db`, Markdown), photos shrunk to 1280 px, PDFs,
documents and voice notes; videos and stickers stay on the Mac (about 145 MB instead of 300 MB in Dec 2026).

How it gets there: if **Google Drive for desktop** is signed in on the Mac, the copy goes into its My Drive
folder and the app uploads it (preferred: no tokens to expire). Otherwise it uses an rclone remote named
`gdrive:`. One time per Mac: `run.sh drive-setup` (opens Google Drive for desktop to sign in; `run.sh
drive-setup rclone` for the rclone route, whose shared Google sign-in is rate-limited and being retired). Then
`run.sh drive` any time; `run.sh doctor` shows the route and the last upload. Change what goes in
`archive/_sync/config.json` → `"drive"` (e.g. `"videos": true`, `"photo_max_px": 0`, `"folder": "Some/Folder"`,
`"enabled": false`).

## Keeping it current without the phone

Plan A **is** the diff: every 3 hours the job copies WhatsApp for Mac's database (seconds), adds only messages
it hasn't seen, rewrites only changed files, then refreshes Drive. Plan B (iPhone backup) is a one-time
catch-up for history the Mac app never had. Keep WhatsApp for Mac linked; WhatsApp unlinks devices whose phone
has been offline for about two weeks.

## Where things go

- Archive: `~/Documents/root/whatsapp-backups/archive/` (override: `WHATSAPP_SYNC_ARCHIVE`). Its own
  `README.md` explains the layout for AIs.
- Live database: `~/Library/Application Support/whatsapp-sync/archive.db` (local disk, one writer).
- Web session, history captures, node modules, iPhone backups made by `iphone-backup`: under
  `~/Library/Application Support/whatsapp-sync/` (never iCloud).

## Good to know

- **Read-only everywhere.** It copies WhatsApp's database before reading; it never sends, deletes or
  marks anything read. The Plan C link shows on your phone under Linked Devices as "Mac OS"; remove it there any time.
- **Plan C and full history:** asking WhatsApp for a *full* sync was refused by WhatsApp's servers
  (Nov 2026, Baileys 6.7.24), so it falls back to the standard desktop sync. For everything, use Plan B.
- **Encrypted iPhone backups** (the default when "Encrypt local backup" is on, and the only kind that
  includes some app data) need the backup password; the tool asks for it in the terminal and never stores it.
- Python: standard library only for A, C, D; B-encrypted uses the python-guard venv. Python 3.9+.
- Tests: `python3 -m unittest discover -s tests` (synthetic data for all four plans).
