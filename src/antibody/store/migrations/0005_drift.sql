CREATE TABLE drift_checks (
    tenant_id text NOT NULL REFERENCES tenants,
    check_id text NOT NULL,
    checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    shifted text[] NOT NULL,
    report jsonb NOT NULL,
    PRIMARY KEY (tenant_id, check_id)
);
CREATE INDEX drift_checks_recent ON drift_checks (tenant_id, checked_at DESC);
GRANT SELECT, INSERT ON drift_checks TO antibody_app;
