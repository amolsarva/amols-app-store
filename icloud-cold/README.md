# 🧊 iCloud Cold

**Move the bulk out of iCloud into a cold folder, with proof for every file.**

iCloud storage fills up with files nobody opens: old scans, screenshots, duplicate exports, years of
voice memos. This tool moves them out by plain rules (size and age), never by guessing what matters.

- **Dry run by default.** Every command only reports until you add `--go`.
- **Copy, checksum, manifest, then Trash.** A file leaves iCloud only after its cold copy's MD5 matches
  and a row is written to `MANIFEST.tsv`. Originals go to the macOS Trash, never `rm`.
- **Pointers.** A tiered file leaves `<name>.cold.txt` behind with where it went and how to restore it.
- **Cheap.** Decisions come from file size and dates. No re-encoding, no reading contents. On the same
  disk the copy is an instant APFS clone.

```bash
bash run.sh                              # status + command list (changes nothing)
bash cold.sh docs-dedupe                 # exact duplicates -> symlink to the copy that stays
bash cold.sh docs-conflicts              # iCloud conflict copies ("name 2.ext")
bash cold.sh screenshots --download      # screenshots older than 30 days
bash cold.sh docs-tier                   # files >= 5 MB untouched for 180 days
bash cold.sh voice-export                # copy every Voice Memo + a catalog (read-only)
bash cold.sh notes-export                # copy every Notes attachment + a manifest (read-only)
bash cold.sh notes-hitlist               # which notes hold the most attachment bytes
bash cold.sh messages-report             # Messages media: archived vs still only in Messages
bash cold.sh get "<path>" --go           # bring one file back
bash cold.sh verify                      # re-hash the cold folder against the manifest
```

Add `--go` to any of them to act. `put`, `docs-tier` and `screenshots` skip files that exist only in
iCloud (not downloaded to this Mac) unless you add `--download`.

## Settings

- Cold folder: `~/Cold`. Change it with `COLD_ROOT=/path` or a line `COLD_ROOT=/path` in
  `~/.config/icloud-cold/config`. A folder inside Documents, Desktop or iCloud Drive is refused.
- Never-touch list for the `docs-*` commands: `~/.config/icloud-cold/exclude`, one path glob per line.
  Built in: `.git`, `node_modules`, app/document packages, `.pem`, and (for `docs-tier`) databases.

## What it does not do

- It does not delete anything inside Voice Memos, Notes or Messages. Those apps only free iCloud
  space when you delete in the app; the export commands make the copy first and tell you when it is complete.
- The cold folder is one copy. Put it on a disk you back up, and run `verify` now and then.
- `docs-dedupe` replaces a duplicate with a relative symlink. If the kept copy later goes cold, the
  symlink points at nothing until you `get` it back.

Requirements: macOS 13+ on APFS. Uses only built-in tools (`bash`, `find`, `stat`, `md5`, `sqlite3`,
`perl`, `trash`). The Voice Memos, Notes and Messages commands need Full Disk Access for the terminal.
