-- After a full release the previous version answers a small share of questions unseen. Such a row
-- holds the previous version's trace beside the released candidate it is the control for.
ALTER TABLE shadow_results ADD COLUMN control boolean NOT NULL DEFAULT false;
