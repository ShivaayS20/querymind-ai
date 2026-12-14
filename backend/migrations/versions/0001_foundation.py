"""Foundation: schemas, core and meta tables, region seed, RLS, grants and hardening.

Runs as qm_owner, which owns every object created here (spec 5.1).

Revision ID: 0001_foundation
Revises:
Create Date: 2026-12-13
"""

from alembic import op

revision = "0001_foundation"
down_revision = None
branch_labels = None
depends_on = None

# Core tables that carry dataset_id and are isolated by RLS (everything except geo_regions).
RLS_TABLES = ("customers", "products", "orders", "order_items", "payments", "refunds")

SCHEMAS = """
CREATE SCHEMA staging;
CREATE SCHEMA core;
CREATE SCHEMA analytics;
CREATE SCHEMA meta;
"""

# --- meta (spec 5.3). No RLS: every API access filters by the authenticated owner. ---
META_TABLES = """
CREATE TABLE meta.users (
    user_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email          text NOT NULL UNIQUE,
    password_hash  text NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE meta.datasets (
    dataset_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    owner_user_id    bigint NOT NULL REFERENCES meta.users (user_id) ON DELETE CASCADE,
    name             text NOT NULL,
    source_profile   text NOT NULL DEFAULT 'olist_v1' CHECK (source_profile IN ('olist_v1')),
    status           text NOT NULL DEFAULT 'uploaded'
                     CHECK (status IN ('uploaded', 'validating', 'loading', 'ready', 'failed')),
    currency         text NOT NULL DEFAULT 'BRL',
    coverage_start   date,
    coverage_end     date,
    complete_months  date[] NOT NULL DEFAULT '{}',
    capabilities     jsonb NOT NULL DEFAULT '{}'::jsonb,
    error_message    text,
    created_at       timestamptz NOT NULL DEFAULT now(),
    ready_at         timestamptz,
    CONSTRAINT uq_datasets_owner_name UNIQUE (owner_user_id, name)
);

CREATE TABLE meta.dataset_files (
    file_id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_id         bigint NOT NULL REFERENCES meta.datasets (dataset_id) ON DELETE CASCADE,
    logical_table      text NOT NULL,
    original_filename  text NOT NULL,
    storage_path       text NOT NULL,
    sha256             char(64) NOT NULL,
    size_bytes         bigint NOT NULL CHECK (size_bytes >= 0),
    rows_read          bigint CHECK (rows_read >= 0),
    rows_loaded        bigint CHECK (rows_loaded >= 0),
    rows_rejected      bigint CHECK (rows_rejected >= 0),
    CONSTRAINT uq_dataset_files_table UNIQUE (dataset_id, logical_table)
);

CREATE TABLE meta.ingestion_jobs (
    job_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_id     bigint NOT NULL REFERENCES meta.datasets (dataset_id) ON DELETE CASCADE,
    status         text NOT NULL DEFAULT 'queued'
                   CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    stage          text,
    attempt        integer NOT NULL DEFAULT 0 CHECK (attempt >= 0),
    max_attempts   integer NOT NULL DEFAULT 3 CHECK (max_attempts > 0),
    heartbeat_at   timestamptz,
    error_message  text,
    created_at     timestamptz NOT NULL DEFAULT now(),
    started_at     timestamptz,
    finished_at    timestamptz,
    updated_at     timestamptz NOT NULL DEFAULT now()
);
-- Only one active (queued or running) job per dataset.
CREATE UNIQUE INDEX uq_ingestion_jobs_one_active
    ON meta.ingestion_jobs (dataset_id)
    WHERE status IN ('queued', 'running');
CREATE INDEX ix_ingestion_jobs_status ON meta.ingestion_jobs (status, created_at);

CREATE TABLE meta.data_quality_issues (
    issue_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_id     bigint NOT NULL REFERENCES meta.datasets (dataset_id) ON DELETE CASCADE,
    file_id        bigint REFERENCES meta.dataset_files (file_id) ON DELETE CASCADE,
    check_name     text NOT NULL,
    severity       text NOT NULL CHECK (severity IN ('info', 'warning', 'error')),
    column_name    text,
    affected_rows  bigint NOT NULL DEFAULT 0 CHECK (affected_rows >= 0),
    amount         numeric(14,2),
    action_taken   text CHECK (action_taken IN ('kept', 'dropped', 'defaulted', 'quarantined')),
    details        jsonb
);
CREATE INDEX ix_data_quality_issues_dataset ON meta.data_quality_issues (dataset_id);

CREATE TABLE meta.metric_definitions (
    metric_key          text NOT NULL,
    version             integer NOT NULL CHECK (version > 0),
    display_name        text NOT NULL,
    description         text NOT NULL,
    formula             text NOT NULL,
    unit                text NOT NULL,
    requires            text[] NOT NULL DEFAULT '{}',
    allowed_dimensions  text[] NOT NULL DEFAULT '{}',
    template_sha256     char(64) NOT NULL,
    is_active           boolean NOT NULL DEFAULT true,
    PRIMARY KEY (metric_key, version)
);

-- Audit (spec 10).
CREATE TABLE meta.audit_runs (
    run_id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id    uuid,
    user_id            bigint REFERENCES meta.users (user_id) ON DELETE CASCADE,
    dataset_id         bigint REFERENCES meta.datasets (dataset_id) ON DELETE CASCADE,
    question           text,
    intent             text,
    route              text,
    status             text NOT NULL DEFAULT 'running'
                       CHECK (status IN ('running', 'succeeded', 'failed', 'rejected')),
    llm_model          text,
    prompt_tokens      integer CHECK (prompt_tokens >= 0),
    completion_tokens  integer CHECK (completion_tokens >= 0),
    answer             jsonb,
    verification       jsonb,
    error              text,
    started_at         timestamptz NOT NULL DEFAULT now(),
    finished_at        timestamptz,
    latency_ms         integer CHECK (latency_ms >= 0)
);
CREATE INDEX ix_audit_runs_dataset_started ON meta.audit_runs (dataset_id, started_at DESC);
CREATE INDEX ix_audit_runs_conversation ON meta.audit_runs (conversation_id);

CREATE TABLE meta.audit_steps (
    step_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id          uuid NOT NULL REFERENCES meta.audit_runs (run_id) ON DELETE CASCADE,
    seq             integer NOT NULL,
    node            text NOT NULL,
    status          text NOT NULL CHECK (status IN ('ok', 'retry', 'failed', 'skipped')),
    attempt         integer NOT NULL DEFAULT 1 CHECK (attempt > 0),
    input_summary   jsonb,
    output_summary  jsonb,
    error           text,
    started_at      timestamptz NOT NULL DEFAULT now(),
    latency_ms      integer CHECK (latency_ms >= 0),
    CONSTRAINT uq_audit_steps_run_seq UNIQUE (run_id, seq)
);

CREATE TABLE meta.audit_queries (
    query_id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id             uuid NOT NULL REFERENCES meta.audit_runs (run_id) ON DELETE CASCADE,
    step_id            bigint REFERENCES meta.audit_steps (step_id) ON DELETE CASCADE,
    origin             text NOT NULL CHECK (origin IN ('template', 'llm')),
    metric_key         text,
    sql_text           text NOT NULL,
    params             jsonb,
    validation_status  text NOT NULL CHECK (validation_status IN ('passed', 'rejected')),
    rejection_reason   text,
    execution_status   text NOT NULL
                       CHECK (execution_status IN ('succeeded', 'failed', 'timeout', 'not_run')),
    row_count          integer CHECK (row_count >= 0),
    truncated          boolean NOT NULL DEFAULT false,
    result_preview     jsonb,
    latency_ms         integer CHECK (latency_ms >= 0),
    error              text,
    created_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_audit_queries_run ON meta.audit_queries (run_id);

-- Forecasting (spec 11).
CREATE TABLE meta.forecast_runs (
    forecast_run_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_id        bigint NOT NULL REFERENCES meta.datasets (dataset_id) ON DELETE CASCADE,
    model_name        text NOT NULL,
    train_start       date,
    train_end         date,
    validation_start  date,
    validation_end    date,
    test_start        date,
    test_end          date,
    horizon_days      integer NOT NULL CHECK (horizon_days > 0),
    mae               double precision,
    rmse              double precision,
    baseline_mae      double precision,
    baseline_rmse     double precision,
    selected          boolean NOT NULL DEFAULT false,
    predictions       jsonb,
    created_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_forecast_runs_dataset ON meta.forecast_runs (dataset_id, created_at DESC);

-- Evaluation (spec 12, 15).
CREATE TABLE meta.eval_runs (
    eval_run_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    git_commit   text,
    llm_model    text,
    summary      jsonb,
    started_at   timestamptz NOT NULL DEFAULT now(),
    finished_at  timestamptz
);

CREATE TABLE meta.eval_results (
    eval_result_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    eval_run_id     bigint NOT NULL REFERENCES meta.eval_runs (eval_run_id) ON DELETE CASCADE,
    question_id     text NOT NULL,
    question        text NOT NULL,
    category        text,
    passed          boolean NOT NULL,
    pass_flags      jsonb,
    latency_ms      integer CHECK (latency_ms >= 0),
    details         jsonb,
    CONSTRAINT uq_eval_results_question UNIQUE (eval_run_id, question_id)
);
"""

