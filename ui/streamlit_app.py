"""Streamlit front-end for the rent agreement service.

A thin client: every action goes through the FastAPI service, so the UI holds no business logic
and can be replaced by any other front-end without behavioural change.
"""

from __future__ import annotations

import base64
import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import httpx
import pandas as pd
import streamlit as st

from rentagreement.domain.money import format_inr

API_URL = os.getenv("API_URL", "http://localhost:8000").rstrip("/")
API_KEY = os.getenv("API_KEY", "")
IST = timezone(timedelta(hours=5, minutes=30))

st.set_page_config(page_title="Rent Agreements", page_icon="📄", layout="wide")
st.markdown(
    """
    <style>
      .stepper { display:flex; gap:6px; margin: 4px 0 18px; }
      .step { flex:1; text-align:center; padding:8px 4px; border-radius:8px; font-size:13px;
              background:#f1f3f8; color:#6b7280; }
      .step.done { background:#e7f5ec; color:#15803d; }
      .step.current { background:#0f3d91; color:#fff; font-weight:600; }
      .step.failed { background:#fde8e8; color:#b91c1c; font-weight:600; }
      .demo { background:#fffbeb; border:1px solid #fcd34d; color:#92400e; padding:10px 14px;
              border-radius:8px; font-size:14px; margin-bottom:12px; }
    </style>
    """,
    unsafe_allow_html=True,
)

# --- Display vocabulary -------------------------------------------------------------------
STEPS = ["Details", "Review", "Stamp duty", "Signatures", "Completed"]
STAGE_STEP = {
    "received": 0, "validated": 0, "assessed": 0, "drafted": 1, "stamped": 2,
    "awaiting_signatures": 3, "signed": 3, "completed": 4, "failed": 3,
}  # fmt: skip
STAGE_LABEL = {
    "received": "Received",
    "validated": "Details checked",
    "assessed": "Stamp duty calculated",
    "drafted": "Draft ready for review",
    "stamped": "Stamp duty paid",
    "awaiting_signatures": "Awaiting signatures",
    "signed": "Signed",
    "completed": "Completed",
    "failed": "Needs attention",
}
STEP_OF_AGENT = {
    "intake": "Checking details",
    "compliance": "Calculating stamp duty",
    "drafting": "Preparing the draft",
    "stamping": "Stamp duty",
    "esign": "Sending for signature",
    "esign_status": "Collecting signatures",
    "finalize": "Finalising",
}
ACTIVITY = {
    ("supervisor", "created"): "Agreement created",
    ("intake", "completed"): "Details verified",
    ("compliance", "completed"): "Stamp duty calculated",
    ("drafting", "completed"): "Draft generated",
    ("operator", "payment_approved"): "Payment approved",
    ("operator", "certificate_attached"): "e-Stamp certificate attached",
    ("operator", "retry_requested"): "Retry requested",
    ("operator", "reconciled"): "Signature request reconciled",
    ("stamping", "completed"): "e-Stamp issued",
    ("esign", "completed"): "Sent to all parties for Aadhaar eSign",
    ("finalize", "executed"): "All parties signed; agreement executed",
    ("supervisor", "retry"): "Retried automatically",
    ("digio", "webhook"): "Update received from the eSign provider",
}
STEP_INDEX = {
    "intake": 0, "compliance": 0, "drafting": 1, "stamping": 2, "esign": 3, "esign_status": 3, "finalize": 4,
}  # fmt: skip


def activity(event: dict[str, Any]) -> str | None:
    """Customer-readable line for an audit event; None hides internal bookkeeping."""
    key = (event["actor"], event["event"])
    if key in ACTIVITY:
        return ACTIVITY[key]
    if event["event"] == "failed":
        return f"{STEP_OF_AGENT.get(event['actor'], 'A step')} did not complete"
    return None


OPTION_LABELS = {
    "urban": "Urban", "rural": "Rural",
    "apartment": "Apartment / flat", "independent_house": "Independent house", "villa": "Villa",
    "room": "Room", "pg": "Paying guest",
    "unfurnished": "Unfurnished", "semi_furnished": "Semi-furnished", "fully_furnished": "Fully furnished",
    "tenant": "Tenant", "landlord": "Landlord", "shared": "Shared equally",
    "bank_transfer": "Bank transfer", "upi": "UPI", "cheque": "Cheque", "cash": "Cash",
}  # fmt: skip


