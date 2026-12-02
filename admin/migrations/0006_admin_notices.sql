-- The mails to the owner about stories waiting for review (src/notices.ts). Adds one table, so
-- code that does not know it keeps working on a migrated database.
--
-- kind: 'pending' when stories arrived that no earlier notice announced; 'reminder' for the
--   midday and afternoon reminder while stories still wait.
-- sent_at: when the hourly job sent it (written only after Resend accepted the mail).
-- pending: how many stories waited in review then.
-- newest_received_at: the latest received_at among them, so the next notice can tell which
--   stories arrived after this one.
CREATE TABLE admin_notices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('pending', 'reminder')),
    sent_at TEXT NOT NULL,
    pending INTEGER NOT NULL CHECK (pending >= 0),
    newest_received_at TEXT
);

CREATE INDEX admin_notices_by_time ON admin_notices (sent_at DESC, id DESC);
