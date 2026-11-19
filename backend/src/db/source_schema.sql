-- Development schema for the durable source database. Apply only to an empty database.
-- No DROP, ALTER, credentials, or production database selection.
-- Source records are immutable JSON objects. Keep failed and superseded run metadata.

CREATE TABLE source_runs (
    run_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    ingest_sequence BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    period_month DATE NOT NULL,
    source VARCHAR(32) NOT NULL,
    status ENUM('running', 'completed', 'failed', 'metadata_only') NOT NULL,
    started_at DATETIME(6) NOT NULL,
    finished_at DATETIME(6) NULL,
    error_message TEXT NULL,
    record_count BIGINT UNSIGNED NOT NULL DEFAULT 0,
    payload_deleted_at DATETIME(6) NULL,
    replaced_by_run_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
    delivered_at DATETIME(6) NULL,
    legacy_metadata JSON NULL,
    delivery_metadata JSON NULL,
    PRIMARY KEY (run_id),
    UNIQUE KEY uq_source_ingest_sequence (ingest_sequence),
    CONSTRAINT fk_source_replacement FOREIGN KEY (replaced_by_run_id) REFERENCES source_runs (run_id),
    KEY ix_source_runs_month_status (period_month, status, finished_at, started_at, run_id),
    CONSTRAINT ck_source_run_month CHECK (DAYOFMONTH(period_month) = 1),
    CONSTRAINT ck_source_run_state CHECK (
        (status = 'running' AND finished_at IS NULL AND error_message IS NULL AND record_count = 0)
        OR (status = 'completed' AND finished_at IS NOT NULL AND error_message IS NULL AND record_count > 0)
        OR (status = 'failed' AND finished_at IS NOT NULL AND error_message IS NOT NULL AND record_count = 0)
        OR (status = 'metadata_only' AND finished_at IS NOT NULL AND legacy_metadata IS NOT NULL)
    ),
    CONSTRAINT ck_source_payload_retirement CHECK (
        (payload_deleted_at IS NULL AND replaced_by_run_id IS NULL)
        OR (status='completed' AND payload_deleted_at IS NOT NULL AND replaced_by_run_id IS NOT NULL
            AND replaced_by_run_id<>run_id)
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE source_records (
    run_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    row_no BIGINT UNSIGNED NOT NULL,
    payload JSON NOT NULL,
    PRIMARY KEY (run_id, row_no),
    CONSTRAINT fk_source_record_run FOREIGN KEY (run_id) REFERENCES source_runs (run_id),
    CONSTRAINT ck_source_record_row CHECK (row_no > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
