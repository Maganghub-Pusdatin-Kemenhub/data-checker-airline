-- Development schema, MySQL 8.4 LTS. Apply only to an empty development database.
-- No DROP, ALTER, implicit upgrades, credentials, or production database selection.
-- UTC DATETIME values; period_month is the first day of the requested month.

CREATE TABLE runs (
    run_id BINARY(16) NOT NULL,
    period_month DATE NOT NULL,
    source VARCHAR(32) NOT NULL,
    status VARCHAR(16) NOT NULL,
    started_at DATETIME(6) NOT NULL,
    finished_at DATETIME(6) NULL,
    published_at DATETIME(6) NULL,
    phase VARCHAR(120) NOT NULL DEFAULT '',
    progress_pct TINYINT UNSIGNED NOT NULL DEFAULT 0,
    error_message TEXT NULL,
    schema_version SMALLINT UNSIGNED NOT NULL,
    input_digest BINARY(32) NULL,
    processing_digest BINARY(32) NULL,
    result_run_id BINARY(16) NULL,
    payload_deleted_at DATETIME(6) NULL,
    source_stamp VARCHAR(32) NOT NULL DEFAULT '',
    record_count BIGINT UNSIGNED NOT NULL DEFAULT 0,
    published_month DATE GENERATED ALWAYS AS
        (CASE WHEN status = 'published' THEN period_month ELSE NULL END) STORED,
    status_updated_at DATETIME(6) NULL,
    publication_digest BINARY(32) NULL,
    PRIMARY KEY (run_id),
    UNIQUE KEY uq_one_public_run (published_month),
    KEY ix_runs_month_status (period_month, status, started_at),
    KEY ix_runs_result_run_id (result_run_id),
    CONSTRAINT ck_run_month CHECK (DAYOFMONTH(period_month) = 1),
    CONSTRAINT ck_run_status CHECK (status IN ('running', 'published', 'superseded', 'failed')),
    CONSTRAINT ck_run_result_not_self CHECK (result_run_id IS NULL OR result_run_id <> run_id),
    CONSTRAINT fk_run_result_owner FOREIGN KEY (result_run_id) REFERENCES runs (run_id),
    CONSTRAINT ck_run_progress CHECK (progress_pct <= 100),
    CONSTRAINT ck_run_finished CHECK (
        (status = 'running' AND finished_at IS NULL AND published_at IS NULL)
        OR (status = 'failed' AND finished_at IS NOT NULL AND published_at IS NULL)
        OR (status IN ('published', 'superseded') AND finished_at IS NOT NULL AND published_at IS NOT NULL)
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE duplicate_groups (
    run_id BINARY(16) NOT NULL,
    group_id BINARY(32) NOT NULL,
    members JSON NOT NULL,
    PRIMARY KEY (run_id, group_id),
    CONSTRAINT fk_group_run FOREIGN KEY (run_id) REFERENCES runs (run_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE flight_list (
    run_id BINARY(16) NOT NULL,
    row_no BIGINT UNSIGNED NOT NULL,
    sort_order BIGINT UNSIGNED NOT NULL,
    airline_code VARCHAR(255) NULL,
    flight_date DATE NULL,
    is_complete BOOLEAN NOT NULL,
    content_label VARCHAR(32) NOT NULL,
    is_duplicate BOOLEAN NOT NULL,
    is_finding BOOLEAN NOT NULL,
    group_id BINARY(32) NULL,
    list_payload JSON NOT NULL,
    search_title TEXT GENERATED ALWAYS AS (LOWER(JSON_UNQUOTE(JSON_EXTRACT(list_payload,'$.title')))) STORED,
    search_route TEXT GENERATED ALWAYS AS (LOWER(JSON_UNQUOTE(JSON_EXTRACT(list_payload,'$.route')))) STORED,
    search_airline TEXT GENERATED ALWAYS AS (LOWER(JSON_UNQUOTE(JSON_EXTRACT(list_payload,'$.airline')))) STORED,
    PRIMARY KEY (run_id, row_no),
    KEY ix_list_order (run_id, is_finding, sort_order),
    KEY ix_list_airline (run_id, is_finding, airline_code, flight_date, sort_order),
    KEY ix_list_mark (run_id, is_finding, content_label, flight_date, sort_order),
    KEY ix_list_complete (run_id, is_finding, is_complete, flight_date, sort_order),
    CONSTRAINT fk_list_run FOREIGN KEY (run_id) REFERENCES runs (run_id),
    CONSTRAINT fk_list_group FOREIGN KEY (run_id, group_id) REFERENCES duplicate_groups (run_id, group_id),
    CONSTRAINT ck_list_finding CHECK (is_finding = (is_complete = 0 OR content_label <> 'Valid' OR is_duplicate = 1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE flight_details (
    run_id BINARY(16) NOT NULL,
    row_no BIGINT UNSIGNED NOT NULL,
    technical JSON NOT NULL,
    PRIMARY KEY (run_id, row_no),
    CONSTRAINT fk_detail_list FOREIGN KEY (run_id, row_no) REFERENCES flight_list (run_id, row_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE summaries (
    run_id BINARY(16) NOT NULL,
    summary_key VARCHAR(320) NOT NULL,
    scope VARCHAR(16) NOT NULL,
    airline_code VARCHAR(255) NULL,
    summary_date DATE NULL,
    payload JSON NOT NULL,
    PRIMARY KEY (run_id, summary_key),
    KEY ix_summary_scope (run_id, scope, airline_code, summary_date),
    CONSTRAINT fk_summary_run FOREIGN KEY (run_id) REFERENCES runs (run_id),
    CONSTRAINT ck_summary_scope CHECK (
        (scope = 'global' AND airline_code IS NULL AND summary_date IS NULL)
        OR (scope = 'airline' AND airline_code IS NOT NULL AND summary_date IS NULL)
        OR (scope = 'day' AND airline_code IS NULL AND summary_date IS NOT NULL)
        OR (scope = 'day_airline' AND airline_code IS NOT NULL AND summary_date IS NOT NULL)
    ),
    CONSTRAINT ck_summary_key CHECK (
        COALESCE(
            CAST(summary_key AS BINARY) = CASE CAST(scope AS BINARY)
                WHEN 'global' THEN CAST('global' AS BINARY)
                WHEN 'airline' THEN CAST(CONCAT('airline:', airline_code) AS BINARY)
                WHEN 'day' THEN CAST(CONCAT('day:', summary_date) AS BINARY)
                WHEN 'day_airline' THEN CAST(CONCAT('day_airline:', summary_date, ':', airline_code) AS BINARY)
            END,
            0
        ) = 1
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
