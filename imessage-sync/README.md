# 🌙 iMessage Sync

**Every night, your whole iMessage history becomes a tidy folder that people and AIs can read.**

Messages keeps your texts in a private database that no other app can open, and it quietly
offloads old photos to iCloud. iMessage Sync copies everything out every night:

- **Every conversation, forever.** It adds new messages and never deletes old ones, so you can
  clean up Messages (see [imessage-cleanup](../imessage-cleanup/)) without losing the record.
- **Readable by AIs.** One Markdown file per person per month, one file per day across all chats,
  an `INDEX.md`, and a searchable SQLite database. Point Claude, ChatGPT or any agent at the folder.
- **Attachments sorted and shrunk.** Photos → JPEG (≤2048 px), videos → 720p MP4, voice notes → M4A,
  PDFs and documents kept as is, all filed by type and month (`media/photos/2026/2026-09/…`) so you
  can move old years to a drive.
- **Heals itself.** It checks hourly and runs overnight. If the Mac was asleep, it catches up. After
  a failure it backs off and retries (1h, 2h, 4h, 8h). Offloaded attachments are retried for weeks.
  Real problems (like a missing permission) send a notification that says what to do. If iCloud briefly locks the job's own source files, the self-update step skips and retries next hour instead of looping, and `job.log` rotates at 5 MB.
- **A dashboard and a doctor.** `status.html` shows every run, stage by stage. `run.sh doctor`
  checks permissions, disk space, the job and the primary Mac, and prints the fix for anything wrong.
- **Read it like a chat app.** `run.sh view` (or **Browse messages** on the dashboard) opens your archive
  as conversations in the browser: search every message, jump to a date, see photos and videos.
- **Hooks for your own projects.** After each run it can rebuild a per-person export and run your
  scripts (for example a website or a story built from one conversation), only when there's something new.

## Install (about 2 minutes)

```bash
bash imessage-sync/run.sh install
```

Then do the one thing only you can do: **System Settings → Privacy & Security → Full Disk Access →
+ → `~/Applications/iMessage Sync.app`** (or `/Applications/iMessage Sync.app` if you moved it there). Check with `bash imessage-sync/run.sh doctor`, then
start the first full run with `bash imessage-sync/run.sh now --media-budget 0`. That run can take
a while if you have years of photos. Nightly runs are time-boxed to 40 minutes of media work.

## Commands

| `run.sh …` | Does |
|---|---|
| `now` | Run immediately (through the nightly job, so it has its permission) and show live output |
| `view` | Browse and search the archive as chats in your browser |
| `status` | One-screen summary: last run, errors and fixes, counts, media queue |
| `doctor` | Checks everything and explains fixes |
| `open` | Opens the dashboard |
| `retry-media` | Re-queues attachments that gave up (after you've downloaded them in Messages) |
| `take-over` | Makes this Mac the one that archives (only one Mac should) |
| `contribute` | On a Mac that isn't the primary: sends the primary the messages (and photos) only this Mac still has. `--dry-run` just counts them |
| `install` / `uninstall` | Adds or removes the nightly job |

## Where things go

- Archive (default): `~/Documents/root/imessage-backups/archive/`. Override with `IMESSAGE_SYNC_ARCHIVE`.
  The folder's own `README.md` explains the layout for AIs.
- Live database: `~/Library/Application Support/imessage-sync/archive.db` (local disk, one writer).
  A copy is published to the archive folder as `messages.db` after every run.
- Settings: `archive/_sync/config.json`. Per-person pipelines look like this:

```json
"pipelines": [{
  "name": "partner", "alias_person": "partner",
  "export_dir": "partner_archive", "db_name": "chat_partner.db",
  "commands": [["{python}", "pipeline/run.py", "--stage1", "--skip-compact"],
               ["{python}", "pipeline/run.py", "--stage2"]],
  "timeout_minutes": 60
}]
```

Paths are relative to the archive's parent folder. `{python}` is the Python running the sync.

Optional, per archive (not in this repo):
- `_sync/icloud_paths.txt`: extra folders (one per line, `~` allowed) the job runs `brctl download` on
  before each sync; the archive's parent folder is always included.
- `_sync/post_run.py`: a hook the job runs after every sync with `SYNC_RC`, `BRCTL_STATUS`,
  `IMESSAGE_SYNC_SCRIPT` and `IMESSAGE_SYNC_ARCHIVE` set. Its failures are logged and ignored.

## When another Mac has messages the archive lacks

Only the primary Mac writes the archive, so history that exists only in another Mac's Messages app is missed.
**Your Macs** in the viewer shows such a gap. On that Mac, run `run.sh contribute`: it leaves the missing messages
in `_sync/drops/<Mac>.db`, and the primary adds them on its next run, once, without changing anything already
archived. Before it does, it saves the archive as it was in `~/Library/Application Support/imessage-sync/archive-before-<Mac>.db`.
Added messages are marked `mac:<Mac>` in the `source` column.

## The message viewer

It also shows the [WhatsApp Sync](../whatsapp-sync/) archive when there is one: both lists together, or one app
at a time. The archives stay separate; only this page is shared.

One fixed page (`viewer.html`) and a small read-only server (`imessage_viewer.py`, standard library only)
that reads the archive database and media folder directly. No pages are generated. The first `view` or
`open` installs it as a LaunchAgent (`com.amol.imessage-viewer`) at `http://127.0.0.1:47823/`; change the
port with `IMESSAGE_VIEWER_PORT`. It shows what the last sync saved, and works on a second Mac that only
has the shared archive. If iCloud hasn't delivered the newest archive to that Mac yet, the page opens at once
with the copy it already has, says so, and switches over when the download finishes. While it waits it shows progress, and **Open folder** shows the
archive in Finder.

**Your Macs** (the page's start screen) is a small map of every Mac: how many messages its Messages and WhatsApp
apps hold, how complete its copy of the archive is, which Mac adds to the archive, and any messages an app has
that the archive lacks. Each Mac counts its own and leaves the numbers in `_sync/machines/<Mac>.json`, so a Mac
appears in full once its viewer has run there. Messages that failed to send are not counted as missing: they never left that Mac.

If you move the helper app between `~/Applications` and `/Applications`, run `run.sh install` again: the jobs start it by its full path.

The results page (`status.html`) shows WhatsApp Sync's numbers too, as of the last time the page was written.

It answers this Mac only: other devices can't connect and other websites are refused. There is no password,
so programs and other user accounts on the same Mac could read it while it runs.
Remove it with `bash imessage-sync/install-viewer.sh --uninstall`.

## Privacy

Nothing leaves your Mac except through your own iCloud Drive, if the archive sits there.
No calls to the internet; the viewer listens on this Mac only. Read-only access to Messages: it never changes or deletes anything in the Messages app.

Requirements: macOS 13+, Python 3.9+ (built in with Command Line Tools). ffmpeg is optional (smaller videos).


## Coverage
Every chat and every message in Messages is archived: no allowlist, no service/chat-type filter, no date cutoff (iMessage, SMS, RCS, groups, email handles and short codes all included). Messages whose chat was later deleted from Messages are filed under that person's 1:1 conversation by handle (re-linked once on 2026-12-01 via a one-time full rescan; meta key `orphan_relink_v1`). The archive can only hold what this Mac's Messages has: history that lives only on the iPhone (Messages in iCloud off, or older than the Mac's copy) is not captured.