# --- core (spec 5.2). Composite keys include dataset_id. NULL money means "unknown". ---
CORE_TABLES = """
CREATE TABLE core.geo_regions (
    state_code   char(2) PRIMARY KEY,
    state_name   text NOT NULL,
    region_code  text NOT NULL CHECK (region_code IN ('N', 'NE', 'CO', 'SE', 'S')),
    region_name  text NOT NULL
);

CREATE TABLE core.customers (
    dataset_id   bigint NOT NULL REFERENCES meta.datasets (dataset_id) ON DELETE CASCADE,
    customer_id  text NOT NULL,
    zip_prefix   text,
    city         text,
    state        char(2) REFERENCES core.geo_regions (state_code),
    PRIMARY KEY (dataset_id, customer_id)
);
CREATE INDEX ix_customers_dataset_state ON core.customers (dataset_id, state);

CREATE TABLE core.products (
    dataset_id       bigint NOT NULL REFERENCES meta.datasets (dataset_id) ON DELETE CASCADE,
    product_id       text NOT NULL,
    category         text NOT NULL DEFAULT 'unknown',
    category_source  text,
    PRIMARY KEY (dataset_id, product_id)
);

CREATE TABLE core.orders (
    dataset_id               bigint NOT NULL
                             REFERENCES meta.datasets (dataset_id) ON DELETE CASCADE,
    order_id                 text NOT NULL,
    customer_id              text NOT NULL,
    source_customer_ref      text,
    status                   text NOT NULL CHECK (status IN (
                                 'created', 'approved', 'invoiced', 'processing',
                                 'shipped', 'delivered', 'canceled', 'unavailable')),
    is_valid                 boolean
                             GENERATED ALWAYS AS (status NOT IN ('canceled', 'unavailable')) STORED,
    ordered_at               timestamp NOT NULL,
    approved_at              timestamp,
    shipped_at               timestamp,
    delivered_at             timestamp,
    estimated_delivery_date  date,
    PRIMARY KEY (dataset_id, order_id),
    FOREIGN KEY (dataset_id, customer_id) REFERENCES core.customers (dataset_id, customer_id)
);
COMMENT ON COLUMN core.orders.ordered_at IS 'Dataset-local time (no time zone).';
CREATE INDEX ix_orders_dataset_ordered_at
    ON core.orders (dataset_id, ordered_at) INCLUDE (status, customer_id);
CREATE INDEX ix_orders_dataset_customer_ordered_at
    ON core.orders (dataset_id, customer_id, ordered_at);

CREATE TABLE core.order_items (
    dataset_id       bigint NOT NULL REFERENCES meta.datasets (dataset_id) ON DELETE CASCADE,
    order_id         text NOT NULL,
    line_number      integer NOT NULL,
    product_id       text NOT NULL,
    seller_id        text,
    quantity         integer NOT NULL CHECK (quantity > 0),
    unit_price       numeric(12,2) NOT NULL CHECK (unit_price >= 0),
    discount_amount  numeric(12,2) CHECK (discount_amount >= 0),
    shipping_amount  numeric(12,2) NOT NULL CHECK (shipping_amount >= 0),
    tax_amount       numeric(12,2) CHECK (tax_amount >= 0),
    PRIMARY KEY (dataset_id, order_id, line_number),
    FOREIGN KEY (dataset_id, order_id) REFERENCES core.orders (dataset_id, order_id),
    FOREIGN KEY (dataset_id, product_id) REFERENCES core.products (dataset_id, product_id)
);
CREATE INDEX ix_order_items_dataset_product ON core.order_items (dataset_id, product_id);

CREATE TABLE core.payments (
    dataset_id    bigint NOT NULL REFERENCES meta.datasets (dataset_id) ON DELETE CASCADE,
    order_id      text NOT NULL,
    payment_seq   integer NOT NULL,
    payment_type  text NOT NULL,
    installments  integer NOT NULL CHECK (installments >= 0),
    amount        numeric(12,2) NOT NULL CHECK (amount >= 0),
    PRIMARY KEY (dataset_id, order_id, payment_seq),
    FOREIGN KEY (dataset_id, order_id) REFERENCES core.orders (dataset_id, order_id)
);

CREATE TABLE core.refunds (
    dataset_id   bigint NOT NULL REFERENCES meta.datasets (dataset_id) ON DELETE CASCADE,
    refund_id    text NOT NULL,
    order_id     text NOT NULL,
    line_number  integer,
    refunded_at  timestamp NOT NULL,
    amount       numeric(12,2) NOT NULL CHECK (amount > 0),
    reason       text,
    PRIMARY KEY (dataset_id, refund_id),
    FOREIGN KEY (dataset_id, order_id) REFERENCES core.orders (dataset_id, order_id),
    -- Checked only when line_number is set (MATCH SIMPLE).
    FOREIGN KEY (dataset_id, order_id, line_number)
        REFERENCES core.order_items (dataset_id, order_id, line_number)
);
CREATE INDEX ix_refunds_dataset_order ON core.refunds (dataset_id, order_id);
"""

