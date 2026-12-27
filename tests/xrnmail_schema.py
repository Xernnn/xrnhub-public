"""The shape of xrnmail's mail.sqlite at every version xrn-search knows, for made-up mail to be put in.

VERSIONS is `MIGRATIONS` from xrnmail's src/main/store.ts, as written there: the statements that take an
empty file to version 1, 2 and so on. When xrnmail adds one, its own test says to look at what the helper
reads (xrnmail's docs/design.md, "Read by xrn-search"); the new one goes at the end of this list, and its
number in KNOWN in launcher/xrn-search.
"""

VERSIONS = [
    # 1
    r"""CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY,
  account TEXT NOT NULL, uid INTEGER NOT NULL, thread TEXT NOT NULL,
  gmail_id TEXT NOT NULL DEFAULT '', message_id TEXT NOT NULL DEFAULT '',
  subject TEXT NOT NULL DEFAULT '', from_name TEXT NOT NULL DEFAULT '', from_address TEXT NOT NULL DEFAULT '',
  to_json TEXT NOT NULL DEFAULT '[]', cc_json TEXT NOT NULL DEFAULT '[]',
  arrived INTEGER NOT NULL,
  snippet TEXT NOT NULL DEFAULT '', body_text TEXT NOT NULL DEFAULT '', body_html TEXT,
  attachments TEXT NOT NULL DEFAULT '[]', has_attachment INTEGER NOT NULL DEFAULT 0,
  labels TEXT NOT NULL DEFAULT '[]', in_inbox INTEGER NOT NULL DEFAULT 0,
  seen INTEGER NOT NULL DEFAULT 0, flagged INTEGER NOT NULL DEFAULT 0, read_here INTEGER NOT NULL DEFAULT 0,
  truncated INTEGER NOT NULL DEFAULT 0, size INTEGER NOT NULL DEFAULT 0,
  release_at INTEGER NOT NULL,
  UNIQUE(account, uid));
CREATE INDEX IF NOT EXISTS messages_thread ON messages(account, thread);
CREATE INDEX IF NOT EXISTS messages_inbox ON messages(in_inbox, release_at, arrived);
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(
  subject, sender, body, tokenize = "unicode61 remove_diacritics 2");
CREATE TABLE IF NOT EXISTS sync_state(
  account TEXT PRIMARY KEY, uid_validity TEXT NOT NULL, modseq TEXT, hold_from INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
    """,
    # 2
    r"""ALTER TABLE messages ADD COLUMN reply_to TEXT NOT NULL DEFAULT '[]';
  ALTER TABLE messages ADD COLUMN refs TEXT NOT NULL DEFAULT '';
  ALTER TABLE messages ADD COLUMN unsubscribe TEXT NOT NULL DEFAULT '';
  ALTER TABLE messages ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0;
  UPDATE messages SET seen = 1 WHERE read_here = 1;
  ALTER TABLE messages DROP COLUMN read_here;
  CREATE TABLE pending(
    id INTEGER PRIMARY KEY, grp INTEGER NOT NULL, account TEXT NOT NULL, action TEXT NOT NULL,
    uids TEXT NOT NULL, before TEXT NOT NULL, due INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0);
  CREATE INDEX pending_due ON pending(account, due);
  CREATE TABLE snoozes(
    account TEXT NOT NULL, thread TEXT NOT NULL, at INTEGER NOT NULL, until INTEGER NOT NULL,
    PRIMARY KEY(account, thread));
  CREATE TABLE drafts(
    id INTEGER PRIMARY KEY, account TEXT NOT NULL, data TEXT NOT NULL, updated INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'draft', send_at INTEGER, error TEXT);
    """,
    # 3
    r"""ALTER TABLE pending RENAME COLUMN uids TO ids;
  UPDATE pending SET
    before = COALESCE((
      SELECT json_group_array(json_patch(b.value, json_object('id', m.id, 'box', '@all')))
      FROM json_each(pending.before) b
      JOIN messages m ON m.account = pending.account AND m.uid = json_extract(b.value, '$.uid')), '[]'),
    ids = COALESCE((
      SELECT json_group_array(m.id) FROM messages m
      WHERE m.account = pending.account AND m.uid IN (SELECT value FROM json_each(pending.ids))), '[]');
  CREATE TABLE messages_next(
    id INTEGER PRIMARY KEY,
    account TEXT NOT NULL, box TEXT NOT NULL DEFAULT '@all', uid INTEGER NOT NULL, thread TEXT NOT NULL,
    gmail_id TEXT NOT NULL DEFAULT '', message_id TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL DEFAULT '', from_name TEXT NOT NULL DEFAULT '', from_address TEXT NOT NULL DEFAULT '',
    to_json TEXT NOT NULL DEFAULT '[]', cc_json TEXT NOT NULL DEFAULT '[]',
    reply_to TEXT NOT NULL DEFAULT '[]', refs TEXT NOT NULL DEFAULT '', unsubscribe TEXT NOT NULL DEFAULT '',
    arrived INTEGER NOT NULL,
    snippet TEXT NOT NULL DEFAULT '', body_text TEXT NOT NULL DEFAULT '', body_html TEXT,
    attachments TEXT NOT NULL DEFAULT '[]', has_attachment INTEGER NOT NULL DEFAULT 0,
    labels TEXT NOT NULL DEFAULT '[]', in_inbox INTEGER NOT NULL DEFAULT 0,
    seen INTEGER NOT NULL DEFAULT 0, flagged INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0, bin INTEGER NOT NULL DEFAULT 0,
    truncated INTEGER NOT NULL DEFAULT 0, size INTEGER NOT NULL DEFAULT 0,
    release_at INTEGER NOT NULL,
    focus INTEGER NOT NULL DEFAULT 1, kind TEXT NOT NULL DEFAULT '', facts TEXT NOT NULL DEFAULT '',
    warnings TEXT NOT NULL DEFAULT '[]',
    UNIQUE(account, box, uid));
  INSERT INTO messages_next(id, account, uid, thread, gmail_id, message_id, subject, from_name, from_address,
      to_json, cc_json, reply_to, refs, unsubscribe, arrived, snippet, body_text, body_html, attachments,
      has_attachment, labels, in_inbox, seen, flagged, hidden, truncated, size, release_at, focus)
    SELECT id, account, uid, thread, gmail_id, message_id, subject, from_name, from_address,
      to_json, cc_json, reply_to, refs, unsubscribe, arrived, snippet, body_text, body_html, attachments,
      has_attachment, labels, in_inbox, seen, flagged, hidden, truncated, size, release_at, unsubscribe = ''
    FROM messages;
  DROP TABLE messages;
  ALTER TABLE messages_next RENAME TO messages;
  UPDATE messages SET hidden = 0, in_inbox = 0, bin = 1,
    labels = json_insert((SELECT json_group_array(value) FROM json_each(messages.labels) WHERE value != '\Inbox'), '$[#]', '\Trash')
    WHERE hidden = 1 AND id IN (SELECT i.value FROM pending p, json_each(p.ids) i WHERE json_extract(p.action, '$.kind') = 'trash');
  UPDATE messages SET hidden = 0, in_inbox = 0, bin = 2,
    labels = json_insert((SELECT json_group_array(value) FROM json_each(messages.labels) WHERE value != '\Inbox'), '$[#]', '\Spam')
    WHERE hidden = 1 AND id IN (SELECT i.value FROM pending p, json_each(p.ids) i WHERE json_extract(p.action, '$.kind') = 'spam');
  CREATE INDEX messages_thread ON messages(account, thread);
  CREATE INDEX messages_inbox ON messages(in_inbox, release_at, arrived);
  CREATE INDEX messages_kind ON messages(kind, release_at);
  CREATE INDEX messages_sender ON messages(from_address);
  CREATE TABLE box_state(
    account TEXT NOT NULL, box TEXT NOT NULL, uid_validity TEXT NOT NULL, modseq TEXT,
    PRIMARY KEY(account, box));
  INSERT INTO box_state SELECT account, '@all', uid_validity, modseq FROM sync_state;
  ALTER TABLE sync_state DROP COLUMN uid_validity;
  ALTER TABLE sync_state DROP COLUMN modseq;
    """,
    # 4
    r"""ALTER TABLE messages ADD COLUMN files_cut INTEGER NOT NULL DEFAULT 0;
  UPDATE messages SET files_cut = 1 WHERE truncated = 1;
    """,
    # 5
    r"""CREATE INDEX messages_visible ON messages(release_at, account, labels) WHERE hidden = 0 AND bin = 0;
  CREATE INDEX messages_unread ON messages(in_inbox, release_at, bin, focus, arrived, account, thread) WHERE seen = 0 AND hidden = 0;
  DROP INDEX messages_kind;
  CREATE INDEX messages_kind ON messages(kind, release_at, bin, hidden, seen, account, thread);
    """,
    # 6
    r"""CREATE TABLE pins(
    account TEXT NOT NULL, thread TEXT NOT NULL, at INTEGER NOT NULL,
    PRIMARY KEY(account, thread));
    """,
    # 7
    r"""CREATE TABLE recent(
    account TEXT NOT NULL, thread TEXT NOT NULL, at INTEGER NOT NULL,
    PRIMARY KEY(account, thread));
  CREATE INDEX recent_at ON recent(at);
    """,
    # 8
    r"""ALTER TABLE messages ADD COLUMN summary INTEGER NOT NULL DEFAULT 0;
  DROP INDEX messages_visible;
  CREATE INDEX messages_visible ON messages(release_at, account, labels, summary) WHERE hidden = 0 AND bin = 0;
  DROP INDEX messages_unread;
  CREATE INDEX messages_unread ON messages(in_inbox, release_at, bin, focus, arrived, account, thread, summary) WHERE seen = 0 AND hidden = 0;
  CREATE INDEX messages_summary ON messages(release_at, account, thread, hidden, bin, in_inbox, seen, from_name, from_address, arrived) WHERE summary = 1;
    """,
    # 9
    r"""ALTER TABLE messages ADD COLUMN details TEXT NOT NULL DEFAULT '';
    """,
    # 10
    r"""CREATE TABLE drafts_next(
    id INTEGER PRIMARY KEY AUTOINCREMENT, account TEXT NOT NULL, data TEXT NOT NULL, updated INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'draft', send_at INTEGER, error TEXT,
    remote_uid INTEGER, remote_validity TEXT NOT NULL DEFAULT '', remote_id TEXT NOT NULL DEFAULT '', pushed INTEGER NOT NULL DEFAULT 0);
  INSERT INTO drafts_next(id, account, data, updated, state, send_at, error) SELECT id, account, data, updated, state, send_at, error FROM drafts;
  DROP TABLE drafts;
  ALTER TABLE drafts_next RENAME TO drafts;
  CREATE TABLE draft_copies(
    id INTEGER PRIMARY KEY, account TEXT NOT NULL, uid INTEGER NOT NULL, validity TEXT NOT NULL, message_id TEXT NOT NULL DEFAULT '');
    """,
    # 11
    r"""CREATE TABLE outside(id INTEGER PRIMARY KEY, used INTEGER NOT NULL);
    """,
    # 12
    r"""CREATE TABLE rules(id INTEGER PRIMARY KEY AUTOINCREMENT, place INTEGER NOT NULL, data TEXT NOT NULL);
  CREATE TABLE rules_done(account TEXT NOT NULL, key TEXT NOT NULL, arrived INTEGER NOT NULL, PRIMARY KEY(account, key));
  CREATE INDEX rules_done_arrived ON rules_done(account, arrived);
  ALTER TABLE messages ADD COLUMN by_rule INTEGER NOT NULL DEFAULT 0;
    """,
    # 13
    r"""CREATE TABLE reminders(
    id INTEGER PRIMARY KEY, account TEXT NOT NULL, thread TEXT NOT NULL DEFAULT '', message_id TEXT NOT NULL DEFAULT '',
    at INTEGER NOT NULL, until INTEGER NOT NULL, fired INTEGER NOT NULL DEFAULT 0, seen INTEGER NOT NULL DEFAULT 0);
  CREATE INDEX reminders_thread ON reminders(account, thread);
  CREATE INDEX messages_message_id ON messages(account, message_id);
    """,
    # 14
    r"""CREATE TABLE mutes(
    account TEXT NOT NULL, thread TEXT NOT NULL, at INTEGER NOT NULL,
    PRIMARY KEY(account, thread));
    """,
    # 15
    r"""ALTER TABLE messages ADD COLUMN screened INTEGER NOT NULL DEFAULT 0;
  CREATE TABLE known_senders(account TEXT NOT NULL, address TEXT NOT NULL, PRIMARY KEY(account, address)) WITHOUT ROWID;
  INSERT OR IGNORE INTO known_senders SELECT account, lower(trim(from_address)) FROM messages WHERE bin = 0 AND trim(from_address) != '';
  INSERT OR IGNORE INTO known_senders
    SELECT m.account, lower(trim(json_extract(j.value, '$.address'))) FROM messages m, json_each(m.to_json) j
    WHERE EXISTS (SELECT 1 FROM json_each(m.labels) l WHERE l.value = '\Sent') AND trim(coalesce(json_extract(j.value, '$.address'), '')) != '';
  INSERT OR IGNORE INTO known_senders
    SELECT m.account, lower(trim(json_extract(j.value, '$.address'))) FROM messages m, json_each(m.cc_json) j
    WHERE EXISTS (SELECT 1 FROM json_each(m.labels) l WHERE l.value = '\Sent') AND trim(coalesce(json_extract(j.value, '$.address'), '')) != '';
  DROP INDEX messages_visible;
  CREATE INDEX messages_visible ON messages(release_at, account, labels, summary, screened, seen, thread) WHERE hidden = 0 AND bin = 0;
  DROP INDEX messages_unread;
  CREATE INDEX messages_unread ON messages(in_inbox, release_at, bin, focus, arrived, account, thread, summary, screened) WHERE seen = 0 AND hidden = 0;
  CREATE INDEX messages_screened ON messages(account, from_address) WHERE screened = 1;
  DROP INDEX messages_kind;
  CREATE INDEX messages_kind ON messages(kind, release_at, bin, hidden, seen, account, thread, screened);
    """,
]
