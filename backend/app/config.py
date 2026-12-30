"""Application settings, read from environment variables (and .env when run locally)."""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # ".env" when run from the repo root, "../.env" when run from backend/ in a local .venv.
    # Inside Docker, Compose passes the variables directly.
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    # The app uses only these two. Never the owner or the postgres superuser.
    database_url_app: str
    database_url_analyst: str
    # Used by Alembic only.
    database_url_owner: str | None = None

    # --- auth ---
    jwt_secret: SecretStr
    jwt_expiry_hours: int = 8
    demo_email: str = ""
    demo_password: SecretStr = SecretStr("")

    # --- public demo ---
    # Lets visitors in without a password, view-only. Leave off outside a public demo.
    demo_mode: bool = False
    demo_questions_per_visitor: int = 15  # AI questions a day
    demo_questions_per_day: int = 120  # AI questions a day, all visitors together
    login_max_failures: int = 10  # wrong passwords per address in 15 minutes
    # Reverse proxies in front of the API that append to X-Forwarded-For. 0: the header is
    # not trusted and the connecting address is used.
    trusted_proxy_hops: int = 0

    # --- uploads (spec 6.2) ---
    upload_dir: str = "/data/uploads"
    upload_max_files: int = 6
    upload_max_file_bytes: int = 50 * 1024 * 1024
    upload_max_total_bytes: int = 200 * 1024 * 1024

    # --- ingestion job runner (spec 6.3) ---
    runner_enabled: bool = True
    runner_poll_seconds: float = 3.0
    runner_heartbeat_seconds: float = 15.0
    runner_stale_after_seconds: int = 120

    # --- validation and reconciliation thresholds (spec 6.4) ---
    max_cast_failure_rate: float = 0.01
    sales_max_bad_row_rate: float = 0.05  # sales_v1: rows without a readable date or amount
    reconciliation_tolerance: float = 0.05
    reconciliation_max_mismatch_order_rate: float = 0.01
    reconciliation_max_mismatch_amount_rate: float = 0.005
    complete_month_min_ratio: float = 0.30

    # --- sqlguard (spec 9.3) ---
    sql_statement_timeout_ms: int = 5000
    sql_max_rows: int = 1000

    # --- root-cause analysis (spec 8) ---
    rca_top_segments: int = 10
    rca_drill_min_share: float = 0.40  # |share| of the top contributor
    rca_drill_min_change_ratio: float = 0.05  # |ΔR_s| as a share of R0
    rca_residual_tolerance: float = 0.01

    # --- LLM (Day 7) ---
    llm_provider: str = ""
    llm_model: str = ""
    llm_api_key: SecretStr = SecretStr("")


@lru_cache
def get_settings() -> Settings:
    return Settings()