GEO_REGIONS = [
    # Norte
    ("AC", "Acre", "N", "Norte"),
    ("AP", "Amapá", "N", "Norte"),
    ("AM", "Amazonas", "N", "Norte"),
    ("PA", "Pará", "N", "Norte"),
    ("RO", "Rondônia", "N", "Norte"),
    ("RR", "Roraima", "N", "Norte"),
    ("TO", "Tocantins", "N", "Norte"),
    # Nordeste
    ("AL", "Alagoas", "NE", "Nordeste"),
    ("BA", "Bahia", "NE", "Nordeste"),
    ("CE", "Ceará", "NE", "Nordeste"),
    ("MA", "Maranhão", "NE", "Nordeste"),
    ("PB", "Paraíba", "NE", "Nordeste"),
    ("PE", "Pernambuco", "NE", "Nordeste"),
    ("PI", "Piauí", "NE", "Nordeste"),
    ("RN", "Rio Grande do Norte", "NE", "Nordeste"),
    ("SE", "Sergipe", "NE", "Nordeste"),
    # Centro-Oeste
    ("DF", "Distrito Federal", "CO", "Centro-Oeste"),
    ("GO", "Goiás", "CO", "Centro-Oeste"),
    ("MT", "Mato Grosso", "CO", "Centro-Oeste"),
    ("MS", "Mato Grosso do Sul", "CO", "Centro-Oeste"),
    # Sudeste
    ("ES", "Espírito Santo", "SE", "Sudeste"),
    ("MG", "Minas Gerais", "SE", "Sudeste"),
    ("RJ", "Rio de Janeiro", "SE", "Sudeste"),
    ("SP", "São Paulo", "SE", "Sudeste"),
    # Sul
    ("PR", "Paraná", "S", "Sul"),
    ("RS", "Rio Grande do Sul", "S", "Sul"),
    ("SC", "Santa Catarina", "S", "Sul"),
]

