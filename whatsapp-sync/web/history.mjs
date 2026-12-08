// WhatsApp Sync, Plan C: link as a desktop device and capture the history sync the phone sends.
//
// Read-only. It never sends a message, never marks anything read, never shows you online.
// Writes JSONL to <state>/web/out/history-<time>.jsonl (one line per message / contact / chat /
// lid mapping); `whatsapp_sync.py web` imports it into the archive.
//
//   node history.mjs [--media] [--no-full] [--idle 180] [--max 180] [--logout]
//
// First run prints a QR code: phone ▸ WhatsApp ▸ Settings ▸ Linked Devices ▸ Link a Device.
// The session is kept in <state>/web/auth (outside iCloud) so later runs need no QR and pick up
// new messages. Unlink it any time from the phone's Linked Devices list (shown as "Mac OS").
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import * as Baileys from 'baileys';  // 6.7.x is CommonJS: the socket factory is the default export
const makeWASocket = Baileys.default?.default || Baileys.default || Baileys.makeWASocket;
const {
  Browsers, DisconnectReason, useMultiFileAuthState,
  downloadMediaMessage, getContentType, normalizeMessageContent,
} = Baileys.default?.Browsers ? Baileys.default : Baileys;
import pino from 'pino';
import qrcode from 'qrcode-terminal';

const args = process.argv.slice(2);
const flag = (n) => args.includes(n);
const opt = (n, d) => { const i = args.indexOf(n); return i >= 0 && args[i + 1] ? Number(args[i + 1]) : d; };
const WANT_MEDIA = flag('--media');
// Asking for a FULL history sync is what desktop apps do, but on 2026-11-25 WhatsApp closed such
// connections before the QR (code 428) with Baileys 6.7.24. We try it first and fall back to the
// standard desktop sync (recent months) automatically; --no-full skips the attempt.
let FULL = !flag('--no-full');
let everOpened = false;
let liveVersion = null;   // set from WhatsApp if it rejects the built-in version (code 405)
const IDLE_S = opt('--idle', 180);       // stop after this long without new history
const MAX_MIN = opt('--max', 180);       // hard stop
const STATE = process.env.WHATSAPP_SYNC_STATE || path.join(os.homedir(), 'Library', 'Application Support', 'whatsapp-sync');
const WEB = path.join(STATE, 'web');
const AUTH = path.join(WEB, 'auth');
const OUT = path.join(WEB, 'out');
const MEDIA = path.join(OUT, 'media');
fs.mkdirSync(AUTH, { recursive: true, mode: 0o700 });
fs.mkdirSync(MEDIA, { recursive: true });

if (flag('--logout')) {
  fs.rmSync(AUTH, { recursive: true, force: true });
  console.log('Forgot the linked session. Also remove "Mac OS" under Linked Devices on your phone.');
  process.exit(0);
}

const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
const outFile = path.join(OUT, `history-${stamp}.jsonl`);
const out = fs.createWriteStream(outFile, { flags: 'a' });
const write = (o) => out.write(JSON.stringify(o) + '\n');
const seen = new Set();
let counts = { messages: 0, contacts: 0, chats: 0, media: 0, mediaFailed: 0, chunks: 0 };
let lastActivity = Date.now();
const started = Date.now();
const mediaQueue = [];

const num = (v) => (v == null ? null : typeof v === 'object' && v.toNumber ? v.toNumber() : Number(v));
const EXT = { imageMessage: '.jpg', videoMessage: '.mp4', audioMessage: '.ogg', stickerMessage: '.webp', documentMessage: '' };

