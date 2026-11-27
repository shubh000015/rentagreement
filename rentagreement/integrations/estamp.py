from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal

from rentagreement.errors import ComplianceError, ConfigurationError
from rentagreement.integrations.types import StampCertificate, StampPlan
from rentagreement.stamp_duty.denominations import plan_denominations, to_tag_request
from rentagreement.stamp_duty.engine import StampDutyQuote
from rentagreement.states.schema import StateConfig

# SHCIL certificate numbers look like IN-DL12345678901234X.
_SHCIL_NUMBER = re.compile(r"^IN-[A-Z]{2}\d{8,20}[A-Z]$")


class DigioStampingProvider:
    """Digio e-stamping: pre-procured state stamp papers ('tags') are attached at sign-request
    creation. This step selects the exact papers; the ESignAgent consumes them atomically."""

    name = "digio"

    def __init__(self, fee_per_paper: Decimal = Decimal(0)) -> None:
        self.fee_per_paper = fee_per_paper

    def prepare(
        self, *, quote: StampDutyQuote, cfg: StateConfig, certificate: StampCertificate | None
    ) -> StampPlan:
        if not cfg.estamp.digio_tags:
            raise ConfigurationError(f"No Digio e-stamp tags configured for {cfg.code}")
        papers = plan_denominations(quote.stamp_duty, list(cfg.estamp.digio_tags), self.fee_per_paper)
        return StampPlan(
            provider="digio",
            state_code=cfg.code,
            required_duty=quote.stamp_duty,
            papers=papers,
            face_value=Decimal(sum(papers)),
            digio_tags=to_tag_request(papers, cfg.estamp.digio_tags),
        )


class CertificateStampingProvider:
    """Uses a real e-stamp certificate bought from SHCIL / the state portal by the operator.

    The certificate is verified against the computed duty and prepended to the agreement.
    """

    name = "certificate"

    def __init__(self, max_age_days: int) -> None:
        self.max_age = timedelta(days=max_age_days)

    def prepare(
        self, *, quote: StampDutyQuote, cfg: StateConfig, certificate: StampCertificate | None
    ) -> StampPlan:
        if certificate is None:
            raise ComplianceError("Upload the e-stamp certificate before approving execution")
        problems: list[str] = []
        if not _SHCIL_NUMBER.match(certificate.number):
            problems.append(f"certificate number {certificate.number!r} is not a valid SHCIL format")
        prefix = cfg.estamp.certificate_prefix
        if prefix and not certificate.number.startswith(prefix):
            problems.append(f"certificate is not issued for {cfg.name.en} (expected {prefix}…)")
        if certificate.state_code != cfg.code:
            problems.append("certificate state does not match the property state")
        if certificate.amount < quote.stamp_duty:
            problems.append(
                f"certificate value ₹{certificate.amount} is below the required duty ₹{quote.stamp_duty}"
            )
        today = date.today()
        if certificate.issued_on > today:
            problems.append("certificate issue date is in the future")
        elif today - certificate.issued_on > self.max_age:
            problems.append(f"certificate is older than {self.max_age.days} days")
        if problems:
            raise ComplianceError("; ".join(problems))
        return StampPlan(
            provider="certificate",
            state_code=cfg.code,
            required_duty=quote.stamp_duty,
            papers=[int(certificate.amount)],
            face_value=certificate.amount,
            certificate=certificate,
            certificate_numbers=[certificate.number],
        )
