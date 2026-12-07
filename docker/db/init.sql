-- Init: система обработки актов

CREATE TABLE IF NOT EXISTS acts (
    id                  SERIAL PRIMARY KEY,
    request_id          VARCHAR(100) UNIQUE NOT NULL,
    image_path          VARCHAR(500) NOT NULL,
    act_type            VARCHAR(50),
    act_number          VARCHAR(50),
    status              VARCHAR(50) NOT NULL DEFAULT 'PENDING_REVIEW',
    recognized_data     JSONB,
    stroybat_data       JSONB,
    validation_result   JSONB,
    operator_corrections JSONB,
    rejection_reasons   JSONB,
    error_code          VARCHAR(50),
    error_detail        TEXT,
    confidence_score    FLOAT,
    engineer_id         VARCHAR(100),
    created_at          TIMESTAMP DEFAULT NOW(),
    processed_at        TIMESTAMP,
    corrected_at        TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_acts_request_id ON acts(request_id);
CREATE INDEX IF NOT EXISTS idx_acts_status     ON acts(status);
CREATE INDEX IF NOT EXISTS idx_acts_engineer   ON acts(engineer_id);
CREATE INDEX IF NOT EXISTS idx_acts_created    ON acts(created_at);

CREATE TABLE IF NOT EXISTS users (
    id              SERIAL PRIMARY KEY,
    username        VARCHAR(100) UNIQUE NOT NULL,
    password_hash   VARCHAR(255) NOT NULL,
    role            VARCHAR(50) NOT NULL CHECK (role IN ('admin', 'operator', 'manager')),
    created_at      TIMESTAMP DEFAULT NOW(),
    last_login      TIMESTAMP
);

CREATE TABLE IF NOT EXISTS finetuning_dataset (
    id              SERIAL PRIMARY KEY,
    act_id          INTEGER REFERENCES acts(id),
    image_path      VARCHAR(500) NOT NULL,
    corrected_data  JSONB NOT NULL,
    created_at      TIMESTAMP DEFAULT NOW(),
    used_for_training BOOLEAN DEFAULT FALSE
);

-- первый администратор создаётся при старте API из ADMIN_USERNAME / ADMIN_PASSWORD
-- (см. server.py: ensure_admin_user), пароли в исходниках не храним
