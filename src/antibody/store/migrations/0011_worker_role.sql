-- The worker runs jobs and never signs anyone in, so it cannot read what signing in needs.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'antibody_worker') THEN
        CREATE ROLE antibody_worker NOLOGIN;
    END IF;
END $$;

-- The same rights as the application role, table by table and column by column.
DO $$
DECLARE
    given record;
BEGIN
    EXECUTE format('GRANT USAGE ON SCHEMA public TO antibody_worker');
    EXECUTE format('GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO antibody_worker');
    FOR given IN
        SELECT table_name, privilege_type FROM information_schema.role_table_grants
        WHERE grantee = 'antibody_app' AND table_schema = 'public'
            AND table_name NOT IN ('principals', 'sessions', 'memberships', 'login_failures', 'commands')
    LOOP
        EXECUTE format('GRANT %s ON %I TO antibody_worker', given.privilege_type, given.table_name);
    END LOOP;
END $$;
GRANT UPDATE (result, model) ON lab_stages TO antibody_worker;

-- What a job asks for is fixed when it is queued. Only its progress may change.
REVOKE UPDATE ON jobs FROM antibody_app, antibody_worker, antibody_evaluator;
GRANT UPDATE (status, worker, epoch, attempts, lease_until, available_at, progress, result, error,
    finished_at) ON jobs TO antibody_app, antibody_worker;

-- The evaluator reads what it judges and writes its own results, nothing else.
REVOKE INSERT, UPDATE ON ALL TABLES IN SCHEMA public FROM antibody_evaluator;
REVOKE SELECT ON principals, sessions, memberships, login_failures, commands FROM antibody_evaluator;
GRANT UPDATE ON evaluations TO antibody_evaluator;
GRANT UPDATE (status, revision) ON candidates TO antibody_evaluator;
GRANT INSERT ON case_results, events TO antibody_evaluator;

GRANT antibody_worker TO CURRENT_USER;
