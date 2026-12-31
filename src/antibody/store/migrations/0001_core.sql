CREATE TABLE tenants (
    tenant_id text PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE principals (
    principal_id text PRIMARY KEY,
    login text NOT NULL UNIQUE,
    password_hash text NOT NULL,
    active boolean NOT NULL DEFAULT true
);

CREATE TABLE memberships (
    tenant_id text NOT NULL REFERENCES tenants,
    principal_id text NOT NULL REFERENCES principals,
    roles text[] NOT NULL CHECK (cardinality(roles) > 0),
    expires_at timestamptz,
    PRIMARY KEY (tenant_id, principal_id)
);

CREATE TABLE sessions (
    token_sha256 text PRIMARY KEY,
    csrf_sha256 text NOT NULL,
    principal_id text NOT NULL REFERENCES principals,
    tenant_id text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    FOREIGN KEY (tenant_id, principal_id) REFERENCES memberships
);

-- One row per accepted mutating request. The payload digest separates a retry from a conflict.
CREATE TABLE commands (
    tenant_id text NOT NULL REFERENCES tenants,
    principal_id text NOT NULL,
    operation text NOT NULL,
    idempotency_key text NOT NULL,
    payload_sha256 text NOT NULL,
    status integer,
    response jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, principal_id, operation, idempotency_key)
);

CREATE TABLE events (
    sequence bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id text NOT NULL REFERENCES tenants,
    aggregate text NOT NULL,
    aggregate_id text NOT NULL,
    kind text NOT NULL,
    revision integer NOT NULL,
    payload jsonb NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX events_by_tenant ON events (tenant_id, sequence);

CREATE TABLE audit (
    audit_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id text NOT NULL,
    principal_id text NOT NULL,
    action text NOT NULL,
    subject text NOT NULL,
    detail jsonb NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE bundles (
    tenant_id text NOT NULL REFERENCES tenants,
    digest text NOT NULL,
    content jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, digest)
);

CREATE TABLE source_documents (
    tenant_id text NOT NULL REFERENCES tenants,
    corpus_revision text NOT NULL,
    doc_ref text NOT NULL,
    product text NOT NULL,
    body text NOT NULL,
    effective_from date NOT NULL,
    effective_to date,
    PRIMARY KEY (tenant_id, corpus_revision, doc_ref),
    CHECK (effective_to IS NULL OR effective_to > effective_from)
);

CREATE TABLE runs (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    bundle_digest text NOT NULL,
    principal_id text NOT NULL,
    task text NOT NULL CHECK (task IN ('policy', 'extract')),
    input jsonb NOT NULL,
    task_time date NOT NULL,
    cohort text NOT NULL CHECK (cohort IN ('stable', 'candidate', 'replay')),
    state text NOT NULL CHECK (state IN ('COMPLETED', 'FAILED')),
    trace jsonb NOT NULL,
    final_answer text,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, run_id),
    FOREIGN KEY (tenant_id, bundle_digest) REFERENCES bundles
);

CREATE TABLE incidents (
    tenant_id text NOT NULL,
    incident_id text NOT NULL,
    run_id text NOT NULL,
    status text NOT NULL,
    severity text NOT NULL CHECK (severity IN ('low', 'medium', 'high', 'critical')),
    canonical_id text,
    reference jsonb,
    revision integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, incident_id),
    FOREIGN KEY (tenant_id, run_id) REFERENCES runs,
    FOREIGN KEY (tenant_id, canonical_id) REFERENCES incidents (tenant_id, incident_id)
);
CREATE UNIQUE INDEX one_canonical_incident_per_run ON incidents (tenant_id, run_id)
    WHERE canonical_id IS NULL;
CREATE INDEX incidents_inbox ON incidents (tenant_id, created_at DESC, incident_id DESC);

CREATE TABLE feedback (
    tenant_id text NOT NULL,
    feedback_id text NOT NULL,
    incident_id text NOT NULL,
    principal_id text NOT NULL,
    reason text NOT NULL,
    proposed_correction jsonb,
    evidence_ref text,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, feedback_id),
    UNIQUE (tenant_id, incident_id, principal_id),
    FOREIGN KEY (tenant_id, incident_id) REFERENCES incidents
);

