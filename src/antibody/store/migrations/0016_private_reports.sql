-- A reporter can say that a question holds personal data. Its text is then deleted after a short
-- period even if a case depends on it. A permanent test keeps working with an invented question.
ALTER TABLE feedback ADD COLUMN personal boolean NOT NULL DEFAULT false;
ALTER TABLE incidents ADD COLUMN text_removed_at timestamptz;
ALTER TABLE regression_cases ADD COLUMN origin text NOT NULL DEFAULT 'OBSERVED'
    CHECK (origin IN ('OBSERVED', 'SYNTHETIC'));
