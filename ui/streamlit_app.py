"""Streamlit front-end. Talks only to the FastAPI service; holds no business logic."""

from __future__ import annotations

import os
from datetime import date, timedelta
from typing import Any

import httpx
import pandas as pd
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000").rstrip("/")
API_KEY = os.getenv("API_KEY", "")

st.set_page_config(page_title="Rent Agreement Agent", page_icon="📄", layout="wide")


# --- API helpers ------------------------------------------------------------------------
def api(method: str, path: str, **kwargs: Any) -> Any:
    headers = {"X-API-Key": API_KEY} if API_KEY else {}
    try:
        resp = httpx.request(method, f"{API_URL}{path}", headers=headers, timeout=300, **kwargs)
    except httpx.HTTPError as exc:
        st.error(f"API unreachable at {API_URL}: {exc}")
        st.stop()
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail", resp.text)
        except ValueError:
            detail = resp.text
        st.error(f"{resp.status_code}: {detail}")
        return None
    return resp.content if resp.headers.get("content-type", "").startswith("application/pdf") else resp.json()


@st.cache_data(ttl=300)
def load_states() -> list[dict[str, Any]]:
    return api("GET", "/states") or []


@st.cache_data(ttl=60)
def load_health() -> dict[str, Any]:
    return api("GET", "/health") or {}


def inr(value: Any) -> str:
    return f"₹{float(value):,.2f}".replace(".00", "")


SAMPLE_PARTY = {
    "landlord": (
        "Rajesh Kumar Sharma",
        "Mohan Lal Sharma",
        52,
        "9811000001",
        "B-42, Lajpat Nagar II, New Delhi 110024",
    ),
    "tenant": ("Ananya Iyer", "Suresh Iyer", 29, "9811000002", "14, Gandhi Road, T. Nagar, Chennai 600017"),
}


def party_inputs(role: str, idx: int) -> dict[str, Any]:
    name, rel_name, age, mobile, address = SAMPLE_PARTY[role]
    key = f"{role}{idx}"
    c1, c2, c3, c4 = st.columns([3, 1, 3, 1])
    full_name = c1.text_input("Full name", value=name if idx == 0 else "", key=f"{key}_name")
    relation = c2.selectbox("Relation", ["S/o", "D/o", "W/o", "H/o"], key=f"{key}_rel")
    relative = c3.text_input("Father/Spouse name", value=rel_name if idx == 0 else "", key=f"{key}_relname")
    age_v = c4.number_input("Age", 18, 120, age, key=f"{key}_age")
    c5, c6, c7 = st.columns([2, 2, 2])
    mobile_v = c5.text_input("Mobile (Aadhaar-linked)", value=mobile if idx == 0 else "", key=f"{key}_mobile")
    email = c6.text_input("Email (optional)", key=f"{key}_email")
    pan = c7.text_input("PAN (optional)", key=f"{key}_pan")
    addr = st.text_area("Permanent address", value=address if idx == 0 else "", key=f"{key}_addr", height=68)
    party = {
        "full_name": full_name, "relation": relation, "relative_name": relative, "age": int(age_v),
        "mobile": mobile_v.strip(), "address": addr,
    }  # fmt: skip
    if email:
        party["email"] = email
    if pan:
        party["pan"] = pan.upper()
    return party


# --- Sidebar ----------------------------------------------------------------------------
health = load_health()
with st.sidebar:
    st.title("📄 Rent Agreement Agent")
    st.caption(f"API {API_URL} · v{health.get('version', '?')}")
    st.markdown(
        f"**LLM chain:** {' → '.join(health.get('llm_providers', [])) or 'none (templates only)'}  \n"
        f"**e-Stamp:** {health.get('stamping_provider')} · **eSign:** {health.get('esign_provider')}"
    )
    st.divider()
    recent = api("GET", "/agreements") or []
    options = {f"{r['reference']} · {r['stage']}": r["id"] for r in recent}
    pick = st.selectbox("Open agreement", ["—", *options])
    if pick != "—":
        st.session_state["agreement_id"] = options[pick]
    if st.button("Start new agreement"):
        st.session_state.pop("agreement_id", None)
    metrics = api("GET", "/metrics/llm") or {}
    st.divider()
    st.caption("LLM usage since API start")
    calls, hits = metrics.get("calls", 0), metrics.get("cache_hits", 0)
    st.write(f"{calls} calls · {hits} cache hits · ₹{metrics.get('cost_inr', '0')}")

