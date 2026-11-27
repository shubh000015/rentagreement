"""Runtime configuration.

Every field maps 1:1 to an upper-cased environment variable (documented in `.env.example`).
Provider selection defaults to `auto`: a provider becomes live the moment its credentials are
present in `.env`; until then the system runs end to end in clearly-marked demo mode.
"""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[1]

StampingName = Literal["digio", "certificate", "demo"]
ESignName = Literal["digio", "setu", "demo"]


class Settings(BaseSettings):
    # env_ignore_empty: `KEY=` in .env means "not configured", never an empty credential.
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", env_ignore_empty=True
    )

    # --- Core -----------------------------------------------------------------------------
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

    # --- Language models (used only for custom clauses outside the clause library) --------
    llm_enabled: bool = True
    llm_provider_order: list[Literal["ollama", "openai", "anthropic"]] = ["ollama", "openai", "anthropic"]
    ollama_base_url: str | None = None
    ollama_model: str = "qwen2.5:14b-instruct"
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-4o-mini"
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-haiku-4-5"
    llm_timeout_s: float = 90.0
    llm_cache_ttl_days: int = 365
    usd_to_inr: Decimal = Decimal("85")

    # --- e-Stamping and Aadhaar eSign -----------------------------------------------------
    stamping_provider: Literal["auto", "digio", "certificate", "demo"] = "auto"
    esign_provider: Literal["auto", "digio", "setu", "demo"] = "auto"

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
    # Provider fee per stamp paper; the planner trades overpayment against paper count.
    estamp_fee_per_paper: Decimal = Decimal(0)

    # --- Provider resolution --------------------------------------------------------------
    @property
    def has_digio(self) -> bool:
        return bool(self.digio_client_id and self.digio_client_secret)

    @property
    def has_setu(self) -> bool:
        return bool(self.setu_client_id and self.setu_client_secret and self.setu_product_instance_id)

    @property
    def effective_stamping(self) -> StampingName:
        if self.stamping_provider != "auto":
            return self.stamping_provider
        if self.has_digio:
            return "digio"
        # Setu signs only; a real signature needs a real stamp, i.e. an uploaded SHCIL certificate.
        return "certificate" if self.has_setu else "demo"

    @property
    def effective_esign(self) -> ESignName:
        if self.esign_provider != "auto":
            return self.esign_provider
        if self.effective_stamping == "digio":
            return "digio"
        if self.effective_stamping == "demo":  # never pay for real signatures on a specimen stamp
            return "demo"
        if self.has_setu:
            return "setu"
        return "digio" if self.has_digio else "demo"

    @property
    def live(self) -> bool:
        return "demo" not in (self.effective_stamping, self.effective_esign)

    @model_validator(mode="after")
    def _check_provider_compatibility(self) -> Settings:
        # Digio consumes e-stamp papers while creating the sign request, so the stamp and the
        # signatures must live on the same Digio document.
        if self.effective_stamping == "digio" and self.effective_esign != "digio":
            raise ValueError("Digio e-stamping requires Digio eSign (ESIGN_PROVIDER=digio or auto)")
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
