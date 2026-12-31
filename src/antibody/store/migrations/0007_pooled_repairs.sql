-- One ranking and one patch may serve several incidents that the same model error may explain.
CREATE TABLE attribution_members (
    tenant_id text NOT NULL,
    attribution_id text NOT NULL,
    diagnosis_id text NOT NULL,
    PRIMARY KEY (tenant_id, attribution_id, diagnosis_id),
    FOREIGN KEY (tenant_id, attribution_id) REFERENCES attributions,
    FOREIGN KEY (tenant_id, diagnosis_id) REFERENCES diagnoses
);
CREATE TABLE patch_incidents (
    tenant_id text NOT NULL,
    patch_id text NOT NULL,
    incident_id text NOT NULL,
    PRIMARY KEY (tenant_id, patch_id, incident_id),
    FOREIGN KEY (tenant_id, patch_id) REFERENCES patches,
    FOREIGN KEY (tenant_id, incident_id) REFERENCES incidents
);
CREATE INDEX patch_incidents_by_incident ON patch_incidents (tenant_id, incident_id);
INSERT INTO attribution_members SELECT tenant_id, attribution_id, diagnosis_id FROM attributions;
INSERT INTO patch_incidents SELECT tenant_id, patch_id, incident_id FROM patches;
GRANT SELECT, INSERT ON attribution_members, patch_incidents TO antibody_app;
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON attribution_members
    FOR EACH ROW EXECUTE FUNCTION refuse_change();
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON patch_incidents
    FOR EACH ROW EXECUTE FUNCTION refuse_change();
