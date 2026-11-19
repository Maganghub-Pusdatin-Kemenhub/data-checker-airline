-- DB2: source records are owned by DB1 source_records.payload.
-- All other baseline columns, indexes, constraints and aggregation shapes are unchanged.
-- Development schema, MySQL 8.4 LTS. Apply only to an empty development database.
-- No DROP, ALTER, implicit upgrades, credentials, or production database selection.
-- UTC DATETIME values; period_month is the first day of the requested month.

CREATE TABLE runs (
    run_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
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
    result_run_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
    payload_deleted_at DATETIME(6) NULL,
    source_stamp VARCHAR(32) NOT NULL DEFAULT '',
    record_count BIGINT UNSIGNED NOT NULL DEFAULT 0,
    published_month DATE GENERATED ALWAYS AS
        (CASE WHEN status = 'published' THEN period_month ELSE NULL END) STORED,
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

CREATE TABLE flights (
    run_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    row_no BIGINT UNSIGNED NOT NULL,
    source_id TEXT NULL,
    source_ref_id TEXT NULL,
    airline_code VARCHAR(255) NULL,
    flight_number VARCHAR(255) NULL,
    flight_date DATE NULL,
    origin_code VARCHAR(255) NULL,
    destination_code VARCHAR(255) NULL,
    is_complete BOOLEAN NOT NULL,
    content_label VARCHAR(32) NOT NULL,
    is_duplicate BOOLEAN NOT NULL,
    is_finding BOOLEAN NOT NULL,
    duplicate_group CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
    row_result JSON NOT NULL,
    PRIMARY KEY (run_id, row_no),
    KEY ix_flight_filters (run_id, airline_code, flight_date),
    KEY ix_flight_marks (run_id, is_finding, content_label, flight_date),
    KEY ix_flight_completeness (run_id, is_complete, flight_date),
    KEY ix_flight_duplicates (run_id, duplicate_group),
    CONSTRAINT fk_flight_run FOREIGN KEY (run_id) REFERENCES runs (run_id),
    CONSTRAINT ck_flight_row CHECK (row_no > 0),
    CONSTRAINT ck_flight_labels CHECK (content_label IN ('Valid', 'Tidak Sesuai', 'Warning', 'Tidak Dinilai')),
    CONSTRAINT ck_flight_booleans CHECK (is_complete IN (0, 1) AND is_duplicate IN (0, 1) AND is_finding IN (0, 1)),
    CONSTRAINT ck_flight_finding CHECK (is_finding = (is_complete = 0 OR content_label <> 'Valid' OR is_duplicate = 1)),
    CONSTRAINT ck_flight_duplicate_group CHECK (
        (is_duplicate = 1 AND duplicate_group IS NOT NULL)
        OR (is_duplicate = 0 AND duplicate_group IS NULL)
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE nationality_entries (
    run_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    row_no BIGINT UNSIGNED NOT NULL,
    entry_no INT UNSIGNED NOT NULL,
    raw_code TEXT NULL,
    raw_pax TEXT NULL,
    mapped_code CHAR(2) NULL,
    pax_value DOUBLE NULL,
    spec_ok BOOLEAN NOT NULL,
    pax_present BOOLEAN NOT NULL,
    pax_notnum BOOLEAN NOT NULL,
    pax_negative BOOLEAN NOT NULL,
    PRIMARY KEY (run_id, row_no, entry_no),
    KEY ix_nationality_code (run_id, mapped_code),
    CONSTRAINT fk_nationality_flight FOREIGN KEY (run_id, row_no) REFERENCES flights (run_id, row_no),
    CONSTRAINT ck_nationality_entry CHECK (entry_no > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE flags (
    run_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    row_no BIGINT UNSIGNED NOT NULL,
    flag_code VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    PRIMARY KEY (run_id, row_no, flag_code),
    KEY ix_flags_code (run_id, flag_code, row_no),
    CONSTRAINT fk_flag_flight FOREIGN KEY (run_id, row_no) REFERENCES flights (run_id, row_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE summaries (
    run_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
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
