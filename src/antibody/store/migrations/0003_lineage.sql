-- Which dataset revision and checkpoints produced an adapter. Absence means unknown lineage, and
-- unknown lineage forbids attribution.
CREATE TABLE train_lineage (
    tenant_id text NOT NULL,
    adapter_sha256 text NOT NULL,
    dataset_revision text NOT NULL,
    checkpoints jsonb NOT NULL,
    PRIMARY KEY (tenant_id, adapter_sha256),
    FOREIGN KEY (tenant_id, dataset_revision) REFERENCES datasets (tenant_id, revision)
);
GRANT SELECT, INSERT ON train_lineage TO antibody_app, antibody_evaluator;
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON train_lineage
    FOR EACH ROW EXECUTE FUNCTION refuse_change();