function normalize(m) {
  const key = m.key || {};
  if (!key.remoteJid || !key.id) return null;
  const content = normalizeMessageContent(m.message);
  if (!content) return null;
  let type = getContentType(content) || 'other';
  let inner = content[type] || {};
  if (type === 'documentWithCaptionMessage') { inner = inner.message?.documentMessage || {}; type = 'documentMessage'; }
  if (type === 'senderKeyDistributionMessage' || type === 'messageContextInfo') return null;
  const text = typeof inner === 'string' ? inner
    : inner.text || inner.caption || inner.displayName || inner.name || inner.title || null;
  const o = {
    kind: 'message', id: key.id, chat: key.remoteJid, chatAlt: key.remoteJidAlt || null,
    fromMe: !!key.fromMe, participant: key.participant || null, participantAlt: key.participantAlt || null,
    ts: num(m.messageTimestamp), pushName: m.pushName || null, type, text,
  };
  if (type === 'locationMessage' || type === 'liveLocationMessage') {
    o.text = `${inner.degreesLatitude?.toFixed(5)},${inner.degreesLongitude?.toFixed(5)}`;
  }
  if (type === 'pollCreationMessage' || type === 'pollCreationMessageV3') {
    o.text = (inner.name || 'poll') + ' — ' + (inner.options || []).map((x) => x.optionName).join(' / ');
  }
  if (inner.fileName) o.fileName = inner.fileName;
  if (inner.mimetype) o.mimetype = inner.mimetype;
  if (WANT_MEDIA && type in EXT) mediaQueue.push({ m, id: key.id, type, fileName: inner.fileName });
  return o;
}

function handleMessages(list) {
  for (const m of list || []) {
    const o = normalize(m);
    if (!o) continue;
    const k = o.chat + '|' + o.id;
    if (seen.has(k)) continue;
    seen.add(k);
    write(o);
    if (o.chatAlt) write({ kind: 'lidmap', lid: o.chat.endsWith('@lid') ? o.chat : o.chatAlt, phone: (o.chat.endsWith('@lid') ? o.chatAlt : o.chat).split('@')[0] });
    if (o.participant && o.participantAlt) {
      const lid = o.participant.endsWith('@lid') ? o.participant : o.participantAlt;
      const pn = o.participant.endsWith('@lid') ? o.participantAlt : o.participant;
      write({ kind: 'lidmap', lid, phone: pn.split('@')[0] });
    }
    counts.messages++;
  }
}

function handleContacts(list) {
  for (const c of list || []) {
    if (!c.id) continue;
    write({ kind: 'contact', id: c.id, lid: c.lid || null, phone: c.phoneNumber ? c.phoneNumber.split('@')[0] : null,
            name: c.name || c.verifiedName || null, notify: c.notify || null });
    counts.contacts++;
  }
}

function handleChats(list) {
  for (const c of list || []) {
    if (!c.id) continue;
    write({ kind: 'chat', id: c.id, name: c.name || c.subject || null });
    counts.chats++;
  }
}

async function drainMedia(sock) {
  while (mediaQueue.length) {
    const { m, id, type, fileName } = mediaQueue.shift();
    const ext = fileName ? path.extname(fileName) : EXT[type] || '';
    const file = path.join(MEDIA, `${id}${ext}`);
    if (fs.existsSync(file)) continue;
    try {
      const buf = await downloadMediaMessage(m, 'buffer', {}, { reuploadRequest: sock.updateMediaMessage, logger: pino({ level: 'silent' }) });
      fs.writeFileSync(file, buf);
      write({ kind: 'media', id, chat: m.key.remoteJid, file: path.relative(OUT, file) });
      counts.media++;
    } catch {
      counts.mediaFailed++; // old media expires on WhatsApp's servers; the text is still archived
    }
  }
}

function progress(extra = '') {
  process.stdout.write(`\r  ${counts.messages} messages · ${counts.chats} chats · ${counts.contacts} contacts` +
    (WANT_MEDIA ? ` · media ${counts.media} ok / ${counts.mediaFailed} expired` : '') + ` ${extra}      `);
}

let finished = false;
function finish(code = 0) {
  if (finished) return;
  finished = true;
  out.end(() => {
    console.log(`\n\nSaved ${counts.messages} messages to ${outFile}`);
    console.log('Import into the archive with:  run.sh web-import   (run.sh web does both)');
    process.exit(code);
  });
}
process.on('SIGINT', () => { console.log('\nStopping (everything captured so far is saved).'); finish(0); });