states = load_states()
tab_details, tab_review, tab_pay, tab_status = st.tabs(
    ["1 · Details", "2 · Review (free)", "3 · Stamp & eSign (paid)", "4 · Status & audit"]
)

# --- 1. Details -------------------------------------------------------------------------
with tab_details:
    st.subheader("Property & terms")
    labels = {f"{s['name']['en']} — {s['document_title']['en']}": s for s in states}
    c1, c2 = st.columns(2)
    state_label = c1.selectbox("State", list(labels)) if labels else None
    language = c2.radio(
        "Language",
        ["en", "hi", "bilingual"],
        horizontal=True,
        index=2,
        format_func={"en": "English", "hi": "हिंदी", "bilingual": "English + हिंदी"}.get,
    )
    state_meta = labels.get(state_label) if state_label else None
    if state_meta and not state_meta["verified"]:
        st.warning(f"{state_meta['name']['en']} duty rules are reference values pending legal verification.")

    c1, c2, c3, c4 = st.columns([4, 2, 2, 1])
    prop_address = c1.text_input("Property address", "Flat 302, Tower B, Green Meadows, Sector 12, Dwarka")
    city = c2.text_input("City", "New Delhi")
    pincode = c3.text_input("PIN code", "110075")
    area_type = c4.selectbox("Area", ["urban", "rural"])
    c1, c2, c3, c4 = st.columns(4)
    ptype = c1.selectbox("Type", ["apartment", "independent_house", "villa", "room", "pg"])
    bhk = c2.number_input("BHK", 1, 10, 2)
    sqft = c3.number_input("Carpet area (sq ft)", 50, 50_000, 950)
    furnishing = c4.selectbox("Furnishing", ["unfurnished", "semi_furnished", "fully_furnished"], index=1)

    c1, c2, c3, c4 = st.columns(4)
    rent = c1.number_input("Monthly rent (₹)", 1, 10_000_000, 28_000, step=500)
    deposit = c2.number_input("Security deposit (₹)", 0, 100_000_000, 56_000, step=1000)
    maintenance = c3.number_input("Maintenance / month (₹)", 0, 1_000_000, 2_000, step=100)
    maint_by = c4.selectbox("Maintenance paid by", ["tenant", "landlord"])
    c1, c2, c3, c4 = st.columns(4)
    start = c1.date_input("Start date", date.today() + timedelta(days=7))
    months = c2.number_input("Duration (months)", 1, 60, 11)
    due_day = c3.number_input("Rent due day", 1, 28, 5)
    escalation = c4.number_input("Annual escalation %", 0.0, 25.0, 5.0, step=0.5)
    c1, c2, c3, c4 = st.columns(4)
    notice = c1.number_input("Notice (months)", 1, 6, 1)
    lock_in = c2.number_input("Lock-in (months)", 0, 60, 3)
    pay_mode = c3.selectbox("Payment mode", ["bank_transfer", "upi", "cheque", "cash"])
    stamp_by = c4.selectbox("Stamp duty paid by", ["tenant", "landlord", "shared"])

    st.subheader("Parties")
    n_land = st.number_input("Number of landlords", 1, 4, 1)
    landlords = []
    for i in range(int(n_land)):
        with st.expander(f"Landlord {i + 1}", expanded=i == 0):
            landlords.append(party_inputs("landlord", i))
    n_ten = st.number_input("Number of tenants", 1, 6, 1)
    tenants = []
    for i in range(int(n_ten)):
        with st.expander(f"Tenant {i + 1}", expanded=i == 0):
            tenants.append(party_inputs("tenant", i))

    st.subheader("Fixtures & custom terms")
    c1, c2 = st.columns(2)
    fixtures_raw = c1.text_area(
        "Fixtures (one per line: name x qty)",
        "Ceiling fan x 3\nAir conditioner x 2\nGeyser x 1\nModular kitchen x 1",
    )
    custom_raw = c2.text_area(
        "Custom clauses (one per line, plain language)",
        "Tenant can keep a pet dog\n"
        "No smoking inside the flat\n"
        "Landlord will reimburse up to 1500 rupees for annual AC servicing",
        help="Common requests are served from a pre-approved clause library at zero cost; "
        "only unusual ones reach the LLM.",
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
            "maintenance_paid_by": maint_by, "start_date": start.isoformat(), "duration_months": int(months),
            "rent_due_day": int(due_day), "annual_escalation_percent": escalation,
            "notice_period_months": int(notice), "lock_in_months": int(lock_in), "payment_mode": pay_mode,
            "stamp_duty_paid_by": stamp_by,
        },
        "fixtures": fixtures,
        "custom_clauses": [c.strip() for c in custom_raw.splitlines() if c.strip()],
        "language": language,
    }  # fmt: skip

    c1, c2 = st.columns(2)
    if c1.button("Preview stamp duty (free, instant)"):
        result = api("POST", "/quote", json=payload)
        if result:
            q = result["quote"]
            st.metric("Stamp duty", inr(q["stamp_duty"]), help=q["article"])
            st.table(pd.DataFrame(q["breakdown"]))
            for w in result["compliance"]["warnings"]:
                st.info(w)
            for b in result["compliance"]["blocking"]:
                st.error(b)
    if c2.button("Generate agreement", type="primary"):
        with st.spinner("Validating → assessing → drafting…"):
            view = api("POST", "/agreements", json=payload)
        if view:
            st.session_state["agreement_id"] = view["id"]
            st.success(
                f"Agreement {view['reference']} created — stage: {view['stage']}. Open the Review tab."
            )

