-- Counted per tenant and login name, whether or not the account exists.
CREATE TABLE login_failures (
    tenant_id text NOT NULL,
    login text NOT NULL,
    failed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX login_failures_recent ON login_failures (tenant_id, login, failed_at DESC);
GRANT SELECT, INSERT ON login_failures TO antibody_app;
