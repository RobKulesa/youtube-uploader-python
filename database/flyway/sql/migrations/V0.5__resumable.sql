-- Existing attempts have no durable session URI and require reconciliation.
ALTER TABLE volleyball_uploader.upload_attempts
    ADD COLUMN final_possible BOOLEAN NOT NULL DEFAULT true;
