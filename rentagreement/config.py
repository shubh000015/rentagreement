from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    """Runtime configuration. Every field maps 1:1 to an upper-cased env var (see .env.example)."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Core -----------------------------------------------------------------------------
    app_env: Literal["development", "production"] = "development"
    log_level: str = "INFO"
    log_json: bool = True
    public_base_url: str = "http://localhost:8000"
    api_key: SecretStr | None = None
    database_url: str = "postgresql+psycopg://rent:rent@postgres:5432/rent"
    redis_url: str | None = "redis://redis:6379/0"
    storage_dir: Path = Path("/data/documents")
    legal_dir: Path = REPO_ROOT / "legal"
    template_version: str = "v1"
    max_agent_retries: int = Field(default=3, ge=1, le=10)
    esign_poll_interval_s: int = Field(default=120, ge=0)

    # --- LLM (free layer; only used for non-standard custom clauses) ----------------------
    llm_enabled: bool = True
    llm_provider_order: list[Literal["ollama", "openai", "anthropic"]] = [
        "ollama",
        "openai",
        "anthropic",
    ]
    ollama_base_url: str | None = "http://ollama:11434"
    ollama_model: str = "qwen2.5:14b-instruct"
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-4o-mini"
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-3-5-haiku-latest"
    llm_timeout_s: float = 90.0
    llm_cache_ttl_days: int = 365
    usd_to_inr: Decimal = Decimal("85")

    # --- Paid legal layer -----------------------------------------------------------------
    stamping_provider: Literal["digio", "certificate"] = "digio"
    esign_provider: Literal["digio", "setu"] = "digio"

    digio_base_url: str = "https://ext.digio.in:444"
    digio_client_id: SecretStr | None = None
    digio_client_secret: SecretStr | None = None
    digio_webhook_secret: SecretStr | None = None
    digio_sign_expiry_days: int = Field(default=10, ge=1, le=90)

    setu_base_url: str = "https://dg-sandbox.setu.co"
    setu_client_id: SecretStr | None = None
    setu_client_secret: SecretStr | None = None
    setu_product_instance_id: SecretStr | None = None

    certificate_max_age_days: int = Field(default=180, ge=1)
    # Provider fee charged per stamp paper; the planner trades overpayment against paper count.
    estamp_fee_per_paper: Decimal = Decimal(0)

    @model_validator(mode="after")
    def _check_provider_compatibility(self) -> Settings:
        # Digio consumes e-stamp papers *while creating* the sign request, so the stamp and the
        # signature must come from the same Digio document.
        if self.stamping_provider == "digio" and self.esign_provider != "digio":
            raise ValueError("STAMPING_PROVIDER=digio requires ESIGN_PROVIDER=digio")
        return self

    @property
    def states_dir(self) -> Path:
        return self.legal_dir / "states"

    @property
    def templates_dir(self) -> Path:
        return self.legal_dir / "templates" / self.template_version


@lru_cache
def get_settings() -> Settings:
    return Settings()
