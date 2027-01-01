-- The general engine: any labelled dataset, and experiments made of repeatable stages.
CREATE TABLE lab_datasets (
    tenant_id text NOT NULL REFERENCES tenants,
    dataset_id text NOT NULL,
    name text NOT NULL,
    fingerprint text NOT NULL,
    summary jsonb NOT NULL,
    -- Compressed JSON lines. In the row, so that one delete removes every copy.
    content bytea NOT NULL,
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, dataset_id),
    UNIQUE (tenant_id, fingerprint)
);
CREATE TABLE lab_experiments (
    tenant_id text NOT NULL,
    experiment_id text NOT NULL,
    dataset_id text NOT NULL,
    settings jsonb NOT NULL,
    planted double precision NOT NULL CHECK (planted BETWEEN 0 AND 0.4),
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, experiment_id),
    FOREIGN KEY (tenant_id, dataset_id) REFERENCES lab_datasets ON DELETE CASCADE
);
-- A model is not stored between stages: data and settings determine it, so a worker can rebuild it.
CREATE TABLE lab_stages (
    tenant_id text NOT NULL,
    stage_id text NOT NULL,
    experiment_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('fit', 'predict', 'investigate', 'doubtful', 'compare')),
    request jsonb NOT NULL,
    job_id text NOT NULL,
    -- Not jsonb, which would reorder keys: the order of labels and probabilities carries meaning.
    result json,
    -- The reviewed candidate of a comparison, as compressed JSON.
    model bytea,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, stage_id),
    FOREIGN KEY (tenant_id, experiment_id) REFERENCES lab_experiments ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, job_id) REFERENCES jobs
);
CREATE INDEX lab_stages_by_experiment ON lab_stages (tenant_id, experiment_id, created_at);
GRANT SELECT, INSERT, DELETE ON lab_datasets, lab_experiments, lab_stages TO antibody_app;
GRANT UPDATE (result, model) ON lab_stages TO antibody_app;