def label(value: str) -> str:
    return OPTION_LABELS.get(value, value)


def inr(value: Any) -> str:
    return format_inr(Decimal(str(value)))


def when(value: str | None) -> str:
    if not value:
        return ""
    return datetime.fromisoformat(value).astimezone(IST).strftime("%d %b %Y, %I:%M %p")


# --- API access ---------------------------------------------------------------------------
def api(method: str, path: str, *, quiet: bool = False, **kwargs: Any) -> Any:
    """Call the API; show a readable error and return None on failure."""
    headers = {"X-API-Key": API_KEY} if API_KEY else {}
    try:
        resp = httpx.request(method, f"{API_URL}{path}", headers=headers, timeout=300, **kwargs)
    except httpx.HTTPError:
        st.error("The service is not reachable right now. Please try again in a moment.")
        st.stop()
    if resp.status_code >= 400:
        if not quiet:
            st.error(_error_text(resp))
        return None
    kind = resp.headers.get("content-type", "")
    if kind.startswith("application/pdf"):
        return resp.content
    return resp.text if kind.startswith("text/html") else resp.json()


def _error_text(resp: httpx.Response) -> str:
    try:
        detail = resp.json().get("detail", resp.text)
    except ValueError:
        return "Something went wrong. Please try again."
    if isinstance(detail, list):  # field validation errors
        lines = []
        for err in detail:
            field = " › ".join(str(p).replace("_", " ") for p in err.get("loc", []) if p != "body")
            lines.append(f"- **{field}**: {err.get('msg', 'invalid value')}")
        return "Please correct the following:\n" + "\n".join(lines)
    return str(detail)


@st.cache_data(ttl=300)
def load_states() -> list[dict[str, Any]]:
    return api("GET", "/states") or []


@st.cache_data(ttl=60)
def load_health() -> dict[str, Any]:
    return api("GET", "/health") or {}


# --- Reusable widgets ---------------------------------------------------------------------
SAMPLE_PARTY = {
    "landlord": ("Rajesh Kumar Sharma", "Mohan Lal Sharma", 52, "9811000001",
                 "B-42, Lajpat Nagar II, New Delhi 110024"),
    "tenant": ("Ananya Iyer", "Suresh Iyer", 29, "9811000002", "14, Gandhi Road, T. Nagar, Chennai 600017"),
}  # fmt: skip


def party_inputs(role: str, idx: int) -> dict[str, Any]:
    name, rel_name, age, mobile, address = SAMPLE_PARTY[role] if idx == 0 else ("", "", 30, "", "")
    key = f"{role}{idx}"
    c1, c2, c3, c4 = st.columns([3, 1, 3, 1])
    full_name = c1.text_input("Full name (as on Aadhaar)", name, key=f"{key}_name")
    relation = c2.selectbox("Relation", ["S/o", "D/o", "W/o", "H/o"], key=f"{key}_rel")
    relative = c3.text_input("Father's / spouse's name", rel_name, key=f"{key}_relname")
    age_v = c4.number_input("Age", 18, 120, age, key=f"{key}_age")
    c5, c6, c7 = st.columns(3)
    mobile_v = c5.text_input("Aadhaar-linked mobile", mobile, key=f"{key}_mobile")
    email = c6.text_input("Email (optional)", key=f"{key}_email")
    pan = c7.text_input("PAN (optional)", key=f"{key}_pan")
    addr = st.text_area("Permanent address", address, key=f"{key}_addr", height=68)
    party = {
        "full_name": full_name, "relation": relation, "relative_name": relative, "age": int(age_v),
        "mobile": mobile_v.strip(), "address": addr,
    }  # fmt: skip
    if email:
        party["email"] = email
    if pan:
        party["pan"] = pan.upper()
    return party


def stepper(stage: str, failed_step: int | None = None) -> None:
    current = STAGE_STEP.get(stage, 0)
    cells = []
    for i, name in enumerate(STEPS):
        if i == failed_step:
            css = "failed"
        elif i < current or stage == "completed":
            css = "done"
        else:
            css = "current" if i == current else ""
        cells.append(f"<div class='step {css}'>{'✓ ' if css == 'done' else ''}{name}</div>")
    st.markdown(f"<div class='stepper'>{''.join(cells)}</div>", unsafe_allow_html=True)


