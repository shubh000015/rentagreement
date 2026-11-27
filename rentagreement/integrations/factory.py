from __future__ import annotations

from pydantic import SecretStr

from rentagreement.config import Settings
from rentagreement.errors import ConfigurationError
from rentagreement.integrations.digio import DigioESignProvider
from rentagreement.integrations.estamp import CertificateStampingProvider, DigioStampingProvider
from rentagreement.integrations.setu import SetuESignProvider
from rentagreement.integrations.types import ESignProvider, StampingProvider


def _require(settings: Settings, *names: str) -> list[str]:
    missing = [n.upper() for n in names if not getattr(settings, n)]
    if missing:
        raise ConfigurationError(f"Missing credentials: {', '.join(missing)} (see .env.example)")
    values: list[str] = []
    for n in names:
        value = getattr(settings, n)
        values.append(value.get_secret_value() if isinstance(value, SecretStr) else str(value))
    return values


def build_stamping_provider(settings: Settings) -> StampingProvider:
    if settings.stamping_provider == "digio":
        _require(settings, "digio_client_id", "digio_client_secret")
        return DigioStampingProvider(settings.estamp_fee_per_paper)
    return CertificateStampingProvider(settings.certificate_max_age_days)


def build_esign_provider(settings: Settings) -> ESignProvider:
    if settings.esign_provider == "digio":
        cid, secret = _require(settings, "digio_client_id", "digio_client_secret")
        return DigioESignProvider(settings.digio_base_url, cid, secret, settings.digio_sign_expiry_days)
    cid, secret, instance = _require(
        settings, "setu_client_id", "setu_client_secret", "setu_product_instance_id"
    )
    return SetuESignProvider(settings.setu_base_url, cid, secret, instance)
