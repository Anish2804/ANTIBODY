-- Supports the per-user limit on generated answers and the removal of old ones.
CREATE INDEX runs_by_principal ON runs (tenant_id, principal_id, created_at DESC);
CREATE INDEX runs_by_age ON runs (created_at);

-- Mean gradient norm of the record over the scored checkpoints; absent for older rankings.
ALTER TABLE attribution_candidates ADD COLUMN gradient_norm double precision;
