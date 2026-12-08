# WhatsApp archive (read me first, humans and AIs)

This folder is written by **whatsapp-sync** (`mac-scripts/whatsapp-sync`). It holds WhatsApp
conversations gathered from every source that was run, and it **never forgets**: a message stays
here after it is deleted from WhatsApp. Don't edit files by hand; the next run rewrites them.

## Layout

| Path | What |
|---|---|
| `INDEX.md` | Every conversation, newest activity first, with counts, date ranges and links. Start here. |
| `conversations/people/<Name>/<YYYY-MM>.md` | One file per person per month (their phone and @lid chats are merged). |
| `conversations/groups/<Group> (<id>)/<YYYY-MM>.md` | Group chats. Senders shown by contact name, or `~pushname (+phone)` if not in contacts. |
| `conversations/other/…` | Broadcast lists, channels. |
| `days/<YYYY>/<YYYY-MM-DD>.md` | Everything said that day across all chats. Best for "what happened on …". |
| `media/<photos|videos|audio|pdfs|documents|stickers|other>/<YYYY>/<YYYY-MM>/…` | Attachments, original files, named `<date>_<time>_<chat>_<hash>.<ext>`. |
| `messages.db` | SQLite with everything plus full-text search (read-only copy). |
| `_sync/status.json` | Last runs, counts by source, errors. |
| `_sync/config.json` | `primary` (the Mac that writes this folder), `min_hours_between_runs`, `my_names` (your name in chat exports). |
| `_sync/drops/<Mac>.db` | What each Mac extracted; the primary merges them. |

Line format: `- **HH:MM Sender:** text`, then links to media. `(photo not archived)` = the source
only had a reference (not downloaded on that device). ⭐ = starred.

## Sources (column `messages.source`)

- `mac:<Mac>` WhatsApp for Mac's local database. Only what the phone synced to that Mac.
- `iphone:<id>` an iPhone backup: the phone's full history.
- `web` a linked-device history sync captured by `run.sh web`.
- `export:<file>` "Export chat" files from the phone.

The same message from several sources is stored once (keyed by WhatsApp's message id).

## Querying `messages.db`

```sql
-- full-text search, newest first
SELECT t.sent_at, t.conversation, t.sender_name, t.text
FROM messages_fts f JOIN timeline t ON t.id = f.rowid
WHERE messages_fts MATCH 'dinner OR "birthday party"' ORDER BY t.ts DESC LIMIT 50;

-- one person, a date range
SELECT sent_at, sender_name, text FROM timeline
WHERE conversation = 'Jane Doe' AND sent_at >= '2026-09-01' ORDER BY ts;

-- coverage by source
SELECT source, COUNT(*), MIN(sent_at), MAX(sent_at) FROM messages GROUP BY 1;
```

Tables: `chats` (jid, kind person/group, name, phone), `contacts` (jid → name/phone),
`messages` (uid, chat_jid, ts, sent_at local ISO, from_me, sender_name, type, text, media_id, source),
`media` (kind, archive_path, status done/missing), view `timeline` (messages + chat names, system events excluded).
