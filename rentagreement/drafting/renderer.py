"""Jinja2 rendering of clauses and the bilingual agreement document."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from jinja2 import Environment, FileSystemLoader, StrictUndefined, Template, select_autoescape
from pydantic import BaseModel

from rentagreement.domain.clock import today_ist
from rentagreement.domain.models import AgreementRequest, Language
from rentagreement.domain.money import format_inr, rupees_in_words
from rentagreement.states.schema import StateConfig

Lang = Literal["en", "hi"]
ClauseSource = Literal["standard", "state", "library", "llm", "verbatim"]


class RenderedClause(BaseModel):
    id: str
    number: int = 0
    title: dict[str, str]
    body: dict[str, str]
    source: ClauseSource
    needs_review: bool = False
    review_note: str | None = None


class StampNote(BaseModel):
    duty: str
    article: str
    mode_en: str
    mode_hi: str
    certificates: str = ""


_PAYMENT = {
    "bank_transfer": ("bank transfer (NEFT/IMPS/RTGS)", "बैंक अंतरण (NEFT/IMPS/RTGS)"),
    "upi": ("UPI", "यूपीआई"),
    "cheque": ("cheque", "चेक"),
    "cash": ("cash", "नकद"),
}
_RELATION_HI = {"S/o": "पुत्र", "D/o": "पुत्री", "W/o": "पत्नी", "H/o": "पति"}
_PROPERTY_TYPE = {
    "apartment": ("Apartment / Flat", "अपार्टमेंट / फ्लैट"),
    "independent_house": ("Independent House", "स्वतंत्र मकान"),
    "villa": ("Villa", "विला"),
    "room": ("Room", "कमरा"),
    "pg": ("Paying Guest Accommodation", "पेइंग गेस्ट आवास"),
}
_FURNISHING = {
    "unfurnished": ("Unfurnished", "बिना फर्नीचर"),
    "semi_furnished": ("Semi-furnished", "अर्ध-सुसज्जित"),
    "fully_furnished": ("Fully furnished", "पूर्ण सुसज्जित"),
}
_LABELS: dict[str, tuple[str, str]] = {
    "schedule": ("Schedule of Premises", "परिसर की अनुसूची"),
    "address": ("Address", "पता"),
    "type": ("Type", "प्रकार"),
    "furnishing": ("Furnishing", "सज्जा"),
    "rent": ("Monthly rent", "मासिक किराया"),
    "deposit": ("Security deposit", "सुरक्षा राशि"),
    "term": ("Term", "अवधि"),
    "months": ("months", "माह"),
    "annexure": ("Annexure A — Fixtures and Fittings", "अनुलग्नक-क — फिक्स्चर एवं फिटिंग"),
    "item": ("Item", "वस्तु"),
    "qty": ("Qty", "संख्या"),
    "signatures": ("Execution", "निष्पादन"),
    "esign_note": (
        "IN WITNESS WHEREOF the parties have signed this Agreement using Aadhaar-based eSign.",
        "इसके साक्ष्य में पक्षकारों ने आधार-आधारित ई-साइन द्वारा इस करार पर हस्ताक्षर किए हैं।",
    ),
}


_LANGUAGES: dict[Language, list[Lang]] = {
    Language.EN: ["en"],
    Language.HI: ["hi"],
    Language.BILINGUAL: ["en", "hi"],
}


def languages_for(language: Language) -> list[Lang]:
    return _LANGUAGES[language]


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _pick(pair: tuple[str, str], lang: Lang) -> str:
    return pair[0] if lang == "en" else pair[1]


class AgreementRenderer:
    """Deterministic rendering. Clause text uses a plain-text env; only the page is HTML-escaped."""

    def __init__(self, templates_dir: Path, template_version: str) -> None:
        self.templates_dir = templates_dir
        self.template_version = template_version
        self._text_env = Environment(undefined=StrictUndefined, autoescape=False, trim_blocks=True)
        self._html_env = Environment(
            loader=FileSystemLoader(templates_dir),
            undefined=StrictUndefined,
            autoescape=select_autoescape(["html", "j2"]),
            trim_blocks=True,
            lstrip_blocks=True,
        )
        self._css = (templates_dir / "styles.css").read_text(encoding="utf-8")

    @lru_cache(maxsize=512)  # noqa: B019 - renderer is a long-lived singleton
    def _compile(self, source: str) -> Template:
        return self._text_env.from_string(source)

    def base_context(
        self, req: AgreementRequest, cfg: StateConfig, *, registration_required: bool
    ) -> dict[str, Any]:
        t = req.terms
        return {
            "months": t.duration_months,
            "start": t.start_date.strftime("%d/%m/%Y"),
            "end": t.end_date.strftime("%d/%m/%Y"),
            "rent": format_inr(t.monthly_rent),
            "rent_words": rupees_in_words(t.monthly_rent),
            "deposit": format_inr(t.security_deposit),
            "deposit_words": rupees_in_words(t.security_deposit),
            "has_deposit": t.security_deposit > 0,
            "maintenance": format_inr(t.maintenance_monthly),
            "has_maintenance": t.maintenance_monthly > 0,
            "escalation": t.annual_escalation_percent,
            "escalation_pct": f"{t.annual_escalation_percent:f}".rstrip("0").rstrip("."),
            "notice": t.notice_period_months,
            "lock_in": t.lock_in_months,
            "is_cash": t.payment_mode.value == "cash",
            "has_fixtures": bool(req.fixtures),
            "registration_required": registration_required,
            "city": req.execution_city or req.property.city,
        }

    def lang_context(
        self, base: dict[str, Any], req: AgreementRequest, cfg: StateConfig, lang: Lang
    ) -> dict[str, Any]:
        L = getattr(cfg.terminology.landlord, lang)
        T = getattr(cfg.terminology.tenant, lang)
        t = req.terms
        payer = {
            "tenant": f"the {T}" if lang == "en" else T,
            "landlord": f"the {L}" if lang == "en" else L,
            "shared": f"the {L} and the {T} in equal shares"
            if lang == "en"
            else f"{L} एवं {T} (समान अनुपात में)",
        }[t.stamp_duty_paid_by]
        return {
            **base,
            "L": L,
            "T": T,
            "lang": lang,
            "due_day": _ordinal(t.rent_due_day) if lang == "en" else str(t.rent_due_day),
            "payment_mode": _pick(_PAYMENT[t.payment_mode.value], lang),
            "maintenance_payer": L if t.maintenance_paid_by == "landlord" else T,
            "stamp_payer": payer,
            "state": getattr(cfg.name, lang),
            "governing_law": getattr(cfg.governing_law, lang),
        }

    def render_text(self, source: str, context: dict[str, Any]) -> str:
        return " ".join(self._compile(source).render(context).split())

    def evaluate(self, expression: str, context: dict[str, Any]) -> bool:
        return bool(self._text_env.compile_expression(expression)(**context))

    def render_html(
        self,
        req: AgreementRequest,
        cfg: StateConfig,
        clauses: list[RenderedClause],
        *,
        reference: str,
        base: dict[str, Any],
        watermark: str | None,
        stamp: StampNote | None = None,
        execution_date: date | None = None,
    ) -> str:
        languages = languages_for(req.language)
        primary: Lang = "hi" if req.language == Language.HI else "en"

        def label(key: str) -> str:
            return " / ".join(_pick(_LABELS[key], lang) for lang in languages)

        return self._html_env.get_template("agreement.html.j2").render(
            **base,
            css=self._css,
            reference=reference,
            template_version=self.template_version,
            title=cfg.terminology.document_title.model_dump(),
            L=cfg.terminology.landlord.model_dump(),
            T=cfg.terminology.tenant.model_dump(),
            state=cfg.name.model_dump(),
            languages=languages,
            primary=primary,
            landlords=req.landlords,
            tenants=req.tenants,
            property=req.property,
            property_type=_pick(_PROPERTY_TYPE[req.property.property_type], primary),
            furnishing=_pick(_FURNISHING[req.property.furnishing.value], primary),
            fixtures=req.fixtures,
            clauses=clauses,
            relation_hi=_RELATION_HI,
            label=label,
            watermark=watermark,
            stamp=stamp,
            execution_date=(execution_date or today_ist()).strftime("%d/%m/%Y"),
        )

    def render_page(self, template: str, *, watermark: str | None = None, **context: Any) -> str:
        """Render an auxiliary document (e-stamp certificate, signature certificate)."""
        return self._html_env.get_template(template).render(css=self._css, watermark=watermark, **context)