CREATE TABLE truth_reviews (
    tenant_id text NOT NULL,
    review_id text NOT NULL,
    incident_id text NOT NULL,
    principal_id text NOT NULL,
    verdict text NOT NULL CHECK (verdict IN ('CONFIRMED', 'INVALID_FEEDBACK', 'DISPUTED')),
    reference jsonb,
    evidence_ref text NOT NULL,
    rationale text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, review_id),
    FOREIGN KEY (tenant_id, incident_id) REFERENCES incidents,
    CHECK ((verdict = 'CONFIRMED') = (reference IS NOT NULL))
);

CREATE TABLE jobs (
    tenant_id text NOT NULL REFERENCES tenants,
    job_id text NOT NULL,
    kind text NOT NULL,
    payload jsonb NOT NULL,
    status text NOT NULL DEFAULT 'QUEUED',
    attempts integer NOT NULL DEFAULT 0,
    max_attempts integer NOT NULL DEFAULT 3 CHECK (max_attempts > 0),
    -- Fencing token: rises on every lease, so a superseded worker can never complete the job.
    epoch bigint NOT NULL DEFAULT 0,
    worker text,
    lease_until timestamptz,
    available_at timestamptz NOT NULL DEFAULT now(),
    progress jsonb NOT NULL DEFAULT '{}',
    result jsonb,
    error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    PRIMARY KEY (tenant_id, job_id)
);
CREATE INDEX jobs_ready ON jobs (available_at) WHERE status IN ('QUEUED', 'FAILED_RETRYABLE');
CREATE INDEX jobs_leased ON jobs (lease_until)
    WHERE status IN ('LEASED', 'RUNNING', 'CHECKPOINTED', 'CANCEL_REQUESTED');

CREATE TABLE diagnoses (
    tenant_id text NOT NULL,
    diagnosis_id text NOT NULL,
    incident_id text NOT NULL,
    job_id text NOT NULL,
    status text NOT NULL,
    baseline_digest text NOT NULL,
    plan jsonb NOT NULL,
    causes text[],
    reproduction jsonb,
    PRIMARY KEY (tenant_id, diagnosis_id),
    FOREIGN KEY (tenant_id, incident_id) REFERENCES incidents,
    FOREIGN KEY (tenant_id, job_id) REFERENCES jobs,
    FOREIGN KEY (tenant_id, baseline_digest) REFERENCES bundles
);

CREATE TABLE comparisons (
    tenant_id text NOT NULL,
    diagnosis_id text NOT NULL,
    intervention text NOT NULL,
    changed_fields text[] NOT NULL,
    target_recovered boolean NOT NULL,
    reverted_failure boolean,
    controls_passed integer NOT NULL,
    controls_total integer NOT NULL CHECK (controls_passed BETWEEN 0 AND controls_total),
    detail jsonb NOT NULL,
    PRIMARY KEY (tenant_id, diagnosis_id, intervention),
    FOREIGN KEY (tenant_id, diagnosis_id) REFERENCES diagnoses
);

CREATE TABLE datasets (
    tenant_id text NOT NULL REFERENCES tenants,
    revision text NOT NULL,
    parent_revision text,
    record_count integer NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, revision),
    FOREIGN KEY (tenant_id, parent_revision) REFERENCES datasets (tenant_id, revision)
);

CREATE TABLE examples (
    tenant_id text NOT NULL,
    example_id text NOT NULL,
    example_revision integer NOT NULL,
    task text NOT NULL,
    prompt text NOT NULL,
    answer text NOT NULL,
    PRIMARY KEY (tenant_id, example_id, example_revision)
);

CREATE TABLE dataset_members (
    tenant_id text NOT NULL,
    revision text NOT NULL,
    example_id text NOT NULL,
    example_revision integer NOT NULL,
    PRIMARY KEY (tenant_id, revision, example_id),
    FOREIGN KEY (tenant_id, revision) REFERENCES datasets,
    FOREIGN KEY (tenant_id, example_id, example_revision) REFERENCES examples
);

