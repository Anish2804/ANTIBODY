-- Named, numbered models of the general engine. A content never changes after it is stored.
CREATE TABLE lab_models (
    tenant_id text NOT NULL REFERENCES tenants,
    model_id text NOT NULL,
    name text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    fingerprint text NOT NULL,
    summary jsonb NOT NULL,
    content bytea NOT NULL,
    -- A model contains words of its training data, so it goes when that data is deleted.
    dataset_id text,
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, model_id),
    UNIQUE (tenant_id, name, version),
    UNIQUE (tenant_id, name, fingerprint),
    FOREIGN KEY (tenant_id, dataset_id) REFERENCES lab_datasets ON DELETE CASCADE
);
GRANT SELECT, INSERT, DELETE ON lab_models TO antibody_app;