GRANTS = """
-- Hardening (spec 5.1).
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA staging, core, analytics, meta FROM PUBLIC;

-- app_rw: DML on staging, core and meta. Not an owner, so forced RLS applies.
GRANT USAGE ON SCHEMA staging, core, meta TO app_rw;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA staging, core, meta TO app_rw;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA staging, core, meta TO app_rw;
ALTER DEFAULT PRIVILEGES FOR ROLE qm_owner IN SCHEMA staging, core, meta
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app_rw;
ALTER DEFAULT PRIVILEGES FOR ROLE qm_owner IN SCHEMA staging, core, meta
    GRANT USAGE, SELECT ON SEQUENCES TO app_rw;

-- analyst_ro: USAGE on analytics only; future analytics views become SELECT-able.
GRANT USAGE ON SCHEMA analytics TO analyst_ro;
ALTER DEFAULT PRIVILEGES FOR ROLE qm_owner IN SCHEMA analytics
    GRANT SELECT ON TABLES TO analyst_ro;
"""


def _rls_sql() -> str:
    statements = []
    for table in RLS_TABLES:
        statements.append(
            f"""
ALTER TABLE core.{table} ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.{table} FORCE ROW LEVEL SECURITY;
-- No missing_ok: an unset dataset context raises an error, so the policy fails closed.
CREATE POLICY dataset_isolation ON core.{table}
    USING (dataset_id = current_setting('app.dataset_id')::bigint)
    WITH CHECK (dataset_id = current_setting('app.dataset_id')::bigint);
"""
        )
    return "\n".join(statements)