# --- shared view ------------------------------------------------------------------------
agreement_id = st.session_state.get("agreement_id")
view = api("GET", f"/agreements/{agreement_id}") if agreement_id else None


def show_error(v: dict[str, Any]) -> None:
    if err := v.get("last_error"):
        st.error(f"**{err['agent']}** — {err['message']}")
        if st.button("Retry failed step", key=f"retry_{err['agent']}"):
            api("POST", f"/agreements/{v['id']}/retry")
            st.rerun()


# --- 2. Review --------------------------------------------------------------------------
with tab_review:
    if not view:
        st.info("Generate or open an agreement first.")
    else:
        st.subheader(f"{view['reference']} · {view['stage']}")
        show_error(view)
        if stats := view.get("draft_stats"):
            c1, c2, c3, c4, c5 = st.columns(5)
            c1.metric("Clauses", stats["total_clauses"])
            c2.metric("Template / state", f"{stats['template_clauses']} / {stats['state_clauses']}")
            c3.metric("Library hits (₹0)", stats["library_clauses"])
            c4.metric("LLM calls (cached)", f"{stats['llm_calls']} ({stats['llm_cache_hits']})")
            c5.metric(
                "Generation cost",
                f"₹{float(stats['llm_cost_inr']):.4f}",
                help=f"{stats['deterministic_share'] * 100:.1f}% of text produced without any LLM",
            )
        for w in view.get("intake_warnings", []):
            st.warning(w)
        if q := view.get("quote"):
            st.markdown("#### Stamp duty (pure code)")
            c1, c2, c3 = st.columns(3)
            c1.metric("Stamp duty", inr(q["stamp_duty"]), help=f"{q['article']} · rules {q['rules_version']}")
            c2.metric("Other fees", inr(sum(float(f["amount"]) for f in q["fees"])))
            c3.metric("Total payable", inr(q["total_payable"]))
            st.dataframe(pd.DataFrame(q["breakdown"]), hide_index=True, use_container_width=True)
            for w in (view.get("compliance") or {}).get("warnings", []):
                st.info(w)
        for c in view.get("review_required", []):
            st.warning(f"Review clause **{c['title']}** — {c['note']}\n\n> {c['body']}")
        if "draft" in view["documents"]:
            pdf = api("GET", view["documents"]["draft"])
            if pdf:
                st.download_button(
                    "Download draft PDF", pdf, f"{view['reference']}-draft.pdf", "application/pdf"
                )

