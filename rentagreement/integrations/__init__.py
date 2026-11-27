"""e-Stamping and Aadhaar eSign integrations (Digio, Setu, SHCIL certificate, demo)."""

from rentagreement.integrations.demo import DemoESignProvider, DemoStampingProvider
from rentagreement.integrations.factory import build_esign_provider, build_stamping_provider
from rentagreement.integrations.types import (
    ESignProvider,
    SignatureSession,
    SignatureStatus,
    Signer,
    SignerState,
    StampCertificate,
    StampContext,
    StampingProvider,
    StampPlan,
)

__all__ = [
    "DemoESignProvider",
    "DemoStampingProvider",
    "ESignProvider",
    "SignatureSession",
    "SignatureStatus",
    "Signer",
    "SignerState",
    "StampCertificate",
    "StampContext",
    "StampPlan",
    "StampingProvider",
    "build_esign_provider",
    "build_stamping_provider",
]