async function connect() {
  const { state, saveCreds } = await useMultiFileAuthState(AUTH);
  // Use the library's built-in protocol version: overriding it with fetchLatestBaileysVersion()
  // made WhatsApp close the connection (code 428) in testing on 2026-11-25.
  const version = process.env.WA_VERSION ? process.env.WA_VERSION.split('.').map(Number)
    : (liveVersion && liveVersion.length ? liveVersion : undefined);
  const sock = makeWASocket({
    auth: state, ...(version ? { version } : {}),
    browser: Browsers.macOS('Desktop'),   // a "desktop" link is what makes the phone send full history
    syncFullHistory: FULL,
    shouldSyncHistoryMessage: () => true,
    markOnlineOnConnect: false,
    logger: pino({ level: 'silent' }),
  });
  sock.ev.on('creds.update', saveCreds);
  sock.ev.on('connection.update', async ({ connection, lastDisconnect, qr }) => {
    if (qr) {
      console.log('\nScan with your phone: WhatsApp ▸ Settings ▸ Linked Devices ▸ Link a Device');
      console.log('(On the phone, if it offers "Sync full chat history", turn it ON.)\n');
      qrcode.generate(qr, { small: true });
    }
    if (connection === 'open') {
      everOpened = true;
      console.log('\nLinked. Receiving history from the phone (keep WhatsApp open on the phone, on Wi-Fi)…');
      lastActivity = Date.now();
    }
    if (connection === 'close') {
      const code = lastDisconnect?.error?.output?.statusCode;
      if (code === DisconnectReason.loggedOut) {
        console.log('\nThe phone unlinked this session. Run again to link a new one.');
        fs.rmSync(AUTH, { recursive: true, force: true });
        return finish(1);
      }
      if (code === 428 && FULL && !everOpened) {
        FULL = false;
        console.log('\nWhatsApp refused a full-history link; retrying with the standard desktop sync (recent history).');
        fs.rmSync(AUTH, { recursive: true, force: true });
        fs.mkdirSync(AUTH, { recursive: true, mode: 0o700 });
        return setTimeout(connect, 1000);
      }
      // 405 before linking = WhatsApp no longer accepts the library's built-in protocol version
      // (seen 2026-12-08). Ask WhatsApp for the current one and retry with it.
      if (code === 405 && !everOpened && !liveVersion) {
        try {
          const f = Baileys.default?.fetchLatestBaileysVersion || Baileys.fetchLatestBaileysVersion;
          liveVersion = (await f()).version;
          console.log(`\nWhatsApp wants a newer protocol version; retrying with ${liveVersion.join('.')}.`);
        } catch { liveVersion = []; }
        fs.rmSync(AUTH, { recursive: true, force: true });
        fs.mkdirSync(AUTH, { recursive: true, mode: 0o700 });
        return setTimeout(connect, 1000);
      }
      if (!finished) { console.log(`\n(reconnecting, code ${code})`); setTimeout(connect, 2000); }
    }
  });
  sock.ev.on('messaging-history.set', ({ chats, contacts, messages, lidPnMappings, progress: p, syncType }) => {
    counts.chunks++;
    handleChats(chats); handleContacts(contacts); handleMessages(messages);
    for (const x of lidPnMappings || []) write({ kind: 'lidmap', lid: x.lid, phone: x.pn.split('@')[0] });
    lastActivity = Date.now();
    progress(p != null ? `(phone says ${p}%)` : `(chunk ${counts.chunks}, type ${syncType})`);
  });
  sock.ev.on('messages.upsert', ({ messages }) => { handleMessages(messages); lastActivity = Date.now(); progress(); });
  sock.ev.on('contacts.upsert', (c) => handleContacts(c));
  sock.ev.on('contacts.update', (c) => handleContacts(c));
  sock.ev.on('chats.upsert', (c) => handleChats(c));
  sock.ev.on('lid-mapping.update', (x) => x && write({ kind: 'lidmap', lid: x.lid, phone: x.pn.split('@')[0] }));
  return sock;
}

const sock = await connect();
const timer = setInterval(async () => {
  if (WANT_MEDIA && mediaQueue.length) { lastActivity = Date.now(); await drainMedia(sock); }
  const idle = (Date.now() - lastActivity) / 1000;
  if (counts.messages > 0 && idle > IDLE_S) {
    clearInterval(timer);
    console.log(`\nNo new history for ${IDLE_S}s: done.`);
    try { sock.end(undefined); } catch { /* closing anyway */ }
    finish(0);
  } else if ((Date.now() - started) / 60000 > MAX_MIN) {
    clearInterval(timer);
    console.log(`\nReached --max ${MAX_MIN} minutes: stopping.`);
    try { sock.end(undefined); } catch { /* closing anyway */ }
    finish(0);
  }
}, 5000);