def show_error(view: dict[str, Any], *, place: str) -> None:
    err = view.get("last_error")
    if not err:
        return
    st.error(f"**{STEP_OF_AGENT.get(err['agent'], 'Processing')}:** {err['message']}")
    if view["stage"] == "failed":  # a closed signature request cannot be resumed
        return
    if st.button("Try again", key=f"retry_{place}") and api("POST", f"/agreements/{view['id']}/retry"):
        st.rerun()


def download(view: dict[str, Any], kind: str, text: str, *, place: str) -> None:
    if kind in view["documents"] and (pdf := api("GET", view["documents"][kind])):
        filename = f"{view['reference']}-{kind}.pdf"
        st.download_button(text, pdf, filename, "application/pdf", key=f"dl_{place}_{kind}")


# --- Sidebar ------------------------------------------------------------------------------
health = load_health()
demo_mode = health.get("mode") == "demo"
with st.sidebar:
    st.title("📄 Rent Agreements")
    st.caption("Draft, e-stamp and Aadhaar eSign residential rent agreements.")
    if demo_mode:
        st.warning("**Demo mode**: e-stamps and signatures are specimens and are not legally valid.")
    else:
        st.success("**Live**: real e-stamps and Aadhaar eSign.")
    st.divider()
    if st.button("➕ New agreement", width="stretch"):
        st.session_state.pop("agreement_id", None)
        st.rerun()
    recent = api("GET", "/agreements", quiet=True) or []
    if recent:
        st.subheader("Recent agreements")
        for r in recent[:15]:
            text = f"{r['reference']} · {STAGE_LABEL.get(r['stage'], r['stage'])}"
            if st.button(text, key=f"open_{r['id']}", width="stretch"):
                st.session_state["agreement_id"] = r["id"]
                st.rerun()

agreement_id = st.session_state.get("agreement_id")
view = api("GET", f"/agreements/{agreement_id}") if agreement_id else None
states = load_states()

if view:
    st.header(f"Agreement {view['reference']}")
    err = view.get("last_error")
    stepper(view["stage"], STEP_INDEX.get(err["agent"]) if err else None)
else:
    st.header("New rent agreement")
    stepper("received")

tab_details, tab_review, tab_sign, tab_status = st.tabs(
    ["Agreement details", "Review draft", "Stamp & sign", "Status & documents"]
)

