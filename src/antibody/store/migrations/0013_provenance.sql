-- Raised by every change, so a decision can be traced to the rights its author had.
ALTER TABLE memberships ADD COLUMN version integer NOT NULL DEFAULT 1;
CREATE FUNCTION next_membership_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.version := OLD.version + 1;
    RETURN NEW;
END $$;
CREATE TRIGGER membership_version BEFORE UPDATE ON memberships
    FOR EACH ROW EXECUTE FUNCTION next_membership_version();

ALTER TABLE datasets ADD COLUMN licence text, ADD COLUMN origin text;
-- Variants of one scenario share a group and never fall on both sides of a split.
ALTER TABLE examples ADD COLUMN split_group text;

CREATE TABLE artifacts (
    tenant_id text NOT NULL REFERENCES tenants,
    sha256 text NOT NULL,
    path text NOT NULL,
    media_type text NOT NULL,
    bytes bigint NOT NULL CHECK (bytes >= 0),
    licence text NOT NULL,
    sensitivity text NOT NULL CHECK (sensitivity IN ('PUBLIC', 'INTERNAL', 'RESTRICTED')),
    runtime jsonb NOT NULL,
    dataset_revision text,
    retention text NOT NULL DEFAULT 'WHILE_REFERENCED'
        CHECK (retention IN ('WHILE_REFERENCED', 'PERMANENT')),
    created_at timestamptz NOT NULL DEFAULT now(),
    -- When the file last matched its digest.
    verified_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, sha256),
    FOREIGN KEY (tenant_id, dataset_revision) REFERENCES datasets (tenant_id, revision)
);
GRANT SELECT, INSERT ON artifacts TO antibody_app, antibody_worker;

-- The trace stays the one record of a run; this only lists its timed parts as rows.
CREATE VIEW run_steps WITH (security_invoker = true) AS
SELECT r.tenant_id, r.run_id, s.step_order, s.step, s.milliseconds, r.trace->>'error' AS run_error
FROM runs r CROSS JOIN LATERAL (
    SELECT row_number() OVER (ORDER BY array_position(
               ARRAY['prepare', 'generate'], key), key) AS step_order,
           key AS step, value::float8 AS milliseconds
    FROM jsonb_each_text(coalesce(r.trace->'milliseconds', '{}'))
) s;
GRANT SELECT ON run_steps TO antibody_app, antibody_worker;