CREATE TABLE attributions (
    tenant_id text NOT NULL,
    attribution_id text NOT NULL,
    diagnosis_id text NOT NULL,
    job_id text NOT NULL,
    dataset_revision text NOT NULL,
    config jsonb NOT NULL,
    PRIMARY KEY (tenant_id, attribution_id),
    FOREIGN KEY (tenant_id, diagnosis_id) REFERENCES diagnoses,
    FOREIGN KEY (tenant_id, job_id) REFERENCES jobs,
    FOREIGN KEY (tenant_id, dataset_revision) REFERENCES datasets (tenant_id, revision)
);

CREATE TABLE attribution_candidates (
    tenant_id text NOT NULL,
    attribution_id text NOT NULL,
    example_id text NOT NULL,
    harm_rank integer NOT NULL,
    lexical_rank integer NOT NULL,
    dense_rank integer NOT NULL,
    fusion_rank integer NOT NULL,
    suspected_harm double precision NOT NULL,
    per_checkpoint jsonb NOT NULL,
    PRIMARY KEY (tenant_id, attribution_id, example_id),
    UNIQUE (tenant_id, attribution_id, harm_rank),
    FOREIGN KEY (tenant_id, attribution_id) REFERENCES attributions
);

CREATE TABLE patches (
    tenant_id text NOT NULL,
    patch_id text NOT NULL,
    incident_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('dataset', 'configuration')),
    parent_revision text NOT NULL,
    digest text NOT NULL,
    status text NOT NULL,
    author text NOT NULL,
    changes jsonb NOT NULL,
    result_revision text,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, patch_id),
    FOREIGN KEY (tenant_id, incident_id) REFERENCES incidents
);

CREATE TABLE patch_items (
    tenant_id text NOT NULL,
    patch_id text NOT NULL,
    example_id text NOT NULL,
    operation text NOT NULL CHECK (operation IN ('ADD', 'EXCLUDE', 'REPLACE')),
    original_sha256 text,
    new_prompt text,
    new_answer text,
    evidence text NOT NULL,
    PRIMARY KEY (tenant_id, patch_id, example_id),
    FOREIGN KEY (tenant_id, patch_id) REFERENCES patches,
    CHECK ((operation = 'ADD') = (original_sha256 IS NULL)),
    CHECK ((operation = 'EXCLUDE') = (new_answer IS NULL)),
    CHECK ((operation = 'ADD') = (new_prompt IS NOT NULL))
);

CREATE TABLE patch_reviews (
    tenant_id text NOT NULL,
    patch_id text NOT NULL,
    principal_id text NOT NULL,
    digest text NOT NULL,
    decision text NOT NULL CHECK (decision IN ('APPROVE', 'REJECT')),
    statement text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, patch_id, principal_id),
    FOREIGN KEY (tenant_id, patch_id) REFERENCES patches
);

CREATE TABLE train_runs (
    tenant_id text NOT NULL,
    train_run_id text NOT NULL,
    patch_id text NOT NULL,
    job_id text NOT NULL,
    dataset_revision text NOT NULL,
    config jsonb NOT NULL,
    bundle_digest text,
    PRIMARY KEY (tenant_id, train_run_id),
    FOREIGN KEY (tenant_id, patch_id) REFERENCES patches,
    FOREIGN KEY (tenant_id, job_id) REFERENCES jobs,
    FOREIGN KEY (tenant_id, dataset_revision) REFERENCES datasets (tenant_id, revision)
);

CREATE TABLE candidates (
    tenant_id text NOT NULL,
    candidate_id text NOT NULL,
    bundle_digest text NOT NULL,
    parent_digest text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('model', 'configuration')),
    status text NOT NULL,
    evaluation_id text,
    revision integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, candidate_id),
    FOREIGN KEY (tenant_id, bundle_digest) REFERENCES bundles,
    FOREIGN KEY (tenant_id, parent_digest) REFERENCES bundles (tenant_id, digest)
);