# --- 1. Agreement details -----------------------------------------------------------------
with tab_details:
    if view:
        st.info(
            f"Agreement **{view['reference']}** has been created. Its details are locked; "
            "use **New agreement** in the sidebar to start another."
        )
    else:
        st.subheader("Property")
        by_label = {f"{s['name']['en']} ({s['document_title']['en']})": s for s in states}
        c1, c2 = st.columns(2)
        state_label = c1.selectbox("State", list(by_label)) if by_label else None
        language = c2.radio(
            "Agreement language",
            ["bilingual", "en", "hi"],
            horizontal=True,
            format_func={"en": "English", "hi": "हिंदी", "bilingual": "English + हिंदी"}.get,
        )
        state_meta = by_label.get(state_label) if state_label else None

        c1, c2, c3, c4 = st.columns([4, 2, 2, 1])
        prop_address = c1.text_input(
            "Property address", "Flat 302, Tower B, Green Meadows, Sector 12, Dwarka"
        )
        city = c2.text_input("City", "New Delhi")
        pincode = c3.text_input("PIN code", "110075")
        area_type = c4.selectbox("Area", ["urban", "rural"], format_func=label)
        c1, c2, c3, c4 = st.columns(4)
        ptype = c1.selectbox(
            "Property type", ["apartment", "independent_house", "villa", "room", "pg"], format_func=label
        )
        bhk = c2.number_input("Bedrooms (BHK)", 1, 10, 2)
        sqft = c3.number_input("Carpet area (sq ft)", 50, 50_000, 950)
        furnishing = c4.selectbox(
            "Furnishing", ["unfurnished", "semi_furnished", "fully_furnished"], index=1, format_func=label
        )

        st.subheader("Rent and term")
        c1, c2, c3, c4 = st.columns(4)
        rent = c1.number_input("Monthly rent (₹)", 1, 10_000_000, 28_000, step=500)
        deposit = c2.number_input("Security deposit (₹)", 0, 100_000_000, 56_000, step=1000)
        maintenance = c3.number_input("Maintenance per month (₹)", 0, 1_000_000, 2_000, step=100)
        maint_by = c4.selectbox("Maintenance paid by", ["tenant", "landlord"], format_func=label)
        c1, c2, c3, c4 = st.columns(4)
        start = c1.date_input("Start date", date.today() + timedelta(days=7), format="DD/MM/YYYY")
        months = c2.number_input("Duration (months)", 1, 60, 11)
        due_day = c3.number_input("Rent due on day", 1, 28, 5)
        escalation = c4.number_input("Yearly rent increase (%)", 0.0, 25.0, 5.0, step=0.5)
        c1, c2, c3, c4 = st.columns(4)
        notice = c1.number_input("Notice period (months)", 1, 6, 1)
        lock_in = c2.number_input("Lock-in period (months)", 0, 60, 3)
        pay_mode = c3.selectbox("Rent paid by", ["bank_transfer", "upi", "cheque", "cash"], format_func=label)
        stamp_by = c4.selectbox("Stamp duty paid by", ["tenant", "landlord", "shared"], format_func=label)

        st.subheader("Parties")
        landlords, tenants = [], []
        c1, c2 = st.columns(2)
        n_land = c1.number_input("Number of landlords", 1, 4, 1)
        n_ten = c2.number_input("Number of tenants", 1, 6, 1)
        for i in range(int(n_land)):
            with st.expander(f"Landlord {i + 1}", expanded=i == 0):
                landlords.append(party_inputs("landlord", i))
        for i in range(int(n_ten)):
            with st.expander(f"Tenant {i + 1}", expanded=i == 0):
                tenants.append(party_inputs("tenant", i))

        st.subheader("Fixtures and additional terms")
        c1, c2 = st.columns(2)
        fixtures_raw = c1.text_area(
            "Fixtures and fittings (one per line, e.g. “Ceiling fan x 3”)",
            "Ceiling fan x 3\nAir conditioner x 2\nGeyser x 1\nModular kitchen x 1",
        )
        custom_raw = c2.text_area(
            "Additional terms in plain words (one per line)",
            "Tenant can keep a pet dog\n"
            "No smoking inside the flat\n"
            "Landlord will reimburse up to 1500 rupees for annual AC servicing",
            help="Each term is converted into formal clause wording in the agreement.",
        )

        fixtures = []
        for line in fixtures_raw.splitlines():
            if line.strip():
                name, _, qty = line.partition(" x ")
                fixtures.append({"name": name.strip(), "quantity": int(qty) if qty.strip().isdigit() else 1})

        payload = {
            "landlords": landlords,
            "tenants": tenants,
            "property": {
                "address": prop_address, "city": city, "state_code": state_meta["code"] if state_meta else "",
                "pincode": pincode, "area_type": area_type, "property_type": ptype, "bhk": int(bhk),
                "carpet_area_sqft": int(sqft), "furnishing": furnishing,
            },
            "terms": {
                "monthly_rent": rent, "security_deposit": deposit, "maintenance_monthly": maintenance,
                "maintenance_paid_by": maint_by, "start_date": start.isoformat(),
                "duration_months": int(months), "rent_due_day": int(due_day),
                "annual_escalation_percent": escalation, "notice_period_months": int(notice),
                "lock_in_months": int(lock_in), "payment_mode": pay_mode, "stamp_duty_paid_by": stamp_by,
            },
            "fixtures": fixtures,
            "custom_clauses": [c.strip() for c in custom_raw.splitlines() if c.strip()],
            "language": language,
        }  # fmt: skip

        st.divider()
        c1, c2, _ = st.columns([1, 1, 2])
        if c1.button("Check stamp duty", width="stretch"):
            result = api("POST", "/quote", json=payload)
            if result:
                q = result["quote"]
                st.metric("Stamp duty payable", inr(q["stamp_duty"]), help=q["article"])
                st.dataframe(
                    pd.DataFrame(
                        [{"Item": b["label"], "Amount": inr(b["amount"]), "Basis": b["formula"]}
                         for b in q["breakdown"]]
                    ),
                    hide_index=True,
                    width="stretch",
                )  # fmt: skip
                for msg in result["compliance"]["blocking"]:
                    st.error(msg)
                for msg in result["compliance"]["warnings"]:
                    st.info(msg)
        if c2.button("Create draft agreement", type="primary", width="stretch"):
            with st.spinner("Checking details, calculating stamp duty and drafting the agreement…"):
                created = api("POST", "/agreements", json=payload)
            if created:
                st.session_state["agreement_id"] = created["id"]
                st.rerun()

