CREATE TABLE conduct_checks (
    tenant_id text NOT NULL REFERENCES tenants,
    check_id text NOT NULL,
    checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    compared jsonb NOT NULL,
    findings jsonb NOT NULL,
    PRIMARY KEY (tenant_id, check_id)
);
CREATE INDEX conduct_checks_recent ON conduct_checks (tenant_id, checked_at DESC);
GRANT SELECT, INSERT ON conduct_checks TO antibody_app, antibody_worker;
