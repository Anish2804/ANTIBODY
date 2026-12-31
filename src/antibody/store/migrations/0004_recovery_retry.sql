-- A failed verification closes the service. An operator asks for another attempt here.
ALTER TABLE recoveries ADD COLUMN retry_requested boolean NOT NULL DEFAULT false;