# --- 2. Review draft ----------------------------------------------------------------------
with tab_review:
    if not view:
        st.info("Fill in the agreement details and create a draft to review it here.")
    else:
        show_error(view, place="review")
        if q := view.get("quote"):
            fees = sum(Decimal(str(f["amount"])) for f in q["fees"])
            c1, c2, c3 = st.columns(3)
            c1.metric("Stamp duty", inr(q["stamp_duty"]), help=q["article"])
            c2.metric("Other government fees", inr(fees))
            c3.metric("Registration", "Required" if q["registration_required"] else "Not required")
            with st.expander("How the stamp duty is calculated"):
                st.dataframe(
                    pd.DataFrame(
                        [{"Item": b["label"], "Amount": inr(b["amount"]), "Basis": b["formula"]}
                         for b in q["breakdown"]]
                    ),
                    hide_index=True,
                    width="stretch",
                )  # fmt: skip
                st.caption(f"{q['article']} · rate schedule {q['rules_version']}")
        notices = [*view.get("intake_warnings", []), *(view.get("compliance") or {}).get("warnings", [])]
        if notices:
            st.markdown("#### Things to know")
            for msg in notices:
                st.info(msg)
        if flagged := view.get("review_required"):
            st.markdown("#### Please review these clauses")
            for c in flagged:
                with st.container(border=True):
                    st.markdown(f"**{c['title']}**")
                    st.write(c["body"])
                    if c.get("note"):
                        st.caption(f"⚠️ {c['note']}")
        if "draft" in view["documents"]:
            st.markdown("#### Draft agreement")
            download(view, "draft", "⬇️ Download draft PDF", place="review")
            if html := api("GET", f"/agreements/{view['id']}/preview", quiet=True):
                # A data: URL loads in an opaque origin, isolating the document from the app.
                encoded = base64.b64encode(html.encode()).decode()
                st.iframe(f"data:text/html;base64,{encoded}", height=900)