def upgrade() -> None:
    op.execute(SCHEMAS)
    op.execute(META_TABLES)
    op.execute(CORE_TABLES)

    rows = ",\n".join("('{}', '{}', '{}', '{}')".format(*row) for row in GEO_REGIONS)
    op.execute(
        "INSERT INTO core.geo_regions (state_code, state_name, region_code, region_name) "
        f"VALUES\n{rows};"
    )

    op.execute(_rls_sql())
    op.execute(GRANTS)

    # REVOKE ... ON DATABASE needs the name; qm_owner owns the database, so it may do this.
    op.execute(
        """
DO $$
BEGIN
    EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
END
$$;
"""
    )


def downgrade() -> None:
    op.execute(
        """
ALTER DEFAULT PRIVILEGES FOR ROLE qm_owner IN SCHEMA staging, core, meta
    REVOKE ALL ON TABLES FROM app_rw;
ALTER DEFAULT PRIVILEGES FOR ROLE qm_owner IN SCHEMA staging, core, meta
    REVOKE ALL ON SEQUENCES FROM app_rw;
ALTER DEFAULT PRIVILEGES FOR ROLE qm_owner IN SCHEMA analytics
    REVOKE ALL ON TABLES FROM analyst_ro;
DROP SCHEMA analytics CASCADE;
DROP SCHEMA core CASCADE;
DROP SCHEMA staging CASCADE;
DROP SCHEMA meta CASCADE;
"""
    )