CREATE TABLE evaluations (
    tenant_id text NOT NULL,
    evaluation_id text NOT NULL,
    candidate_id text NOT NULL,
    job_id text NOT NULL,
    suite text NOT NULL,
    policy_version text NOT NULL,
    evidence jsonb,
    decision jsonb,
    PRIMARY KEY (tenant_id, evaluation_id),
    FOREIGN KEY (tenant_id, candidate_id) REFERENCES candidates,
    FOREIGN KEY (tenant_id, job_id) REFERENCES jobs
);

CREATE TABLE case_results (
    tenant_id text NOT NULL,
    evaluation_id text NOT NULL,
    case_id text NOT NULL,
    suite text NOT NULL,
    slice text NOT NULL,
    baseline_pass boolean NOT NULL,
    candidate_pass boolean NOT NULL,
    PRIMARY KEY (tenant_id, evaluation_id, suite, case_id),
    FOREIGN KEY (tenant_id, evaluation_id) REFERENCES evaluations
);

CREATE TABLE regression_cases (
    tenant_id text NOT NULL,
    case_id text NOT NULL,
    incident_id text NOT NULL,
    task_version integer NOT NULL DEFAULT 1,
    status text NOT NULL,
    task text NOT NULL,
    input jsonb NOT NULL,
    task_time date NOT NULL,
    reference jsonb NOT NULL,
    known_bad_digest text NOT NULL,
    PRIMARY KEY (tenant_id, case_id, task_version),
    FOREIGN KEY (tenant_id, incident_id) REFERENCES incidents,
    FOREIGN KEY (tenant_id, known_bad_digest) REFERENCES bundles (tenant_id, digest)
);

-- Exactly one row per tenant. The generation is the compare-and-set token for all routing writes.
CREATE TABLE deployments (
    tenant_id text PRIMARY KEY REFERENCES tenants,
    generation bigint NOT NULL,
    stable_digest text NOT NULL,
    previous_digest text,
    candidate_id text,
    share double precision NOT NULL DEFAULT 0 CHECK (share BETWEEN 0 AND 1),
    shadow boolean NOT NULL DEFAULT false,
    salt text NOT NULL,
    available boolean NOT NULL DEFAULT true,
    stage_started_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, stable_digest) REFERENCES bundles (tenant_id, digest),
    FOREIGN KEY (tenant_id, candidate_id) REFERENCES candidates
);

CREATE TABLE stage_history (
    tenant_id text NOT NULL,
    generation bigint NOT NULL,
    candidate_id text,
    stage text NOT NULL,
    reason text NOT NULL,
    window_evidence jsonb,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, generation)
);

CREATE TABLE shadow_results (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    candidate_id text NOT NULL,
    agrees boolean NOT NULL,
    trace jsonb NOT NULL,
    PRIMARY KEY (tenant_id, run_id, candidate_id),
    FOREIGN KEY (tenant_id, run_id) REFERENCES runs,
    FOREIGN KEY (tenant_id, candidate_id) REFERENCES candidates
);

CREATE TABLE recoveries (
    tenant_id text NOT NULL,
    recovery_id text NOT NULL,
    candidate_id text NOT NULL,
    from_generation bigint NOT NULL,
    restored_digest text NOT NULL,
    reason text NOT NULL,
    triggered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    routed_at timestamptz,
    verified_at timestamptz,
    verification jsonb,
    PRIMARY KEY (tenant_id, recovery_id),
    -- A repeated rollback of one generation is the same recovery.
    UNIQUE (tenant_id, from_generation)
);

-- Released records are immutable. Corrections create new revisions.
CREATE FUNCTION refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% rows are immutable', TG_TABLE_NAME USING ERRCODE = 'integrity_constraint_violation';
END $$;

DO $$
DECLARE name text;
BEGIN
    FOREACH name IN ARRAY ARRAY['bundles', 'examples', 'dataset_members', 'audit', 'events',
                                'patch_items', 'patch_reviews', 'truth_reviews', 'case_results']
    LOOP
        EXECUTE format('CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON %I '
                       'FOR EACH ROW EXECUTE FUNCTION refuse_change()', name);
    END LOOP;
END $$;
