-- Two transactions may commit in the opposite order of their sequence numbers. A reader that only
-- follows the sequence would pass over the later commit, so it follows the transaction first.
-- Events recorded before this change keep 0 and come first.
ALTER TABLE events ADD COLUMN txid xid8 NOT NULL DEFAULT '0';
ALTER TABLE events ALTER COLUMN txid SET DEFAULT pg_current_xact_id();
DROP INDEX events_by_tenant;
CREATE INDEX events_by_tenant ON events (tenant_id, txid, sequence);