# --- 3. Stamp & sign ----------------------------------------------------------------------
with tab_sign:
    if not view:
        st.info("Create and review a draft first.")
    elif view["stage"] != "drafted":
        show_error(view, place="sign")
        if view["stage"] == "completed":
            st.success("This agreement is fully signed. Download it from **Status & documents**.")
        else:
            st.info(
                f"This agreement is at **{STAGE_LABEL.get(view['stage'], view['stage'])}**. "
                "Follow its progress in **Status & documents**."
            )
    else:
        show_error(view, place="sign")
        q = view["quote"]
        certificate_mode = health.get("stamping_provider") == "certificate"
        stamp_step = (
            "attach your **e-stamp certificate** to the agreement"
            if certificate_mode
            else "**pay the stamp duty** (an e-stamp certificate is issued and attached to the agreement)"
        )
        st.markdown(
            f"Approving will {stamp_step} and **send the agreement to every landlord and tenant for "
            "Aadhaar eSign**. Each party receives a signing link and signs with an OTP on their "
            "Aadhaar-linked mobile."
        )
        if demo_mode:
            st.markdown(
                "<div class='demo'><b>Demo mode</b>: a specimen e-stamp certificate is generated and "
                "signing is simulated. Nothing is charged and the result is not legally valid.</div>",
                unsafe_allow_html=True,
            )
        st.metric("Stamp duty to be paid", inr(q["stamp_duty"]))

        if certificate_mode:
            st.markdown("#### e-Stamp certificate")
            st.caption(
                "Upload the e-stamp certificate bought from SHCIL or the state portal for this agreement."
            )
            if view.get("certificate_number"):
                st.success(f"Certificate **{view['certificate_number']}** is attached.")
            with st.form("certificate"):
                c1, c2, c3 = st.columns(3)
                number = c1.text_input("Certificate number", placeholder="IN-DL12345678901234X")
                amount = c2.number_input("Amount (₹)", 1, 10_000_000, int(Decimal(str(q["stamp_duty"]))))
                issued = c3.date_input("Issued on", date.today(), format="DD/MM/YYYY")
                file = st.file_uploader("Certificate PDF", type=["pdf"])
                if st.form_submit_button("Attach certificate"):
                    if not number.strip() or file is None:
                        st.warning("Enter the certificate number and choose the certificate PDF.")
                    elif api(
                        "POST",
                        f"/agreements/{view['id']}/certificate",
                        data={
                            "number": number.strip(),
                            "amount": str(amount),
                            "issued_on": issued.isoformat(),
                        },
                        files={"file": (file.name, file.getvalue(), "application/pdf")},
                    ):
                        st.rerun()

        approver = st.text_input("Approved by", placeholder="Your full name")
        accepted = True
        if view.get("review_required"):
            accepted = st.checkbox("I have read the highlighted clauses and all parties accept them")
        if st.button(
            "Send for signing" if certificate_mode else "Pay stamp duty and send for signing",
            type="primary",
            disabled=not approver.strip() or not accepted,
        ):
            with st.spinner("Attaching the e-stamp and preparing the signing request…"):
                approved = api(
                    "POST",
                    f"/agreements/{view['id']}/approve",
                    json={"approved_by": approver.strip(), "acknowledge_review": accepted},
                )
            if approved is not None:
                st.rerun()

# --- 4. Status & documents ----------------------------------------------------------------
with tab_status:
    if not view:
        st.info("Your agreement's progress, signing links and documents will appear here.")
    else:
        show_error(view, place="status")
        c1, c2 = st.columns([3, 1])
        c1.markdown(f"**Status:** {STAGE_LABEL.get(view['stage'], view['stage'])}")
        if (
            view["stage"] in ("awaiting_signatures", "signed")
            and c2.button("↻ Check for signatures")
            and api("POST", f"/agreements/{view['id']}/refresh") is not None
        ):
            st.rerun()

        if stamp := view.get("stamp"):
            certs = ", ".join(stamp["certificate_numbers"]) or "issued when the signing request is created"
            st.markdown(f"**e-Stamp:** {inr(stamp['face_value'])} · certificate {certs}")

        if sig := view.get("signature"):
            st.markdown("#### Signatures")
            rows = [
                {
                    "Name": s["name"],
                    "Role": s["role"].title(),
                    "Mobile": s["identifier"],
                    "Status": "✅ Signed" if s["status"] == "signed" else "⏳ Pending",
                    "Signed at": when(s.get("signed_at")),
                    "Signing link": s.get("sign_url") if s["status"] != "signed" else None,
                }
                for s in sig["signers"]
            ]
            st.dataframe(
                pd.DataFrame(rows),
                hide_index=True,
                width="stretch",
                column_config={
                    "Signing link": st.column_config.LinkColumn("Signing link", display_text="Open")
                },
            )
            if view["stage"] == "awaiting_signatures":
                st.caption(
                    "Share each link with the matching person. Click “Check for signatures” after signing."
                )

        st.markdown("#### Documents")
        c1, c2, c3 = st.columns(3)
        with c1:
            download(view, "draft", "Draft (for review)", place="status")
        with c2:
            download(view, "execution", "Stamped agreement (unsigned)", place="status")
        with c3:
            download(view, "signed", "✅ Signed agreement", place="status")

        if trail := api("GET", f"/agreements/{view['id']}/audit", quiet=True):
            st.markdown("#### Activity")
            rows = [
                {"Time": when(str(e["ts"])), "Activity": text}
                for e in trail["events"]
                if (text := activity(e))
            ]
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
            if trail["chain_valid"]:
                st.caption("🔒 Tamper-evident record: every entry is cryptographically chained and verified.")
            else:
                st.error("The activity record failed its integrity check. Contact support.")
