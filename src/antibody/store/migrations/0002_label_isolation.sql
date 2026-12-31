-- Hidden labels live in a schema that the application role cannot read.
CREATE SCHEMA evaluator;

CREATE TABLE evaluator.labels (
    tenant_id text NOT NULL,
    suite text NOT NULL,
    case_id text NOT NULL,
    grouping text NOT NULL,
    slice text NOT NULL,
    task text NOT NULL,
    prompt text NOT NULL,
    answer text NOT NULL,
    PRIMARY KEY (tenant_id, suite, case_id)
);

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'antibody_app') THEN
        CREATE ROLE antibody_app NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'antibody_evaluator') THEN
        CREATE ROLE antibody_evaluator NOLOGIN;
    END IF;
END $$;

GRANT USAGE ON SCHEMA public TO antibody_app, antibody_evaluator;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO antibody_app, antibody_evaluator;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO antibody_app, antibody_evaluator;
REVOKE UPDATE ON audit, events, bundles, examples, dataset_members FROM antibody_app, antibody_evaluator;
-- Gate evidence is written by the evaluator only.
REVOKE INSERT, UPDATE ON case_results FROM antibody_app;
REVOKE UPDATE ON evaluations FROM antibody_app;
GRANT USAGE ON SCHEMA evaluator TO antibody_evaluator;
GRANT SELECT ON evaluator.labels TO antibody_evaluator;
GRANT antibody_app, antibody_evaluator TO CURRENT_USER;
