-- Additive DB2 schema for durable source-to-dashboard builder checkpoints.
-- Apply this once to the dashboard database before starting backend.src.builder.
CREATE TABLE builder_checkpoints (
    run_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    period_month DATE NOT NULL,
    source VARCHAR(32) NOT NULL,
    source_status VARCHAR(16) NOT NULL,
    source_started_at DATETIME(6) NOT NULL,
    source_finished_at DATETIME(6) NULL,
    source_record_count BIGINT UNSIGNED NOT NULL,
    source_sequence BIGINT UNSIGNED NOT NULL,
    build_status VARCHAR(16) NOT NULL,
    attempts INT UNSIGNED NOT NULL DEFAULT 0,
    last_error VARCHAR(255) NULL,
    migration_snapshot_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
        ON UPDATE CURRENT_TIMESTAMP(6),
    PRIMARY KEY (run_id),
    KEY ix_builder_month_state (period_month, build_status, source_finished_at, run_id),
    CONSTRAINT ck_builder_source_status CHECK (source_status IN ('running', 'completed', 'failed', 'metadata_only')),
    CONSTRAINT ck_builder_source_sequence CHECK (source_sequence > 0),
    CONSTRAINT ck_builder_status CHECK (
        build_status IN ('waiting', 'pending', 'processing', 'published', 'failed', 'superseded')
    ),
    CONSTRAINT ck_builder_source_finished CHECK (
        (source_status = 'running' AND source_finished_at IS NULL)
        OR (source_status IN ('completed', 'failed', 'metadata_only') AND source_finished_at IS NOT NULL)
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