# --- 3. Stamp & sign --------------------------------------------------------------------
with tab_pay:
    if not view:
        st.info("Generate or open an agreement first.")
    elif view["stage"] != "drafted":
        st.info(f"Current stage: **{view['stage']}**. Payment approval is available once the draft is ready.")
        show_error(view)
    else:
        q = view["quote"]
        st.markdown(f"### Total payable now: {inr(q['stamp_duty'])} stamp duty + eSign fees")
        if health.get("stamping_provider") == "certificate":
            st.markdown("Upload the SHCIL / state e-stamp certificate purchased for this agreement.")
            with st.form("cert"):
                c1, c2, c3 = st.columns(3)
                num = c1.text_input("Certificate number", placeholder="IN-DL12345678901234X")
                amt = c2.number_input("Amount (₹)", 1, 10_000_000, int(float(q["stamp_duty"])))
                issued = c3.date_input("Issued on", date.today())
                file = st.file_uploader("Certificate PDF", type=["pdf"])
                if st.form_submit_button("Attach certificate") and file:
                    api(
                        "POST",
                        f"/agreements/{view['id']}/certificate",
                        data={"number": num, "amount": str(amt), "issued_on": issued.isoformat()},
                        files={"file": (file.name, file.getvalue(), "application/pdf")},
                    )
                    st.rerun()
        approver = st.text_input("Approved by (operator name)")
        ack = True
        if view.get("review_required"):
            ack = st.checkbox("I have reviewed the flagged clauses and accept them")
        if st.button(
            "Approve payment, e-stamp and send for Aadhaar eSign",
            type="primary",
            disabled=not approver or not ack,
        ):
            with st.spinner("Stamping and creating eSign request…"):
                result = api(
                    "POST",
                    f"/agreements/{view['id']}/approve",
                    json={"approved_by": approver, "acknowledge_review": ack},
                )
            if result:
                st.success(f"Stage: {result['stage']}")
                st.rerun()

# --- 4. Status --------------------------------------------------------------------------
with tab_status:
    if not view:
        st.info("Generate or open an agreement first.")
    else:
        show_error(view)
        c1, c2 = st.columns([1, 4])
        if c1.button("Refresh signature status"):
            api("POST", f"/agreements/{view['id']}/refresh")
            st.rerun()
        c2.markdown(f"**Stage:** {view['stage']} · **Status:** {view['status']}")
        if stamp := view.get("stamp"):
            certs = ", ".join(stamp["certificate_numbers"]) or "issued on signing"
            st.markdown(
                f"**e-Stamp:** {stamp['provider']} · papers {stamp['papers']} · face value "
                f"{inr(stamp['face_value'])} · certificates {certs}"
            )
        if sig := view.get("signature"):
            st.markdown(f"**eSign:** {sig['provider']} · request `{sig['request_id']}` · {sig['status']}")
            st.dataframe(
                pd.DataFrame(sig["signers"]),
                hide_index=True,
                use_container_width=True,
                column_config={"sign_url": st.column_config.LinkColumn("Signing link")},
            )
        for kind in ("execution", "signed"):
            if kind in view["documents"]:
                pdf = api("GET", view["documents"][kind])
                if pdf:
                    st.download_button(
                        f"Download {kind} PDF",
                        pdf,
                        f"{view['reference']}-{kind}.pdf",
                        "application/pdf",
                        key=f"dl_{kind}",
                    )
        trail = api("GET", f"/agreements/{view['id']}/audit")
        if trail:
            st.markdown(
                f"#### Audit trail {'✅ hash chain valid' if trail['chain_valid'] else '❌ CHAIN BROKEN'}"
            )
            st.dataframe(
                pd.DataFrame([{**e, "hash": e["hash"][:12]} for e in trail["events"]]),
                hide_index=True,
                use_container_width=True,
            )
